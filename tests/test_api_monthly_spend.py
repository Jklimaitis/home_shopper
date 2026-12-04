"""Contrato do gasto por mes (G03, P08 = A e P02).

Tres camadas, como no resto da suite de rotas:

Camada 1 (ASGI, banco stubado): autenticacao, 422 de `months`/`end_month` antes
de qualquer acesso ao banco, e o formato no fio (Decimal como string -- `0.30`
nao vira `0.29999...`; mes sem compra com zero explicito; datas nulas quando o
titular nao tem compra).

Camada 2 (integracao, banco descartavel, papel dono): a serie e' ancorada na
ULTIMA COMPRA (nunca no mes corrente), o mes sem compra existe com zero, a soma
e' exata, a janela `months` recorta a serie e `first_purchase_date`/
`last_purchase_date` vem do historico inteiro do titular.

Camada 3 (integracao, `hs_app` + RLS): a compra do outro titular nao entra na
soma da serie nem desloca a ancora.

Dados sinteticos apenas. As datas do fixture sao fixas (nenhum current_date),
entao o resultado nao depende do dia em que a suite roda.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
# Mesma senha das outras suites de rota: as classes rodam no MESMO banco
# descartavel.
APP_ROLE_PASSWORD = "ci_login_test"

# Ids proprios desta suite: `stores.cnpj` e' UNIQUE e as outras suites de rota
# semeiam no MESMO banco -- reaproveitar id faria o primeiro seed vencer e
# mudaria o fixture da outra suite.
STORE_A = "7f7f7f7f-0000-4000-8000-00000000000a"
STORE_B = "7f7f7f7f-0000-4000-8000-00000000000b"
STORE_NAME = {
    STORE_A: "Synthetic Spending Market A",
    STORE_B: "Synthetic Spending Market B",
}
STORE_CNPJ = {
    STORE_A: "90000000000301",
    STORE_B: "90000000000302",
}


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_spend_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class FakeCursor:
    """Devolve as linhas do stub e registra toda consulta pedida."""

    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        self._rows = list(self.recorder.rows) if "FROM holder h" in sql else []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, recorder):
        self.recorder = recorder

    def cursor(self, **_kwargs):  # tuple_cursor passa cursor_factory
        return FakeCursor(self.recorder)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class Recorder:
    """Linhas que o stub devolve, e o registro do que foi pedido."""

    def __init__(self, rows=()):
        self.rows = list(rows)
        self.calls = []


def load_app(recorder):
    auth = load_auth()
    database = types.ModuleType("database")
    database.get_connection = lambda user_id=None: FakeConnection(recorder)  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("hs_spend_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth,
                                  "hs_spend_main": module}):
        spec.loader.exec_module(module)
    return module, auth


def request(module, method, path, token=None, query_string=b""):
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": method, "scheme": "http", "path": path,
             "raw_path": path.encode(), "query_string": query_string,
             "root_path": "", "headers": headers, "client": ("127.0.0.1", 12345),
             "server": ("testserver", 80)}
    messages = []

    async def invoke():
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": b"", "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        await module.app(scope, receive, send)

    asyncio.run(invoke())
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages
                       if m["type"] == "http.response.body")
    return status, (json.loads(content.decode()) if content else None)


def spend_row(month_start=None, amount_paid="0.00", note_count=0,
              first_purchase=date(2026, 3, 10), last_purchase=date(2026, 10, 7)):
    """Uma linha do SELECT de gasto, no formato que psycopg2 devolve."""
    if month_start is None:
        month_end = None
    else:
        year, month = month_start.year, month_start.month
        next_month = date(year + (month // 12), (month % 12) + 1, 1)
        month_end = date.fromordinal(next_month.toordinal() - 1)
    return {
        "first_purchase_date": first_purchase,
        "last_purchase_date": last_purchase,
        "month_start": month_start,
        "month_end": month_end,
        "amount_paid": Decimal(amount_paid),
        "note_count": note_count,
    }


class MonthlySpendAsgiTests(unittest.TestCase):
    """Camada ASGI: quem le, com que erro, e o que sai no fio."""

    def _token(self, auth):
        return auth.create_access_token(str(uuid.uuid4()))

    def test_the_route_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "GET", "/spending/monthly")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_months_out_of_range_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        token = self._token(auth)
        for bad in ("0", "25", "-1"):
            with self.subTest(months=bad):
                status, _ = request(app, "GET", "/spending/monthly", token,
                                    f"months={bad}".encode())
                self.assertEqual(status, 422)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco antes de validar")

    def test_a_malformed_end_month_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        token = self._token(auth)
        # `2026-13` nao existe, `2026-1` nao e' o formato, `2026-10-01` e' um dia
        # (aceita-lo faria o intervalo comecar em outro lugar) e texto nao e' mes.
        for bad in ("2026-13", "2026-1", "2026-10-01", "outubro", "2026-00"):
            with self.subTest(end_month=bad):
                status, body = request(app, "GET", "/spending/monthly", token,
                                       f"end_month={bad}".encode())
                self.assertEqual(status, 422)
                self.assertEqual(body["detail"], "end_month inválido (use YYYY-MM)")
        self.assertEqual(recorder.calls, [], "a rota consultou o banco antes de validar")

    def test_the_boundary_values_of_months_are_accepted(self):
        recorder = Recorder([spend_row(date(2026, 10, 1), "0.00", 0)])
        app, auth = load_app(recorder)
        token = self._token(auth)
        for boundary in ("1", "24"):
            with self.subTest(months=boundary):
                status, body = request(app, "GET", "/spending/monthly", token,
                                       f"months={boundary}".encode())
                self.assertEqual(status, 200)
                self.assertEqual(body["scope"]["window_months"], int(boundary))
        # 1 e 24 sao o intervalo fechado declarado na rota; os valores chegam ao SQL.
        self.assertEqual([call[1]["months"] for call in recorder.calls], [1, 24])

    def test_the_wire_format_is_the_declared_one(self):
        recorder = Recorder([
            spend_row(date(2026, 9, 1), "0.00", 0),
            spend_row(date(2026, 10, 1), "123.45", 2),
        ])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/spending/monthly", self._token(auth))
        self.assertEqual(status, 200)

        self.assertEqual([m["month"] for m in body["months"]], ["2026-09", "2026-10"])
        # Decimal no fio: string, nao float -- zero e' "0.00" (medicao), nao "0".
        self.assertEqual(body["months"][0]["amount_paid"], "0.00")
        self.assertEqual(body["months"][1]["amount_paid"], "123.45")
        self.assertEqual(body["months"][0]["note_count"], 0)
        self.assertEqual(body["months"][1]["note_count"], 2)
        self.assertEqual(body["months"][0]["month_start"], "2026-09-01")
        self.assertEqual(body["months"][0]["month_end"], "2026-09-30")
        self.assertEqual(body["total_amount_paid"], "123.45")
        self.assertEqual(body["total_notes"], 2)

        scope = body["scope"]
        self.assertEqual(scope["anchor_source"], "LAST_PURCHASE")
        self.assertEqual(scope["anchor_month"], "2026-10")
        self.assertEqual(scope["first_month"], "2026-09")
        self.assertEqual(scope["last_month"], "2026-10")
        self.assertEqual(scope["last_purchase_month"], "2026-10")
        self.assertEqual(scope["first_purchase_date"], "2026-03-10")
        self.assertEqual(scope["last_purchase_date"], "2026-10-07")
        self.assertEqual(scope["ordering"], "month ASC")
        self.assertIn("P08 = A", scope["recut_rule"])
        self.assertIn("P02", scope["spend_rule"])

    def test_a_holder_without_purchases_gets_an_empty_series_with_null_dates(self):
        recorder = Recorder([spend_row(None, "0.00", 0,
                                       first_purchase=None, last_purchase=None)])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/spending/monthly", self._token(auth))
        self.assertEqual(status, 200)
        self.assertEqual(body["months"], [])
        self.assertEqual(body["total_amount_paid"], "0.00")
        self.assertEqual(body["total_notes"], 0)
        self.assertIsNone(body["scope"]["anchor_source"])
        self.assertIsNone(body["scope"]["anchor_month"])
        self.assertIsNone(body["scope"]["first_purchase_date"])
        self.assertIsNone(body["scope"]["last_purchase_date"])
        self.assertIn("sem compra", body["scope"]["label"])

    def test_an_explicit_end_month_is_the_anchor_and_is_echoed(self):
        # Serie ancorada em 2026-03 enquanto a ultima compra e' 2026-10: a ancora
        # explicita vence, e o corpo diz qual das duas valeu.
        recorder = Recorder([spend_row(date(2026, 3, 1), "0.00", 0)])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/spending/monthly", self._token(auth),
                               b"end_month=2026-03&months=3")
        self.assertEqual(status, 200)
        scope = body["scope"]
        self.assertEqual(scope["anchor_source"], "END_MONTH")
        self.assertEqual(scope["anchor_month"], "2026-03")
        self.assertEqual(scope["end_month"], "2026-03")
        self.assertIn("end_month", scope["label"])
        self.assertEqual(recorder.calls[0][1]["end_month"], date(2026, 3, 1))


# ─── Camada 2 e 3: banco descartavel ─────────────────────────────────────────


def seed_stores(conn):
    """Lojas sinteticas: ids fixos, semeadas uma vez por classe."""
    with conn:
        with conn.cursor() as cur:
            for store_id, cnpj in STORE_CNPJ.items():
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES (%s, %s, %s, '3550308')
                    ON CONFLICT DO NOTHING
                    """,
                    (store_id, STORE_NAME[store_id], cnpj),
                )


class SpendingFixture(unittest.TestCase):
    """Base comum: usuario novo por teste, lojas semeadas uma vez por classe."""

    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)
        with conn.cursor() as cur:
            cur.execute("SELECT current_database() AS db")
            db = cur.fetchone()["db"]
        if not db.startswith(DB_PREFIX):
            conn.close()
            raise RuntimeError(f"Refusing writes outside {DB_PREFIX}*")
        cls.db_name = db
        cls.conn = conn
        seed_stores(conn)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.user = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(id, name, email) VALUES(%s, 'Titular', %s)",
                    (self.user, self.user + "@example.invalid"),
                )

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))

    # -- fixtures ------------------------------------------------------------

    def _note(self, purchase_date, amount_paid, store=STORE_A, user_id=None):
        """Uma compra da camada confiavel; devolve o id da nota."""
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO purchase_notes (user_id, store_id, purchase_date, amount_paid)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id
                    """,
                    (user_id or self.user, store, purchase_date,
                     Decimal(amount_paid)),
                )
                return str(cur.fetchone()["id"])

    # -- helpers -------------------------------------------------------------

    def _spend(self, **kwargs):
        kwargs.setdefault("user_id", self.user)
        kwargs.setdefault("months", 6)
        kwargs.setdefault("end_month", None)
        return self.app.get_monthly_spend(**kwargs)

    def _assert_status(self, expected, call):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            call()
        self.assertEqual(ctx.exception.status_code, expected, ctx.exception.detail)
        return ctx.exception


class MonthlySpendTests(SpendingFixture):
    """Camada 2: ancora na ultima compra, zero explicito, soma exata, janela."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_spend_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_spend_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_the_series_is_anchored_on_the_last_purchase_and_not_on_the_current_month(self):
        self._note(date(2026, 3, 10), "10.00")
        self._note(date(2026, 7, 4), "20.25")

        body = self._spend()
        scope = body["scope"]
        # A ancora e' o mes da ULTIMA COMPRA do fixture (2026-07), nao o mes em
        # que a suite roda: a serie termina ali, com os 6 meses anteriores.
        self.assertEqual(scope["anchor_source"], "LAST_PURCHASE")
        self.assertEqual(scope["anchor_month"], "2026-07")
        self.assertEqual(scope["last_month"], "2026-07")
        self.assertEqual(scope["last_purchase_month"], "2026-07")
        self.assertEqual(scope["first_month"], "2026-02")
        self.assertEqual([m["month"] for m in body["months"]],
                         ["2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07"])
        self.assertEqual(body["months"][-1]["month"], scope["last_purchase_month"])

    def test_a_month_without_purchase_is_an_explicit_zero_inside_the_series(self):
        self._note(date(2026, 5, 9), "40.00")
        self._note(date(2026, 7, 4), "20.25")

        body = self._spend(months=3)   # 2026-05, 2026-06, 2026-07
        by_month = {m["month"]: m for m in body["months"]}
        self.assertEqual(sorted(by_month), ["2026-05", "2026-06", "2026-07"])
        # O mes vazio NAO desaparece: aparece com zero e contagem zero.
        self.assertEqual(by_month["2026-06"]["amount_paid"], Decimal("0.00"))
        self.assertEqual(by_month["2026-06"]["note_count"], 0)
        self.assertEqual(by_month["2026-06"]["month_start"], date(2026, 6, 1))
        self.assertEqual(by_month["2026-06"]["month_end"], date(2026, 6, 30))
        self.assertEqual(by_month["2026-05"]["amount_paid"], Decimal("40.00"))
        self.assertEqual(by_month["2026-07"]["amount_paid"], Decimal("20.25"))
        self.assertIn("sem compra", body["scope"]["label"])

    def test_amount_paid_is_summed_per_month_without_float_drift(self):
        # 0.10 + 0.20 em float da 0.30000000000000004; a rota publica Decimal.
        self._note(date(2026, 7, 2), "0.10")
        self._note(date(2026, 7, 3), "0.20")
        self._note(date(2026, 7, 4), "10.00", store=STORE_B)

        body = self._spend(months=1)
        self.assertEqual(len(body["months"]), 1)
        self.assertEqual(body["months"][0]["month"], "2026-07")
        self.assertEqual(body["months"][0]["amount_paid"], Decimal("10.30"))
        self.assertEqual(body["months"][0]["note_count"], 3)
        self.assertEqual(body["total_amount_paid"], Decimal("10.30"))
        self.assertEqual(body["total_notes"], 3)

    def test_the_window_trims_the_series_and_the_total_to_the_requested_months(self):
        self._note(date(2026, 1, 5), "100.00")
        self._note(date(2026, 7, 4), "30.35")

        body = self._spend(months=2)   # 2026-06 e 2026-07
        self.assertEqual([m["month"] for m in body["months"]], ["2026-06", "2026-07"])
        # A compra de janeiro existe no historico, mas esta FORA da serie: nao
        # entra na soma do intervalo.
        self.assertEqual(body["total_amount_paid"], Decimal("30.35"))
        self.assertEqual(body["total_notes"], 1)

    def test_first_and_last_purchase_dates_cover_the_whole_history_not_the_window(self):
        self._note(date(2026, 1, 5), "100.00")
        self._note(date(2026, 7, 4), "30.35")

        body = self._spend(months=2)
        scope = body["scope"]
        # A tela ancora o seletor nessas duas datas: elas sao do historico
        # inteiro, nao do intervalo devolvido.
        self.assertEqual(scope["first_purchase_date"], date(2026, 1, 5))
        self.assertEqual(scope["last_purchase_date"], date(2026, 7, 4))
        self.assertEqual(scope["first_month"], "2026-06")
        self.assertEqual(scope["last_month"], "2026-07")

    def test_an_explicit_end_month_returns_the_requested_range_with_explicit_zeros(self):
        self._note(date(2026, 7, 4), "30.35")

        body = self._spend(months=3, end_month="2026-09")
        scope = body["scope"]
        self.assertEqual(scope["anchor_source"], "END_MONTH")
        self.assertEqual(scope["anchor_month"], "2026-09")
        self.assertEqual(scope["end_month"], "2026-09")
        self.assertEqual([m["month"] for m in body["months"]],
                         ["2026-07", "2026-08", "2026-09"])
        by_month = {m["month"]: m for m in body["months"]}
        self.assertEqual(by_month["2026-07"]["amount_paid"], Decimal("30.35"))
        self.assertEqual(by_month["2026-08"]["amount_paid"], Decimal("0.00"))
        self.assertEqual(by_month["2026-09"]["amount_paid"], Decimal("0.00"))
        self.assertEqual(body["total_amount_paid"], Decimal("30.35"))

    def test_the_month_end_is_the_last_day_of_each_month(self):
        body = self._spend(months=2, end_month="2026-02", user_id=self.user)
        by_month = {m["month"]: m for m in body["months"]}
        self.assertEqual(by_month["2026-01"]["month_end"], date(2026, 1, 31))
        self.assertEqual(by_month["2026-02"]["month_end"], date(2026, 2, 28))

    def test_a_holder_without_purchases_gets_an_empty_series_and_null_dates(self):
        body = self._spend()
        self.assertEqual(body["months"], [])
        self.assertEqual(body["total_amount_paid"], Decimal("0.00"))
        self.assertEqual(body["total_notes"], 0)
        scope = body["scope"]
        self.assertIsNone(scope["anchor_source"])
        self.assertIsNone(scope["anchor_month"])
        self.assertIsNone(scope["first_month"])
        self.assertIsNone(scope["last_month"])
        self.assertIsNone(scope["first_purchase_date"])
        self.assertIsNone(scope["last_purchase_date"])
        self.assertIn("sem compra", scope["label"])


class MonthlySpendRlsTests(SpendingFixture):
    """Camada 3: `hs_app` + RLS -- a compra do outro titular nao entra."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other = str(uuid.uuid4())
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute("INSERT INTO users(id, name, email) VALUES(%s, 'Outro', %s)",
                            (cls.other, cls.other + "@example.invalid"))
                cur.execute(
                    """
                    INSERT INTO purchase_notes (user_id, store_id, purchase_date, amount_paid)
                    VALUES (%s, %s, '2026-09-30', 999.99)
                    """,
                    (cls.other, STORE_B),
                )

    @classmethod
    def tearDownClass(cls):
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (cls.other,))
        super().tearDownClass()

    def setUp(self):
        super().setUp()
        parsed = psycopg2.extensions.parse_dsn(self.dsn)
        app_dsn = (
            f"host={parsed.get('host', '127.0.0.1')} port={parsed.get('port', 5432)} "
            f"dbname={self.db_name} user=hs_app password={APP_ROLE_PASSWORD}"
        )
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(f"ALTER ROLE hs_app PASSWORD '{APP_ROLE_PASSWORD}'")

        def app_role_connection(user_id=None):
            conn = psycopg2.connect(app_dsn, cursor_factory=RealDictCursor)
            if user_id is not None:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
            return conn

        auth = load_auth()
        database = types.ModuleType("database")
        database.get_connection = app_role_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_spend_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_spend_main_rls": module}):
            spec.loader.exec_module(module)
        self.app = module

    def test_the_other_holders_purchase_is_not_summed_nor_moves_the_anchor(self):
        self._note(date(2026, 7, 4), "30.35")

        body = self._spend()
        # A compra de 2026-09-30 do outro titular nao soma, nao cria o mes e nao
        # desloca a ancora (que continua sendo a MINHA ultima compra).
        self.assertEqual(body["scope"]["last_month"], "2026-07")
        self.assertEqual(body["scope"]["anchor_month"], "2026-07")
        self.assertEqual(body["scope"]["last_purchase_date"], date(2026, 7, 4))
        self.assertEqual(body["total_amount_paid"], Decimal("30.35"))
        self.assertEqual(body["total_notes"], 1)
        self.assertNotIn("2026-09", [m["month"] for m in body["months"]])
        self.assertEqual(
            sum((m["amount_paid"] for m in body["months"]), Decimal("0.00")),
            Decimal("30.35"),
        )

    def test_the_other_holder_sees_his_own_spend(self):
        self._note(date(2026, 7, 4), "30.35")

        body = self._spend(user_id=self.other, months=6)
        self.assertEqual(body["scope"]["last_month"], "2026-09")
        self.assertEqual(body["scope"]["last_purchase_date"], date(2026, 9, 30))
        self.assertEqual(body["total_amount_paid"], Decimal("999.99"))
        self.assertEqual([m["month"] for m in body["months"]],
                         ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"])


if __name__ == "__main__":
    unittest.main()

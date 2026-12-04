"""Contrato de leitura dos alertas de preco (G02, P06 = A e P08 = A).

Tres camadas, como no resto da suite de rotas:

Camada 1 (ASGI, banco stubado): autenticacao, 422 de `limit`/cursor/alerta
invalido antes de qualquer acesso ao banco, o formato no fio (Decimal como
string -- `-10.00` e' `-10.00`, nao `-9.999999`), o alerta sem referencia de
preco (`structure_state = PRICE_REF_MISSING`) e a marcacao de leitura
idempotente, que so' toca a coluna `read`.

Camada 2 (integracao, banco descartavel, papel dono): loja, preco, unidade e
data vindos da observacao vinculada (nunca de `message`), ordem deterministica,
paginacao keyset sem pular nem repetir, totais do recorte e a marcacao de
leitura sobrevivendo ao commit.

Camada 3 (integracao, `hs_app` + RLS): o alerta do outro titular nao aparece na
lista, nao entra nos totais e responde 404 na marcacao de leitura.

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
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
# Mesma senha de tests/test_api_coverage.py: as classes rodam no MESMO banco
# descartavel.
APP_ROLE_PASSWORD = "ci_login_test"

# Ids proprios desta suite: `stores.cnpj` e `products (name, brand)` sao UNIQUE e
# as outras suites de rota semeiam no MESMO banco -- reaproveitar id faria o
# primeiro seed vencer e mudaria o fixture da outra suite.
STORE_A = "7a7a7a7a-0000-4000-8000-00000000000a"
STORE_B = "7a7a7a7a-0000-4000-8000-00000000000b"
CAT_FOOD = "7c7c7c7c-0000-4000-8000-000000000001"
PROD_RICE = "7b7b7b7b-0000-4000-8000-000000000001"
PROD_MILK = "7b7b7b7b-0000-4000-8000-000000000002"

STORE_NAME = {
    STORE_A: "Synthetic Alerts Market A",
    STORE_B: "Synthetic Alerts Market B",
}
STORE_CNPJ = {
    STORE_A: "90000000000201",
    STORE_B: "90000000000202",
}
PRODUCT = {
    PROD_RICE: ("ARROZ ALERTAS 5KG", "G", "0.02500000"),
    PROD_MILK: ("LEITE ALERTAS 1L", "ML", "0.00400000"),
}
OBSERVED_DATE = date(2026, 10, 5)


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_alerts_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """O que o stub devolve por consulta, e o registro do que foi pedido."""

    def __init__(self, alerts=(), totals=None, single=None):
        self.alerts = list(alerts)
        self.totals = totals or {"total": 0, "unread_total": 0}
        self.single = single
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "count(*)::int AS total" in sql:
            self._rows = [self.recorder.totals]
        elif "UPDATE price_alerts" in sql:
            self._rows = []
        elif "FROM price_alerts a" in sql and "a.id = %s" in sql:
            self._rows = [self.recorder.single] if self.recorder.single else []
        elif "FROM price_alerts a" in sql:
            self._rows = list(self.recorder.alerts)
        else:
            self._rows = []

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


def load_app(recorder):
    auth = load_auth()
    database = types.ModuleType("database")
    database.get_connection = lambda user_id=None: FakeConnection(recorder)  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("hs_alerts_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_alerts_main": module}):
        spec.loader.exec_module(module)
    return module, auth


def request(module, method, path, token=None, query_string=b""):
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": query_string,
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
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, (json.loads(content.decode()) if content else None)


def alert_row(**overrides):
    """Uma linha do SELECT de alertas, com os campos estruturados completos."""
    row = {
        "id": uuid.UUID("7d7d7d7d-0000-4000-8000-000000000001"),
        "product_id": uuid.UUID(PROD_RICE),
        "product_name": PRODUCT[PROD_RICE][0],
        "alert_type": "PRICE_DROP",
        "var_pct": Decimal("-12.34"),
        "message": "R$ 1,00 em Loja Falsa -- texto livre, NAO e a fonte",
        "read": False,
        "channel": "in_app",
        "delivered_at": datetime(2026, 10, 5, 9, 0, tzinfo=timezone.utc),
        "created_at": datetime(2026, 10, 5, 10, 0, tzinfo=timezone.utc),
        "price_ref_id": uuid.UUID("7e7e7e7e-0000-4000-8000-000000000001"),
        "store_id": uuid.UUID(STORE_A),
        "store_name": STORE_NAME[STORE_A],
        "base_price": Decimal("0.02500000"),
        "base_unit": "G",
        "observed_at": OBSERVED_DATE,
    }
    row.update(overrides)
    return row


class PriceAlertsAsgiTests(unittest.TestCase):
    """Camada ASGI: quem le, com que erro, e o que sai no fio."""

    def _token(self, auth):
        return auth.create_access_token(str(uuid.uuid4()))

    def test_both_routes_require_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "GET", "/price-alerts")
        self.assertEqual(status, 401)
        status, _ = request(app, "POST", f"/price-alerts/{uuid.uuid4()}/read")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_limit_out_of_range_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        for query in (b"limit=0", b"limit=201"):
            status, _ = request(app, "GET", "/price-alerts",
                                token=self._token(auth), query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [])

    def test_malformed_cursor_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        bad_cursors = (
            b"cursor=abc",                                        # sem as duas partes
            b"cursor=2026-10-05T10:00:00,nao-e-uuid",             # uuid invalido
            b"cursor=2026-10-05T10:00:00",                        # sem id
            b"cursor=2026-10-05T10:00:00%2B00:00",                # sem id (com offset)
        )
        for query in bad_cursors:
            status, body = request(app, "GET", "/price-alerts",
                                   token=self._token(auth), query_string=query)
            self.assertEqual(status, 422, query)
            self.assertEqual(body, {"detail": "Cursor Inválido"}, query)
        # Cursor sem offset: um carimbo sem fuso anda horas conforme a configuracao
        # do servidor -- 422 e' melhor que uma pagina silenciosamente errada.
        status, body = request(
            app, "GET", "/price-alerts", token=self._token(auth),
            query_string=(b"cursor=2026-10-05T10:00:00,"
                          b"7d7d7d7d-0000-4000-8000-000000000001"),
        )
        self.assertEqual(status, 422)
        self.assertEqual(body, {"detail": "Cursor Inválido"})
        self.assertEqual(recorder.calls, [])

    def test_malformed_alert_id_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        status, body = request(app, "POST", "/price-alerts/nao-e-uuid/read",
                               token=self._token(auth))
        self.assertEqual(status, 422)
        self.assertEqual(body, {"detail": "Alerta inválido"})
        self.assertEqual(recorder.calls, [])

    def test_the_wire_format_is_the_declared_one(self):
        recorder = Recorder(alerts=[alert_row()],
                            totals={"total": 1, "unread_total": 1})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-alerts", token=self._token(auth))
        self.assertEqual(status, 200, body)

        # P06/P08: o recorte e o limiar viajam declarados, nunca implicitos.
        self.assertEqual(body["scope"]["ordering"], "created_at DESC, id DESC")
        self.assertEqual(body["scope"]["recut_rule"][:6], "P08 = ")
        self.assertIn("recorte próprio do titular", body["scope"]["label"])
        self.assertIn("mais recente primeiro", body["scope"]["label"])
        self.assertEqual(body["scope"]["threshold_pct"], "10")
        self.assertIn("INCLUSIVO", body["scope"]["threshold_rule"])
        self.assertTrue(body["scope"]["structure_missing_label"])
        self.assertEqual(body["scope"]["limit"], 50)
        self.assertEqual(body["scope"]["returned"], 1)
        self.assertEqual(body["scope"]["total"], 1)
        self.assertEqual(body["scope"]["unread_total"], 1)
        self.assertFalse(body["scope"]["has_more"])
        self.assertIsNone(body["scope"]["next_cursor"])
        self.assertIn("1 de 1 alerta(s) nesta página", body["scope"]["label"])
        self.assertIn("1 sem leitura", body["scope"]["label"])

        alert = body["alerts"][0]
        # Decimal no fio e' string: preco e variacao exata nao passam por float.
        self.assertEqual(alert["var_pct"], "-12.34")
        self.assertEqual(alert["price"], "0.02500000")
        self.assertIsInstance(alert["price"], str)
        self.assertEqual(alert["base_unit"], "G")
        self.assertEqual(alert["observed_at"], "2026-10-05")
        # Carimbo com fuso: comparado como instante (o sufixo UTC e' detalhe de
        # serializacao; o que importa e' o mesmo instante).
        self.assertEqual(datetime.fromisoformat(alert["created_at"]),
                         datetime(2026, 10, 5, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(datetime.fromisoformat(alert["delivered_at"]),
                         datetime(2026, 10, 5, 9, 0, tzinfo=timezone.utc))
        self.assertEqual(alert["store_id"], STORE_A)
        self.assertEqual(alert["store_name"], STORE_NAME[STORE_A])
        self.assertEqual(alert["alert_type"], "PRICE_DROP")
        self.assertIs(alert["read"], False)
        self.assertEqual(alert["structure_state"], "OBSERVED")
        self.assertEqual(alert["product_name"], PRODUCT[PROD_RICE][0])

    def test_an_alert_without_a_price_reference_keeps_no_structured_fields(self):
        # A FK e' ON DELETE SET NULL: o alerta sobrevive a remocao da observacao.
        # O que ele NAO pode fazer e' emprestar loja/preco do texto de `message`.
        recorder = Recorder(alerts=[alert_row(
            price_ref_id=None, store_id=None, store_name=None, base_price=None,
            base_unit=None, observed_at=None,
        )])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-alerts", token=self._token(auth))
        self.assertEqual(status, 200, body)

        alert = body["alerts"][0]
        self.assertEqual(alert["structure_state"], "PRICE_REF_MISSING")
        self.assertIsNone(alert["store_id"])
        self.assertIsNone(alert["store_name"])
        self.assertIsNone(alert["price"])
        self.assertIsNone(alert["base_unit"])
        self.assertIsNone(alert["observed_at"])
        # `message` continua no payload -- como texto, nao como contrato.
        self.assertIn("Loja Falsa", alert["message"])
        self.assertIn("sem observacao de preco", body["scope"]["structure_missing_label"])

    def test_the_alert_var_pct_is_published_exactly_at_the_inclusive_threshold(self):
        # P06 = A: a borda e' |variacao| = 10% INCLUSIVE. A rota nao classifica
        # nem rearredonda: -10.00 sai como -10.00 (um float daria -9.999...).
        recorder = Recorder(alerts=[
            alert_row(var_pct=Decimal("-10.00"), alert_type="PRICE_DROP"),
            alert_row(id=uuid.UUID("7d7d7d7d-0000-4000-8000-000000000002"),
                      var_pct=Decimal("10.00"), alert_type="PRICE_RISE",
                      created_at=datetime(2026, 10, 4, 10, 0, tzinfo=timezone.utc)),
        ])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-alerts", token=self._token(auth))
        self.assertEqual(status, 200, body)
        self.assertEqual([a["var_pct"] for a in body["alerts"]], ["-10.00", "10.00"])
        self.assertEqual([a["alert_type"] for a in body["alerts"]],
                         ["PRICE_DROP", "PRICE_RISE"])

    def test_marking_read_an_unknown_alert_is_404_and_writes_nothing(self):
        recorder = Recorder(single=None)
        app, auth = load_app(recorder)
        status, body = request(app, "POST", f"/price-alerts/{uuid.uuid4()}/read",
                               token=self._token(auth))
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Alerta não encontrado"})
        self.assertFalse(
            [sql for sql, _ in recorder.calls if "UPDATE price_alerts" in sql],
            "escreveu em um alerta que não encontrou",
        )

    def test_marking_read_an_already_read_alert_is_idempotent_and_writes_nothing(self):
        recorder = Recorder(single=alert_row(read=True))
        app, auth = load_app(recorder)
        status, body = request(app, "POST",
                               f"/price-alerts/{recorder.single['id']}/read",
                               token=self._token(auth))
        self.assertEqual(status, 200, body)
        self.assertIs(body["changed"], False)
        self.assertIs(body["alert"]["read"], True)
        self.assertFalse(
            [sql for sql, _ in recorder.calls if "UPDATE price_alerts" in sql],
            "escreveu de novo em um alerta já lido",
        )

    def test_marking_read_only_touches_the_read_column(self):
        recorder = Recorder(single=alert_row(read=False))
        app, auth = load_app(recorder)
        status, body = request(app, "POST",
                               f"/price-alerts/{recorder.single['id']}/read",
                               token=self._token(auth))
        self.assertEqual(status, 200, body)
        self.assertIs(body["changed"], True)
        self.assertIs(body["alert"]["read"], True)
        # `delivered_at` e' o registro de entrega: marcar leitura nao o reescreve.
        self.assertEqual(datetime.fromisoformat(body["alert"]["delivered_at"]),
                         datetime(2026, 10, 5, 9, 0, tzinfo=timezone.utc))
        self.assertIn("nao muda", body["read_rule"])

        updates = [(sql, params) for sql, params in recorder.calls
                   if "UPDATE price_alerts" in sql]
        self.assertEqual(len(updates), 1, recorder.calls)
        sql, params = updates[0]
        self.assertIn("SET read = TRUE", sql)
        self.assertNotIn("delivered_at", sql)
        self.assertNotIn("message", sql)
        # O WHERE e' do titular: o alerta de outro nao pode ser marcado.
        self.assertIn("user_id = %s", sql)
        self.assertEqual(len(params), 2)


# ─── Camadas 2 e 3: integracao contra banco descartavel ──────────────────────


def seed_catalogue(conn):
    """Catalogo sintetico + lojas: ids fixos, semeados uma vez por classe."""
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
            cur.execute(
                """
                INSERT INTO categories (id, name)
                VALUES (%s, 'Synthetic Alerts')
                ON CONFLICT DO NOTHING
                """,
                (CAT_FOOD,),
            )
            for product_id, (name, base_unit, _price) in PRODUCT.items():
                cur.execute(
                    """
                    INSERT INTO products (id, name, category_id, base_unit)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (product_id, name, CAT_FOOD, base_unit),
                )


class AlertsFixture(unittest.TestCase):
    """Base comum: usuario novo por teste, catalogo semeado uma vez por classe."""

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
        seed_catalogue(conn)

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

    def _observation(self, product=PROD_RICE, store=STORE_A, ref_date=OBSERVED_DATE,
                     price=None):
        """Uma observacao de preco do titular; devolve o id da referencia."""
        name, base_unit, default_price = PRODUCT[product]
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (self.user, product, store, ref_date,
                     Decimal(price or default_price), base_unit),
                )
                return str(cur.fetchone()["id"])

    def _alert(self, price_ref_id=None, product=PROD_RICE, alert_type="PRICE_DROP",
               var_pct="-12.34", created_at=None, read=False, delivered_at=None,
               message="Alerta sintetico", user_id=None):
        """Um alerta gravado direto na tabela (a rota nao cria alerta)."""
        created_at = created_at or datetime(2026, 10, 5, 10, 0, tzinfo=timezone.utc)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO price_alerts
                        (user_id, product_id, price_ref_id, alert_type, var_pct,
                         message, read, channel, dedup_key, created_at, delivered_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, 'in_app', %s, %s, %s)
                    RETURNING id
                    """,
                    (user_id or self.user, product, price_ref_id, alert_type,
                     Decimal(var_pct), message, read, str(uuid.uuid4()),
                     created_at, delivered_at),
                )
                return str(cur.fetchone()["id"])

    # -- helpers -------------------------------------------------------------

    def _list(self, **kwargs):
        kwargs.setdefault("user_id", self.user)
        kwargs.setdefault("limit", 50)
        kwargs.setdefault("cursor", None)
        return self.app.list_price_alerts(**kwargs)

    def _read(self, alert_id, **kwargs):
        kwargs.setdefault("user_id", self.user)
        return self.app.mark_price_alert_read(alert_id=alert_id, **kwargs)

    def _assert_status(self, expected, call):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            call()
        self.assertEqual(ctx.exception.status_code, expected, ctx.exception.detail)
        return ctx.exception

    def _alert_in_db(self, alert_id):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT read, delivered_at FROM price_alerts WHERE id = %s",
                (alert_id,),
            )
            return cur.fetchone()


class AlertsReadTests(AlertsFixture):
    """Camada 2: os campos estruturados, a ordem, a paginação e a leitura."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_alerts_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_alerts_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_store_price_unit_and_date_come_from_the_observation_not_from_message(self):
        ref = self._observation(PROD_RICE, STORE_A, OBSERVED_DATE, "0.03100000")
        self._alert(price_ref_id=ref, var_pct="-12.34",
                    message="R$ 1,00 no Mercado Inventado (99% de queda)")

        body = self._list()
        self.assertEqual(len(body["alerts"]), 1)
        alert = body["alerts"][0]
        self.assertEqual(alert["structure_state"], "OBSERVED")
        self.assertEqual(str(alert["store_id"]), STORE_A)
        self.assertEqual(alert["store_name"], STORE_NAME[STORE_A])
        self.assertEqual(alert["price"], Decimal("0.03100000"))
        self.assertEqual(alert["base_unit"], "G")
        self.assertEqual(alert["observed_at"], OBSERVED_DATE)
        self.assertEqual(alert["var_pct"], Decimal("-12.34"))
        # O texto livre continua no payload, e nenhum campo estruturado o leu.
        self.assertIn("Mercado Inventado", alert["message"])
        self.assertNotEqual(alert["store_name"], "Mercado Inventado")
        self.assertNotEqual(alert["price"], Decimal("1.00"))

    def test_the_list_is_ordered_from_the_most_recent_and_breaks_ties_by_id(self):
        ref = self._observation()
        same_instant = datetime(2026, 10, 3, 12, 0, tzinfo=timezone.utc)
        older = self._alert(price_ref_id=ref, created_at=datetime(2026, 10, 1, 8, 0,
                                                                tzinfo=timezone.utc))
        tie_a = self._alert(price_ref_id=ref, created_at=same_instant)
        tie_b = self._alert(price_ref_id=ref, created_at=same_instant)
        newest = self._alert(price_ref_id=ref, created_at=datetime(2026, 10, 5, 9, 0,
                                                                  tzinfo=timezone.utc))

        body = self._list()
        returned = [str(alert["id"]) for alert in body["alerts"]]
        # Desempate por id DESC: a ordem do empate nao depende da ordem de insercao.
        expected = [newest] + sorted([tie_a, tie_b], reverse=True) + [older]
        self.assertEqual(returned, expected)

        # Duas chamadas devolvem a mesma ordem (nenhum empate nao determinístico).
        self.assertEqual([str(a["id"]) for a in self._list()["alerts"]], returned)

    def test_the_keyset_cursor_walks_every_alert_once(self):
        ref = self._observation()
        created = [datetime(2026, 10, day, 10, 0, tzinfo=timezone.utc) for day in (1, 2, 3, 4, 5)]
        ids = [self._alert(price_ref_id=ref, created_at=stamp) for stamp in created]
        expected = list(reversed(ids))

        seen, cursor, pages = [], None, 0
        while True:
            body = self._list(limit=2, cursor=cursor)
            pages += 1
            self.assertLessEqual(pages, 5, "a paginacao nao terminou")
            self.assertEqual(body["scope"]["limit"], 2)
            self.assertEqual(body["scope"]["returned"], len(body["alerts"]))
            seen.extend(str(alert["id"]) for alert in body["alerts"])
            if not body["scope"]["has_more"]:
                self.assertIsNone(body["scope"]["next_cursor"])
                break
            self.assertTrue(body["scope"]["next_cursor"])
            self.assertIn("há mais", body["scope"]["label"])
            cursor = body["scope"]["next_cursor"]

        self.assertEqual(seen, expected, "pulou, repetiu ou reordenou alerta")
        self.assertEqual(len(set(seen)), 5)
        self.assertEqual(pages, 3)

    def test_the_totals_describe_the_whole_recut_not_the_page(self):
        ref = self._observation()
        self._alert(price_ref_id=ref, created_at=datetime(2026, 10, 5, 10, 0, tzinfo=timezone.utc))
        self._alert(price_ref_id=ref, read=True,
                    created_at=datetime(2026, 10, 4, 10, 0, tzinfo=timezone.utc))
        self._alert(price_ref_id=ref, read=True,
                    created_at=datetime(2026, 10, 3, 10, 0, tzinfo=timezone.utc))

        body = self._list(limit=1)
        self.assertEqual(body["scope"]["returned"], 1)
        self.assertEqual(body["scope"]["total"], 3)
        self.assertEqual(body["scope"]["unread_total"], 1)
        self.assertIn("1 de 3 alerta(s) nesta página", body["scope"]["label"])
        self.assertIn("1 sem leitura", body["scope"]["label"])

        # A segunda pagina ve o mesmo total do recorte (nao o da pagina).
        second = self._list(limit=1, cursor=body["scope"]["next_cursor"])
        self.assertEqual(second["scope"]["total"], 3)
        self.assertEqual(second["scope"]["unread_total"], 1)

    def test_an_alert_whose_price_reference_was_deleted_stays_in_the_list_unstructured(self):
        ref = self._observation()
        alert_id = self._alert(price_ref_id=ref, message="Queda no mercado sintetico")
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM price_refs WHERE id = %s", (ref,))

        body = self._list()
        alert = body["alerts"][0]
        self.assertEqual(str(alert["id"]), alert_id)
        self.assertEqual(alert["structure_state"], "PRICE_REF_MISSING")
        self.assertIsNone(alert["store_id"])
        self.assertIsNone(alert["store_name"])
        self.assertIsNone(alert["price"])
        self.assertIsNone(alert["base_unit"])
        self.assertIsNone(alert["observed_at"])
        # A variacao continua sendo a do alerta: ela e' do alerta, nao da view.
        self.assertEqual(alert["var_pct"], Decimal("-12.34"))

    def test_var_pct_is_preserved_with_its_two_decimals_at_the_boundary(self):
        ref = self._observation()
        self._alert(price_ref_id=ref, alert_type="PRICE_DROP", var_pct="-10.00",
                    created_at=datetime(2026, 10, 4, 10, 0, tzinfo=timezone.utc))
        self._alert(price_ref_id=ref, alert_type="PRICE_RISE", var_pct="10.00",
                    created_at=datetime(2026, 10, 5, 10, 0, tzinfo=timezone.utc))
        self._alert(price_ref_id=ref, alert_type="PRICE_DROP", var_pct="-37.50",
                    created_at=datetime(2026, 10, 3, 10, 0, tzinfo=timezone.utc))

        body = self._list()
        self.assertEqual([alert["var_pct"] for alert in body["alerts"]],
                         [Decimal("10.00"), Decimal("-10.00"), Decimal("-37.50")])
        self.assertEqual(body["scope"]["threshold_pct"], Decimal("10"))

    def test_marking_read_persists_and_repeating_it_changes_nothing(self):
        ref = self._observation()
        delivered = datetime(2026, 10, 5, 9, 0, tzinfo=timezone.utc)
        alert_id = self._alert(price_ref_id=ref, delivered_at=delivered)

        first = self._read(alert_id)
        self.assertIs(first["changed"], True)
        self.assertIs(first["alert"]["read"], True)
        self.assertEqual(str(first["alert"]["id"]), alert_id)
        # Mesmo formato da lista: os campos estruturados vem junto.
        self.assertEqual(first["alert"]["store_name"], STORE_NAME[STORE_A])
        self.assertEqual(first["alert"]["price"], Decimal(PRODUCT[PROD_RICE][2]))

        stored = self._alert_in_db(alert_id)
        self.assertIs(stored["read"], True)
        self.assertEqual(stored["delivered_at"], delivered)

        second = self._read(alert_id)
        self.assertIs(second["changed"], False)
        self.assertIs(second["alert"]["read"], True)
        self.assertEqual(self._alert_in_db(alert_id)["delivered_at"], delivered)

    def test_marking_read_an_unknown_alert_is_404_and_leaves_the_base_untouched(self):
        ref = self._observation()
        alert_id = self._alert(price_ref_id=ref)
        self._assert_status(404, lambda: self._read(str(uuid.uuid4())))
        self._assert_status(422, lambda: self._read("nao-e-uuid"))
        self.assertIs(self._alert_in_db(alert_id)["read"], False)

    def test_a_holder_without_alerts_gets_an_empty_recut_with_zero_totals(self):
        body = self._list()
        self.assertEqual(body["alerts"], [])
        self.assertEqual(body["scope"]["returned"], 0)
        self.assertEqual(body["scope"]["total"], 0)
        self.assertEqual(body["scope"]["unread_total"], 0)
        self.assertIs(body["scope"]["has_more"], False)
        self.assertIsNone(body["scope"]["next_cursor"])
        self.assertIn("fim da lista", body["scope"]["label"])
        self.assertIn("nenhum sem leitura", body["scope"]["label"])


class AlertsRlsTests(AlertsFixture):
    """Camada 3: `hs_app` + RLS -- o alerta do outro titular nao aparece."""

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
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-10-05', 9.99000000, 'G')
                    RETURNING id
                    """,
                    (cls.other, PROD_RICE, STORE_B),
                )
                cls.other_ref = str(cur.fetchone()["id"])
                cur.execute(
                    """
                    INSERT INTO price_alerts
                        (user_id, product_id, price_ref_id, alert_type, var_pct,
                         message, read, channel, dedup_key, created_at)
                    VALUES (%s, %s, %s, 'PRICE_RISE', 55.55, 'Alerta do outro titular',
                            FALSE, 'in_app', %s, '2026-10-05 11:00:00+00')
                    RETURNING id
                    """,
                    (cls.other, PROD_RICE, cls.other_ref, str(uuid.uuid4())),
                )
                cls.other_alert = str(cur.fetchone()["id"])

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
        spec = importlib.util.spec_from_file_location("hs_alerts_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_alerts_main_rls": module}):
            spec.loader.exec_module(module)
        self.app = module

    def test_the_other_holders_alert_is_neither_listed_nor_counted(self):
        ref = self._observation(PROD_RICE, STORE_A, OBSERVED_DATE)
        mine = self._alert(price_ref_id=ref)

        body = self._list()
        self.assertEqual([str(alert["id"]) for alert in body["alerts"]], [mine])
        self.assertEqual(body["scope"]["total"], 1)
        self.assertEqual(body["scope"]["unread_total"], 1)
        self.assertNotIn(55.55, [float(a["var_pct"]) for a in body["alerts"]])

    def test_marking_read_another_holders_alert_is_404_and_changes_nothing(self):
        self._assert_status(404, lambda: self._read(self.other_alert))
        self.assertIs(self._alert_in_db(self.other_alert)["read"], False)

        # E o alerta do outro continua visivel para ele mesmo (nada foi apagado).
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM price_alerts WHERE user_id = %s",
                        (self.other,))
            self.assertEqual(cur.fetchone()["n"], 1)


if __name__ == "__main__":
    unittest.main()

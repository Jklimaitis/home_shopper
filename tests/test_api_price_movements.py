"""Contrato de leitura da movimentacao de preco por produto/loja (P06 = A, P08 = A).

Tres camadas, como no resto da suite de rotas:

Camada 1 (ASGI, banco stubado): autenticacao, 422 de `window_days`/`limit`/`as_of`
antes de qualquer acesso ao banco, o formato no fio (Decimal como string --
`-10.00` e' `-10.00`, nao `-9.999999`), os estados sem base de comparacao e o
fato de a rota NAO classificar o movimento (o limiar +-10% e' da tela).

Camada 2 (integracao, banco descartavel, papel dono): uma linha por par
(produto, loja, base_unit) com a ultima observacao DENTRO da janela, `samples`
contado na janela pedida (nao o `samples_30d` fixo da view), `var_pct` exato na
borda de +-10%, unidade heterogenea em duas linhas (nunca agregada), par sem
observacao anterior com nulos, janela ancorada no DADO (`as_of`) e inclusiva nas
duas pontas, ordem deterministica e limite explicito com totais do recorte.

Camada 3 (integracao, `hs_app` + RLS): o preco do outro titular nao entra na
lista nem nos totais, e a ancora padrao continua sendo a ultima observacao DESTE
titular.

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
# Mesma senha de tests/test_api_coverage.py: as classes rodam no MESMO banco
# descartavel.
APP_ROLE_PASSWORD = "ci_login_test"

# Ids proprios desta suite: `stores.cnpj` e `products (name, brand)` sao UNIQUE e
# as outras suites de rota semeiam no MESMO banco -- reaproveitar id faria o
# primeiro seed vencer e mudaria o fixture da outra suite.
STORE_A = "7f7f7f7f-0000-4000-8000-0000000000a1"
STORE_B = "7f7f7f7f-0000-4000-8000-0000000000b1"
CAT = "7f7c7c7c-0000-4000-8000-000000000001"
PROD_RICE = "7f7b7b7b-0000-4000-8000-000000000001"
PROD_MILK = "7f7b7b7b-0000-4000-8000-000000000002"
PROD_OIL = "7f7b7b7b-0000-4000-8000-000000000003"

STORE_NAME = {
    STORE_A: "Synthetic Movement Market A",
    STORE_B: "Synthetic Movement Market B",
}
# CNPJ proprio deste modulo: `tests/test_api_monthly_spend.py` usa ...0301/0302 com
# OUTROS ids de loja, e `uk_stores_cnpj` faz o INSERT com ON CONFLICT DO NOTHING ser
# descartado -- a loja deste modulo nao existia e o price_refs caia em FK quebrada.
STORE_CNPJ = {
    STORE_A: "90000000000303",
    STORE_B: "90000000000304",
}
# (nome, base_unit padrao, preco padrao)
PRODUCT = {
    PROD_RICE: ("ARROZ MOVIMENTO 5KG", "G", "0.02500000"),
    PROD_MILK: ("LEITE MOVIMENTO 1L", "ML", "0.00400000"),
    PROD_OIL: ("OLEO MOVIMENTO 900ML", "UN", "7.99000000"),
}

ANCHOR = date(2026, 10, 5)          # ancora do fixture (dado, nunca hoje)
WINDOW_START_30 = date(2026, 9, 6)  # ANCHOR - 29 (inclusivo)


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────

def load_auth():
    spec = importlib.util.spec_from_file_location("hs_mov_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """O que o stub devolve por consulta, e o registro do que foi pedido."""

    _UNSET = object()

    def __init__(self, movements=(), totals=_UNSET):
        self.movements = list(movements)
        # None = consulta de totais sem linha (banco fora do contrato -> 503).
        self.totals = ({"total": len(self.movements), "mixed_unit_pairs": 0,
                        "as_of": ANCHOR} if totals is self._UNSET else totals)
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "AS mixed_unit_pairs" in sql:
            self._rows = [] if self.recorder.totals is None else [self.recorder.totals]
        elif "FROM latest l" in sql:
            self._rows = list(self.recorder.movements)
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
    spec = importlib.util.spec_from_file_location("hs_mov_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth,
                                  "hs_mov_main": module}):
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


def movement_row(**overrides):
    """Uma linha do SELECT de movimentos, com os campos completos."""
    row = {
        "product_id": uuid.UUID(PROD_RICE),
        "product_name": PRODUCT[PROD_RICE][0],
        "store_id": uuid.UUID(STORE_A),
        "store_name": STORE_NAME[STORE_A],
        "base_unit": "G",
        "price": Decimal("0.02300000"),
        "observed_at": ANCHOR,
        "previous_observed_at": date(2026, 9, 20),
        "previous_price": Decimal("0.02500000"),
        "var_pct": Decimal("-8.00"),
        "samples": 3,
        "gap_days": 15,
        "pair_unit_count": 1,
    }
    row.update(overrides)
    return row


class PriceMovementsAsgiTests(unittest.TestCase):
    """Camada ASGI: quem le, com que erro, e o que sai no fio."""

    def _token(self, auth):
        return auth.create_access_token(str(uuid.uuid4()))

    def test_the_route_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "GET", "/price-movements")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_window_and_limit_out_of_range_are_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        for query in (b"window_days=0", b"window_days=366", b"limit=0", b"limit=201"):
            status, _ = request(app, "GET", "/price-movements",
                                token=self._token(auth), query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [])

    def test_a_malformed_as_of_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        for query in (b"as_of=ontem", b"as_of=2026-13-01", b"as_of=05/10/2026"):
            status, _ = request(app, "GET", "/price-movements",
                                token=self._token(auth), query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [])

    def test_the_wire_format_is_the_declared_one(self):
        recorder = Recorder(movements=[movement_row()],
                            totals={"total": 1, "mixed_unit_pairs": 0, "as_of": ANCHOR})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth))
        self.assertEqual(status, 200, body)

        scope = body["scope"]
        self.assertEqual(scope["window_days"], 30)
        self.assertEqual(scope["as_of"], "2026-10-05")
        self.assertEqual(scope["window_start"], "2026-09-06")
        self.assertEqual(scope["window_end"], "2026-10-05")
        self.assertIn("inclusiva nas duas pontas", scope["window_rule"])
        self.assertIn("nunca CURRENT_DATE", scope["window_rule"])
        self.assertIn("observacao ANTERIOR", scope["comparison_rule"])
        self.assertEqual(scope["ordering"],
                         "observed_at DESC, product_name ASC, store_name ASC, "
                         "base_unit ASC, product_id ASC, store_id ASC")
        self.assertTrue(scope["ordering_rule"])
        self.assertEqual(scope["limit"], 50)
        self.assertEqual(scope["returned"], 1)
        self.assertEqual(scope["total"], 1)
        self.assertFalse(scope["has_more"])
        self.assertEqual(scope["threshold_pct"], "10")
        self.assertIn("INCLUSIVO", scope["threshold_rule"])
        self.assertIn("nao classifica", scope["threshold_rule"])
        self.assertIn("MIXED_UNITS", scope["mixed_units_rule"])
        self.assertEqual(scope["mixed_unit_pairs"], 0)
        self.assertTrue(scope["no_pair_label"])
        self.assertTrue(scope["no_base_label"])
        self.assertIn("recorte próprio do titular", scope["label"])
        self.assertIn("1 de 1 par(es) produto/loja/unidade", scope["label"])
        self.assertIn("observação mais recente primeiro", scope["label"])

        item = body["movements"][0]
        # Decimal no fio e' string: preco e variacao exata nao passam por float.
        self.assertEqual(item["price"], "0.02300000")
        self.assertEqual(item["previous_price"], "0.02500000")
        self.assertEqual(item["var_pct"], "-8.00")
        self.assertIsInstance(item["var_pct"], str)
        self.assertEqual(item["base_unit"], "G")
        self.assertEqual(item["observed_at"], "2026-10-05")
        self.assertEqual(item["previous_observed_at"], "2026-09-20")
        self.assertEqual(item["samples"], 3)
        self.assertEqual(item["gap_days"], 15)
        self.assertEqual(item["pair_unit_count"], 1)
        self.assertEqual(item["state"], "COMPARED")
        self.assertEqual(item["store_id"], STORE_A)
        self.assertEqual(item["store_name"], STORE_NAME[STORE_A])
        self.assertEqual(item["product_id"], PROD_RICE)
        self.assertEqual(item["product_name"], PRODUCT[PROD_RICE][0])

    def test_the_route_publishes_the_exact_var_pct_at_the_inclusive_threshold(self):
        # P06 = A: a borda e' |variacao| = 10% INCLUSIVE, e a classe (queda/alta/
        # estavel) e' da TELA -- a rota nao pode publica-la nem rearredondar.
        recorder = Recorder(movements=[
            movement_row(var_pct=Decimal("-10.00")),
            movement_row(product_id=uuid.UUID(PROD_MILK),
                         product_name=PRODUCT[PROD_MILK][0],
                         base_unit="ML", var_pct=Decimal("10.00"),
                         price=Decimal("0.00440000"),
                         previous_price=Decimal("0.00400000")),
        ], totals={"total": 2, "mixed_unit_pairs": 0, "as_of": ANCHOR})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth))
        self.assertEqual(status, 200, body)
        self.assertEqual([m["var_pct"] for m in body["movements"]], ["-10.00", "10.00"])
        for item in body["movements"]:
            self.assertEqual(item["state"], "COMPARED")
            self.assertNotIn("movement_class", item)
            self.assertNotIn("classification", item)
            self.assertNotIn(item["var_pct"], ("DROP", "RISE", "STABLE"))
        self.assertEqual(body["scope"]["threshold_pct"], "10")

    def test_a_pair_without_a_previous_observation_comes_with_nulls_not_zero(self):
        recorder = Recorder(movements=[movement_row(
            previous_price=None, previous_observed_at=None, var_pct=None,
            gap_days=None, samples=1,
        )], totals={"total": 1, "mixed_unit_pairs": 0, "as_of": ANCHOR})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth))
        self.assertEqual(status, 200, body)
        item = body["movements"][0]
        self.assertEqual(item["state"], "NO_PREVIOUS")
        self.assertIsNone(item["var_pct"])
        self.assertIsNone(item["previous_price"])
        self.assertIsNone(item["previous_observed_at"])
        self.assertIsNone(item["gap_days"])
        self.assertEqual(item["samples"], 1)
        self.assertIn("primeira observacao", body["scope"]["no_pair_label"])

    def test_a_previous_observation_that_cannot_be_a_base_is_not_zero(self):
        # Preco anterior zero: a view nao calcula var_pct, e 0 afirmaria que o
        # preco nao mudou.
        recorder = Recorder(movements=[movement_row(
            previous_price=Decimal("0.00000000"), var_pct=None, gap_days=9,
        )], totals={"total": 1, "mixed_unit_pairs": 0, "as_of": ANCHOR})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth))
        self.assertEqual(status, 200, body)
        item = body["movements"][0]
        self.assertEqual(item["state"], "NO_VARIATION_BASE")
        self.assertIsNone(item["var_pct"])
        # Zero nao tem digitos significativos: o que importa e' o valor, nao a
        # grafia ("0E-8" e' 0).
        self.assertEqual(Decimal(item["previous_price"]), Decimal("0"))
        self.assertIn("zero", body["scope"]["no_variation_base_label"])

    def test_mixed_units_come_as_two_rows_and_are_never_aggregated(self):
        recorder = Recorder(movements=[
            movement_row(base_unit="G", pair_unit_count=2,
                         price=Decimal("0.02500000"), var_pct=Decimal("-5.00")),
            movement_row(base_unit="ML", pair_unit_count=2,
                         price=Decimal("0.00410000"), var_pct=Decimal("2.50"),
                         observed_at=date(2026, 10, 4)),
        ], totals={"total": 2, "mixed_unit_pairs": 1, "as_of": ANCHOR})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth))
        self.assertEqual(status, 200, body)

        rows = body["movements"]
        self.assertEqual(len(rows), 2, "unidades diferentes no mesmo item")
        self.assertEqual({row["base_unit"] for row in rows}, {"G", "ML"})
        self.assertEqual([row["pair_unit_count"] for row in rows], [2, 2])
        self.assertEqual([row["price"] for row in rows], ["0.02500000", "0.00410000"])
        self.assertEqual(body["scope"]["mixed_unit_pairs"], 1)
        self.assertIn("1 par(es) com mais de uma unidade", body["scope"]["label"])
        for row in rows:
            self.assertEqual(str(row["store_id"]), STORE_A)
            self.assertEqual(str(row["product_id"]), PROD_RICE)

    def test_an_empty_recut_says_so_and_keeps_the_anchor_null(self):
        recorder = Recorder(movements=[],
                            totals={"total": 0, "mixed_unit_pairs": 0, "as_of": None})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["movements"], [])
        self.assertEqual(body["scope"]["total"], 0)
        self.assertEqual(body["scope"]["returned"], 0)
        self.assertFalse(body["scope"]["has_more"])
        self.assertIsNone(body["scope"]["as_of"])
        self.assertIsNone(body["scope"]["window_start"])
        self.assertIsNone(body["scope"]["window_end"])
        self.assertIn("sem observação na janela de 30 dias", body["scope"]["label"])

    def test_the_totals_describe_the_whole_recut_not_the_page(self):
        recorder = Recorder(movements=[movement_row()],
                            totals={"total": 5, "mixed_unit_pairs": 2, "as_of": ANCHOR})
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth),
                               query_string=b"limit=1")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"]["returned"], 1)
        self.assertEqual(body["scope"]["total"], 5)
        self.assertTrue(body["scope"]["has_more"])
        self.assertEqual(body["scope"]["limit"], 1)
        self.assertIn("1 de 5 par(es) produto/loja/unidade", body["scope"]["label"])
        self.assertIn("há mais", body["scope"]["label"])

    def test_a_totals_result_without_a_row_is_a_503_not_an_empty_list(self):
        recorder = Recorder(movements=[], totals=None)
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/price-movements", token=self._token(auth))
        self.assertEqual(status, 503)
        self.assertEqual(body, {"detail": "Movimentação indisponível"})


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
                VALUES (%s, 'Synthetic Movements')
                ON CONFLICT DO NOTHING
                """,
                (CAT,),
            )
            for product_id, (name, base_unit, _price) in PRODUCT.items():
                cur.execute(
                    """
                    INSERT INTO products (id, name, category_id, base_unit)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (product_id, name, CAT, base_unit),
                )


class MovementsFixture(unittest.TestCase):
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

    def _observation(self, product=PROD_RICE, store=STORE_A, ref_date=ANCHOR,
                     price=None, base_unit=None, user_id=None):
        """Uma observacao de preco do titular; devolve o id da referencia."""
        name, default_unit, default_price = PRODUCT[product]
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (user_id or self.user, product, store, ref_date,
                     Decimal(price or default_price), base_unit or default_unit),
                )
                return str(cur.fetchone()["id"])

    def _other_user(self):
        other = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(id, name, email) VALUES(%s, 'Outro', %s)",
                    (other, other + "@example.invalid"),
                )
        self.addCleanup(self._drop_user, other)
        return other

    def _drop_user(self, user_id):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (user_id,))

    # -- helpers -------------------------------------------------------------

    def _list(self, **kwargs):
        kwargs.setdefault("user_id", self.user)
        kwargs.setdefault("window_days", 30)
        kwargs.setdefault("as_of", None)
        kwargs.setdefault("limit", 50)
        return self.app.list_price_movements(**kwargs)

    def _by_key(self, body):
        """{(produto, loja, unidade): linha} -- o item e' o par/unidade."""
        return {(str(m["product_id"]), str(m["store_id"]), m["base_unit"]): m
                for m in body["movements"]}

    def _assert_status(self, expected, call):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            call()
        self.assertEqual(ctx.exception.status_code, expected, ctx.exception.detail)
        return ctx.exception


class MovementsReadTests(MovementsFixture):
    """Camada 2: o par/unidade, a janela, a variacao exata e a ordem."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_mov_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_mov_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_one_row_per_pair_with_the_latest_observation_in_the_window(self):
        self._observation(ref_date=date(2026, 9, 20), price="0.02500000")
        self._observation(ref_date=date(2026, 9, 27), price="0.02300000")
        self._observation(ref_date=ANCHOR, price="0.02530000")

        body = self._list()
        self.assertEqual(len(body["movements"]), 1, "mais de uma linha para o mesmo par")
        item = body["movements"][0]
        self.assertEqual(item["observed_at"], ANCHOR)
        self.assertEqual(item["price"], Decimal("0.02530000"))
        self.assertEqual(item["previous_observed_at"], date(2026, 9, 27))
        self.assertEqual(item["previous_price"], Decimal("0.02300000"))
        self.assertEqual(item["gap_days"], 8)
        self.assertEqual(item["var_pct"], Decimal("10.00"))
        self.assertEqual(item["samples"], 3)   # as tres estao na janela de 30 dias
        self.assertEqual(item["pair_unit_count"], 1)
        self.assertEqual(item["state"], "COMPARED")
        self.assertEqual(item["base_unit"], "G")
        self.assertEqual(item["store_name"], STORE_NAME[STORE_A])

    def test_the_window_is_inclusive_at_both_ends_and_anchored_on_the_data(self):
        self._observation(ref_date=date(2026, 9, 5))    # 1 dia antes da janela
        self._observation(ref_date=WINDOW_START_30)     # borda esquerda (inclusiva)
        self._observation(ref_date=ANCHOR)              # borda direita (inclusiva)

        narrow = self._list()
        self.assertEqual(narrow["scope"]["as_of"], ANCHOR,
                         "a ancora padrao nao e' a ultima observacao do titular")
        self.assertEqual(narrow["scope"]["window_start"], WINDOW_START_30)
        item = narrow["movements"][0]
        self.assertEqual(item["observed_at"], ANCHOR)
        # A observacao de 2026-09-05 esta FORA da janela de 30 dias: nao conta
        # amostra nem vira par de comparacao.
        self.assertEqual(item["samples"], 2)
        self.assertEqual(item["previous_observed_at"], WINDOW_START_30)

        wide = self._list(window_days=31)
        self.assertEqual(wide["scope"]["window_start"], date(2026, 9, 5))
        self.assertEqual(wide["movements"][0]["samples"], 3)

    def test_as_of_moves_the_window_and_is_never_current_date(self):
        self._observation(ref_date=date(2026, 9, 20), price="0.02500000")
        self._observation(ref_date=ANCHOR, price="0.02300000")

        anchored = self._list(as_of=date(2026, 9, 25))
        self.assertEqual(anchored["scope"]["as_of"], date(2026, 9, 25))
        self.assertEqual(anchored["scope"]["window_end"], date(2026, 9, 25))
        self.assertEqual(len(anchored["movements"]), 1)
        item = anchored["movements"][0]
        self.assertEqual(item["observed_at"], date(2026, 9, 20))
        self.assertEqual(item["state"], "NO_PREVIOUS")
        self.assertIsNone(item["var_pct"])

        # A mesma base, com ancora posterior, esconde o par que ainda nao existia
        # naquela data: a janela segue o DADO pedido, nao o relogio.
        before = self._list(as_of=date(2026, 9, 1))
        self.assertEqual(before["movements"], [])
        self.assertEqual(before["scope"]["total"], 0)

    def test_var_pct_is_exact_at_the_inclusive_ten_percent_boundary(self):
        # -10,00% exato: 10,00 -> 9,00
        self._observation(product=PROD_RICE, ref_date=date(2026, 10, 4),
                          price="10.00000000")
        self._observation(product=PROD_RICE, ref_date=ANCHOR, price="9.00000000")
        # +10,00% exato: 10,00 -> 11,00 (mesma loja, outro produto)
        self._observation(product=PROD_OIL, ref_date=date(2026, 10, 4),
                          price="10.00000000")
        self._observation(product=PROD_OIL, ref_date=ANCHOR, price="11.00000000")

        rows = self._by_key(self._list())
        drop = rows[(PROD_RICE, STORE_A, "G")]
        rise = rows[(PROD_OIL, STORE_A, "UN")]
        self.assertEqual(drop["var_pct"], Decimal("-10.00"))
        self.assertEqual(rise["var_pct"], Decimal("10.00"))
        # A rota nao classifica: a faixa +-10% e' da tela (P06 = A).
        for row in (drop, rise):
            self.assertEqual(row["state"], "COMPARED")
            self.assertNotIn("movement_class", row)
        self.assertEqual(self._list()["scope"]["threshold_pct"], Decimal("10"))

    def test_mixed_units_come_as_two_rows_and_are_never_aggregated(self):
        self._observation(product=PROD_RICE, store=STORE_A,
                          ref_date=date(2026, 9, 20), price="0.02500000",
                          base_unit="G")
        self._observation(product=PROD_RICE, store=STORE_A, ref_date=ANCHOR,
                          price="0.00410000", base_unit="ML")

        body = self._list()
        self.assertEqual(len(body["movements"]), 2,
                         "unidades diferentes foram agregadas no mesmo item")
        rows = self._by_key(body)
        self.assertEqual(set(rows), {(PROD_RICE, STORE_A, "G"),
                                     (PROD_RICE, STORE_A, "ML")})
        # Cada linha tem o preco da SUA unidade, e nenhuma media entre elas.
        self.assertEqual(rows[(PROD_RICE, STORE_A, "G")]["price"], Decimal("0.02500000"))
        self.assertEqual(rows[(PROD_RICE, STORE_A, "ML")]["price"], Decimal("0.00410000"))
        for row in rows.values():
            self.assertEqual(row["pair_unit_count"], 2)
        self.assertEqual(body["scope"]["mixed_unit_pairs"], 1)
        self.assertEqual(body["scope"]["total"], 2)
        # Unidades diferentes nao formam par de comparacao: var_pct e' nulo nas
        # duas (a anterior de cada unidade nao existe).
        self.assertEqual([row["var_pct"] for row in rows.values()], [None, None])
        self.assertEqual({row["state"] for row in rows.values()}, {"NO_PREVIOUS"})

    def test_a_pair_without_a_previous_observation_comes_with_nulls(self):
        self._observation(product=PROD_MILK, store=STORE_B)

        body = self._list()
        self.assertEqual(len(body["movements"]), 1)
        item = body["movements"][0]
        self.assertEqual(item["state"], "NO_PREVIOUS")
        self.assertIsNone(item["var_pct"])
        self.assertIsNone(item["previous_price"])
        self.assertIsNone(item["previous_observed_at"])
        self.assertIsNone(item["gap_days"])
        self.assertEqual(item["samples"], 1)
        self.assertEqual(item["price"], Decimal("0.00400000"))
        self.assertEqual(item["base_unit"], "ML")

    def test_a_previous_observation_outside_the_window_keeps_its_gap(self):
        # O par existe, mas a comparacao e' contra uma observacao de janeiro: a
        # rota publica o fato (gap_days, as duas datas) e a tela decide o que
        # fazer com isso -- nao inventa uma variacao "de 30 dias".
        self._observation(ref_date=date(2026, 1, 1), price="0.02000000")
        self._observation(ref_date=ANCHOR, price="0.02500000")

        body = self._list()
        item = body["movements"][0]
        self.assertEqual(item["observed_at"], ANCHOR)
        self.assertEqual(item["previous_observed_at"], date(2026, 1, 1))
        self.assertEqual(item["gap_days"], 277)
        self.assertEqual(item["var_pct"], Decimal("25.00"))
        self.assertEqual(item["samples"], 1)
        self.assertEqual(item["state"], "COMPARED")
        self.assertIn("qualquer data", body["scope"]["comparison_rule"])

    def test_samples_counts_the_requested_window_not_a_fixed_thirty_days(self):
        for day in (1, 3, 5):
            self._observation(ref_date=date(2026, 10, day),
                              price=f"0.02{day}00000")

        wide = self._list(window_days=30)
        self.assertEqual(wide["movements"][0]["samples"], 3)

        # Janela de 2 dias: so a observacao de 2026-10-05 esta dentro. Se a rota
        # reusasse `samples_30d` da view, este numero seria 3.
        narrow = self._list(window_days=2)
        self.assertEqual(narrow["movements"][0]["samples"], 1)
        self.assertEqual(narrow["scope"]["window_start"], date(2026, 10, 4))

    def test_the_order_is_deterministic_and_the_limit_is_explicit(self):
        self._observation(product=PROD_RICE, store=STORE_A, ref_date=ANCHOR)
        self._observation(product=PROD_OIL, store=STORE_A, ref_date=date(2026, 10, 4))
        self._observation(product=PROD_MILK, store=STORE_B, ref_date=date(2026, 10, 3))

        body = self._list()
        order = [(str(m["product_id"]), m["observed_at"]) for m in body["movements"]]
        self.assertEqual(order, [(PROD_RICE, ANCHOR),
                                 (PROD_OIL, date(2026, 10, 4)),
                                 (PROD_MILK, date(2026, 10, 3))])
        # Duas chamadas devolvem a mesma ordem (nenhum empate nao deterministico).
        self.assertEqual([(str(m["product_id"]), m["observed_at"])
                          for m in self._list()["movements"]], order)

        page = self._list(limit=2)
        self.assertEqual(page["scope"]["returned"], 2)
        self.assertEqual(page["scope"]["total"], 3)
        self.assertTrue(page["scope"]["has_more"])
        self.assertEqual(page["scope"]["limit"], 2)
        self.assertEqual([str(m["product_id"]) for m in page["movements"]],
                         [PROD_RICE, PROD_OIL])
        self.assertIn("há mais", page["scope"]["label"])

    def test_the_anchor_is_the_holders_own_last_observation(self):
        other = self._other_user()
        self._observation(ref_date=date(2026, 9, 20), price="0.02500000")
        self._observation(ref_date=ANCHOR, price="0.02300000")
        # O outro titular tem uma observacao mais recente: ela nao move a minha
        # ancora nem entra na minha lista.
        self._observation(user_id=other, ref_date=date(2026, 12, 1),
                          price="0.01000000")

        body = self._list()
        self.assertEqual(body["scope"]["as_of"], ANCHOR)
        self.assertEqual(body["scope"]["total"], 1)
        self.assertEqual(len(body["movements"]), 1)
        self.assertEqual(body["movements"][0]["price"], Decimal("0.02300000"))
        self.assertEqual(body["movements"][0]["samples"], 2)

    def test_a_holder_without_observations_gets_an_empty_recut(self):
        body = self._list()
        self.assertEqual(body["movements"], [])
        self.assertEqual(body["scope"]["total"], 0)
        self.assertIsNone(body["scope"]["as_of"])
        self.assertEqual(body["scope"]["mixed_unit_pairs"], 0)
        self.assertIn("sem observação", body["scope"]["label"])


class MovementsRlsTests(MovementsFixture):
    """Camada 3: `hs_app` + RLS -- o preco do outro titular nao entra."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other = str(uuid.uuid4())
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute("INSERT INTO users(id, name, email) VALUES(%s, 'Outro', %s)",
                            (cls.other, cls.other + "@example.invalid"))
                # Mesmo produto/loja do titular, preco bem diferente e mais recente.
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-12-01', 0.01000000, 'G')
                    """,
                    (cls.other, PROD_RICE, STORE_A),
                )
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-12-01', 5.00000000, 'UN')
                    """,
                    (cls.other, PROD_OIL, STORE_B),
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
        spec = importlib.util.spec_from_file_location("hs_mov_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_mov_main_rls": module}):
            spec.loader.exec_module(module)
        self.app = module

    def test_the_other_holders_price_never_enters_the_list_nor_the_totals(self):
        self._observation(ref_date=date(2026, 9, 20), price="0.02500000")
        self._observation(ref_date=ANCHOR, price="0.02300000")

        body = self._list()
        self.assertEqual(body["scope"]["total"], 1)
        self.assertEqual(len(body["movements"]), 1)
        self.assertEqual(body["scope"]["as_of"], ANCHOR)
        item = body["movements"][0]
        self.assertEqual(item["price"], Decimal("0.02300000"))
        self.assertEqual(item["samples"], 2)
        self.assertEqual(item["var_pct"], Decimal("-8.00"))
        self.assertEqual(item["store_name"], STORE_NAME[STORE_A])
        # O produto que SO o outro titular observou nao aparece.
        self.assertNotIn(PROD_OIL, {str(m["product_id"]) for m in body["movements"]})

    def test_an_as_of_after_the_other_holders_observation_does_not_borrow_it(self):
        self._observation(ref_date=ANCHOR)

        body = self._list(as_of=date(2026, 12, 1), window_days=90)
        self.assertEqual(body["scope"]["as_of"], date(2026, 12, 1))
        self.assertEqual(body["scope"]["window_start"], date(2026, 9, 3))
        self.assertEqual(len(body["movements"]), 1)
        item = body["movements"][0]
        self.assertEqual(item["price"], Decimal("0.02500000"))
        self.assertEqual(item["observed_at"], ANCHOR)
        self.assertEqual(item["state"], "NO_PREVIOUS")
        # O preco de 2026-12-01 do outro titular nao entra como par nem como
        # ancora: ele nem e' visivel para esta conexao (RLS).
        self.assertNotIn(Decimal("0.01000000"),
                         {m["price"] for m in body["movements"]})


if __name__ == "__main__":
    unittest.main()

"""Contrato do resumo de mercado do recorte (P02, P04 = A, P08 = A).

Tres camadas, como no resto da suite de rotas:

Camada 1 (ASGI, banco stubado): autenticacao, 422 de `window_days`/`limit`/`as_of`
e de `store_ids` malformado antes de qualquer acesso ao banco, 404 de loja
inexistente, o formato no fio (Decimal como string, nunca float), o estado de
cada linha (`COMPARABLE` / `SINGLE_STORE_OBSERVATION` / `MIXED_UNITS`), a
ausencia de agregado quando a base nao e comparavel, o bloco `coverage` separado
do preco e o fato de a rota NAO publicar economia/percentual (P02).

Camada 2 (integracao, banco descartavel, papel dono): mediana exata com numero
impar e par de lojas, `min_price`, uma observacao por loja (a ultima DENTRO da
janela), janela inclusiva nas duas pontas e ancorada no DADO (`as_of`), as
observacoes por loja da linha, unidade heterogenea em duas linhas com agregado
nulo (nunca zero), recorte explicito de lojas, cobertura como contador, ordem
deterministica e limite explicito com totais do recorte inteiro.

Camada 3 (integracao, `hs_app` + RLS): o preco do outro titular nao entra no
agregado, na cobertura nem na ancora.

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
STORE_A = "7f7e7e7e-0000-4000-8000-0000000000a1"
STORE_B = "7f7e7e7e-0000-4000-8000-0000000000b1"
STORE_C = "7f7e7e7e-0000-4000-8000-0000000000c1"
STORE_EMPTY = "7f7e7e7e-0000-4000-8000-0000000000e1"
CAT = "7f7c7c7c-0000-4000-8000-0000000000c1"
PROD_RICE = "7f7d7d7d-0000-4000-8000-000000000001"
PROD_MILK = "7f7d7d7d-0000-4000-8000-000000000002"
PROD_OIL = "7f7d7d7d-0000-4000-8000-000000000003"

STORE_NAME = {
    STORE_A: "Synthetic Market Summary A",
    STORE_B: "Synthetic Market Summary B",
    STORE_C: "Synthetic Market Summary C",
    STORE_EMPTY: "Synthetic Market Summary Empty",
}
STORE_CNPJ = {
    STORE_A: "90000000000305",
    STORE_B: "90000000000306",
    STORE_C: "90000000000307",
    STORE_EMPTY: "90000000000308",
}
# (nome, base_unit padrao, preco padrao)
PRODUCT = {
    PROD_RICE: ("ARROZ RESUMO 5KG", "G", "0.01200000"),
    PROD_MILK: ("LEITE RESUMO 1L", "ML", "0.00400000"),
    PROD_OIL: ("OLEO RESUMO 900ML", "UN", "7.99000000"),
}

ANCHOR = date(2026, 10, 5)          # ancora do fixture (dado, nunca hoje)
WINDOW_START_30 = date(2026, 9, 6)  # ANCHOR - 29 (inclusivo)

# Chaves que NUNCA podem aparecer: resumo de mercado nao e economia (P02).
FORBIDDEN_KEYS = {"savings", "savings_total", "savings_pct", "economy",
                  "economy_pct", "discount", "discount_total", "percent",
                  "percentage", "savings_amount"}


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────

def load_auth():
    spec = importlib.util.spec_from_file_location("hs_mkt_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """O que o stub devolve por consulta, e o registro do que foi pedido."""

    _UNSET = object()

    def __init__(self, prices=(), store_rows=(), stores=None, totals=_UNSET):
        self.prices = list(prices)
        self.store_rows = list(store_rows)
        # None = loja do recorte inexistente (o stub responde so as que existem).
        self.stores = stores
        self.totals = ({
            "as_of": ANCHOR,
            "store_ids": [STORE_A, STORE_B],
            "total": len(self.prices),
            "stores_with_observation": 2,
            "products_with_observation": len(self.prices),
            "observations_in_window": 4,
            "earliest_observation_date": date(2026, 9, 20),
            "latest_observation_date": ANCHOR,
        } if totals is self._UNSET else totals)
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "FROM stores WHERE id = ANY" in sql:
            known = self.recorder.stores
            if known is None:
                self._rows = []
            else:
                requested = (params or [None])[0] or []
                self._rows = [{"id": store_id} for store_id in requested
                              if store_id in known]
        elif "AS stores_with_observation" in sql:
            self._rows = [] if self.recorder.totals is None else [self.recorder.totals]
        elif "FROM per_unit u" in sql:
            self._rows = list(self.recorder.prices)
        elif "WHERE l.product_id = ANY" in sql:
            self._rows = list(self.recorder.store_rows)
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
    spec = importlib.util.spec_from_file_location("hs_mkt_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth,
                                  "hs_mkt_main": module}):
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


def price_row(**overrides):
    """Uma linha (produto, unidade) do SELECT de precos, com os campos completos."""
    row = {
        "product_id": uuid.UUID(PROD_RICE),
        "product_name": PRODUCT[PROD_RICE][0],
        "base_unit": "G",
        "store_count": 2,
        "product_unit_count": 1,
        "min_price": Decimal("0.01100000"),
        "median_price": Decimal("0.01150000"),
    }
    row.update(overrides)
    return row


def store_row(store=STORE_A, **overrides):
    """Uma linha de `stores[]`: a ultima observacao da loja na unidade."""
    row = {
        "product_id": uuid.UUID(PROD_RICE),
        "store_id": uuid.UUID(store),
        "store_name": STORE_NAME[store],
        "base_unit": "G",
        "price": Decimal("0.01100000"),
        "observed_at": ANCHOR,
        "samples": 2,
    }
    row.update(overrides)
    return row


def walk_keys(value):
    """Todas as chaves de um payload aninhado (dicts e listas)."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from walk_keys(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_keys(child)


class MarketSummaryAsgiTests(unittest.TestCase):
    """Camada ASGI: quem le, com que erro, e o que sai no fio."""

    def _token(self, auth):
        return auth.create_access_token(str(uuid.uuid4()))

    def test_the_route_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "GET", "/market-summary")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_window_and_limit_out_of_range_are_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        for query in (b"window_days=0", b"window_days=366", b"limit=0", b"limit=201"):
            status, _ = request(app, "GET", "/market-summary",
                                token=self._token(auth), query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [])

    def test_a_malformed_as_of_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        for query in (b"as_of=ontem", b"as_of=2026-13-01", b"as_of=05/10/2026"):
            status, _ = request(app, "GET", "/market-summary",
                                token=self._token(auth), query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [])

    def test_a_malformed_store_id_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        status, _ = request(app, "GET", "/market-summary",
                            token=self._token(auth),
                            query_string=b"store_ids=nao-e-uuid")
        self.assertEqual(status, 422)
        self.assertEqual(recorder.calls, [])

    def test_an_unknown_store_in_the_recut_is_a_404(self):
        recorder = Recorder(stores={STORE_A})
        app, auth = load_app(recorder)
        status, body = request(
            app, "GET", "/market-summary", token=self._token(auth),
            query_string=f"store_ids={STORE_A}&store_ids={STORE_B}".encode(),
        )
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Loja não encontrada"})

    def test_the_wire_format_is_the_declared_one(self):
        recorder = Recorder(
            prices=[price_row()],
            store_rows=[store_row(STORE_A, price=Decimal("0.01100000")),
                        store_row(STORE_B, price=Decimal("0.01200000"),
                                  observed_at=date(2026, 10, 4), samples=1)],
            totals={"as_of": ANCHOR, "store_ids": [STORE_A, STORE_B], "total": 1,
                    "stores_with_observation": 2, "products_with_observation": 1,
                    "observations_in_window": 4,
                    "earliest_observation_date": date(2026, 9, 20),
                    "latest_observation_date": ANCHOR},
        )
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/market-summary", token=self._token(auth))
        self.assertEqual(status, 200, body)

        scope = body["scope"]
        self.assertEqual(scope["window_days"], 30)
        self.assertEqual(scope["as_of"], "2026-10-05")
        self.assertEqual(scope["window_start"], "2026-09-06")
        self.assertEqual(scope["window_end"], "2026-10-05")
        self.assertIn("inclusiva nas duas pontas", scope["window_rule"])
        self.assertIn("nunca CURRENT_DATE", scope["window_rule"])
        self.assertIn("P04", scope["aggregate_rule"])
        self.assertIn("Media simples", scope["aggregate_rule"])
        self.assertIn("MIXED_UNITS", scope["mixed_units_rule"])
        self.assertTrue(scope["no_comparable_label"])
        self.assertTrue(scope["no_base_label"])
        self.assertEqual(scope["store_mode"], "ALL_WITH_OBSERVATIONS")
        self.assertEqual([str(s) for s in scope["store_ids"]], [STORE_A, STORE_B])
        self.assertEqual(scope["limit"], 50)
        self.assertEqual(scope["returned"], 1)
        self.assertEqual(scope["total"], 1)
        self.assertFalse(scope["has_more"])
        self.assertIn("recorte", scope["label"])
        self.assertIn("1 de 1 linha(s) produto/unidade", scope["label"])
        self.assertIn("preço mediano/mínimo só onde a base é comparável",
                      scope["label"])

        coverage = body["coverage"]
        self.assertEqual(coverage["stores_with_observation"], 2)
        self.assertEqual(coverage["products_with_observation"], 1)
        self.assertEqual(coverage["observations_in_window"], 4)
        self.assertEqual(coverage["earliest_observation_date"], "2026-09-20")
        self.assertEqual(coverage["latest_observation_date"], "2026-10-05")
        self.assertIn("NAO e o bloco GET /coverage", coverage["coverage_rule"])

        item = body["prices"][0]
        self.assertEqual(item["state"], "COMPARABLE")
        # Decimal no fio e' string: o preco nao passa por float.
        self.assertEqual(item["min_price"], "0.01100000")
        self.assertEqual(item["median_price"], "0.01150000")
        self.assertIsInstance(item["median_price"], str)
        self.assertEqual(item["store_count"], 2)
        self.assertEqual(item["product_unit_count"], 1)
        self.assertEqual(item["base_unit"], "G")
        self.assertEqual(len(item["stores"]), 2)
        first = item["stores"][0]
        self.assertEqual(first["store_id"], STORE_A)
        self.assertEqual(first["store_name"], STORE_NAME[STORE_A])
        self.assertEqual(first["price"], "0.01100000")
        self.assertEqual(first["observed_at"], "2026-10-05")
        self.assertEqual(first["samples"], 2)

    def test_the_payload_never_carries_an_economy_indicator(self):
        # P02: resumo de mercado e CONTEXTO, nao economia media.
        recorder = Recorder(prices=[price_row()], store_rows=[store_row()])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/market-summary", token=self._token(auth))
        self.assertEqual(status, 200, body)
        keys = {key.lower() for key in walk_keys(body)}
        self.assertFalse(keys & FORBIDDEN_KEYS,
                         f"chave de economia publicada: {keys & FORBIDDEN_KEYS}")

    def test_a_single_store_row_has_no_aggregate_and_nulls_are_not_zero(self):
        recorder = Recorder(
            prices=[price_row(store_count=1, min_price=Decimal("0.01100000"),
                              median_price=Decimal("0.01100000"))],
            store_rows=[store_row()],
        )
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/market-summary", token=self._token(auth))
        self.assertEqual(status, 200, body)
        item = body["prices"][0]
        self.assertEqual(item["state"], "SINGLE_STORE_OBSERVATION")
        self.assertIsNone(item["min_price"])
        self.assertIsNone(item["median_price"])
        self.assertEqual(item["store_count"], 1)
        # O fato continua visivel: a loja e o preco dela estao na linha.
        self.assertEqual(len(item["stores"]), 1)
        self.assertEqual(item["stores"][0]["price"], "0.01100000")
        self.assertIn("nulos", body["scope"]["no_comparable_label"])

    def test_mixed_units_come_as_two_rows_without_any_aggregate(self):
        recorder = Recorder(
            prices=[
                price_row(base_unit="G", store_count=2, product_unit_count=2),
                price_row(base_unit="ML", store_count=1, product_unit_count=2),
            ],
            store_rows=[
                store_row(STORE_A, base_unit="G", price=Decimal("0.01100000")),
                store_row(STORE_B, base_unit="G", price=Decimal("0.01200000")),
                store_row(STORE_C, base_unit="ML", price=Decimal("0.00400000")),
            ],
        )
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/market-summary", token=self._token(auth))
        self.assertEqual(status, 200, body)

        rows = body["prices"]
        self.assertEqual(len(rows), 2, "unidades diferentes no mesmo item")
        self.assertEqual([row["base_unit"] for row in rows], ["G", "ML"])
        for row in rows:
            self.assertEqual(row["state"], "MIXED_UNITS")
            self.assertIsNone(row["median_price"])
            self.assertIsNone(row["min_price"])
            self.assertEqual(row["product_unit_count"], 2)
        # Cada linha so com as lojas da SUA unidade.
        self.assertEqual({str(s["store_id"]) for s in rows[0]["stores"]},
                         {STORE_A, STORE_B})
        self.assertEqual({str(s["store_id"]) for s in rows[1]["stores"]}, {STORE_C})
        self.assertIn("2 com unidade mista", body["scope"]["label"])
        self.assertTrue(body["scope"]["mixed_units_label"])

    def test_an_empty_recut_says_so_and_keeps_the_anchor_null(self):
        recorder = Recorder(totals={
            "as_of": None, "store_ids": [], "total": 0,
            "stores_with_observation": 0, "products_with_observation": 0,
            "observations_in_window": 0,
            "earliest_observation_date": None, "latest_observation_date": None,
        })
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/market-summary", token=self._token(auth))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["prices"], [])
        self.assertEqual(body["scope"]["total"], 0)
        self.assertEqual(body["scope"]["returned"], 0)
        self.assertFalse(body["scope"]["has_more"])
        self.assertIsNone(body["scope"]["as_of"])
        self.assertIsNone(body["scope"]["window_start"])
        self.assertIsNone(body["scope"]["window_end"])
        self.assertEqual(body["scope"]["store_ids"], [])
        self.assertEqual(body["coverage"]["observations_in_window"], 0)
        self.assertIsNone(body["coverage"]["latest_observation_date"])
        self.assertIn("sem observação no recorte", body["scope"]["label"])

    def test_the_totals_describe_the_whole_recut_not_the_page(self):
        recorder = Recorder(
            prices=[price_row()], store_rows=[store_row()],
            totals={"as_of": ANCHOR, "store_ids": [STORE_A, STORE_B, STORE_C],
                    "total": 5, "stores_with_observation": 3,
                    "products_with_observation": 2, "observations_in_window": 9,
                    "earliest_observation_date": date(2026, 9, 10),
                    "latest_observation_date": ANCHOR},
        )
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/market-summary", token=self._token(auth),
                               query_string=b"limit=1")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"]["returned"], 1)
        self.assertEqual(body["scope"]["total"], 5)
        self.assertTrue(body["scope"]["has_more"])
        self.assertEqual(body["scope"]["limit"], 1)
        self.assertIn("1 de 5 linha(s) produto/unidade", body["scope"]["label"])
        self.assertIn("há mais", body["scope"]["label"])
        # A cobertura nao e cortada pelo limite: ela conta o recorte.
        self.assertEqual(body["coverage"]["observations_in_window"], 9)

    def test_a_totals_result_without_a_row_is_a_503_not_an_empty_summary(self):
        recorder = Recorder(totals=None)
        app, auth = load_app(recorder)
        status, body = request(app, "GET", "/market-summary", token=self._token(auth))
        self.assertEqual(status, 503)
        self.assertEqual(body, {"detail": "Resumo de mercado indisponível"})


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
                VALUES (%s, 'Synthetic Market Summary')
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


class MarketFixture(unittest.TestCase):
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
        _name, default_unit, default_price = PRODUCT[product]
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

    def _summary(self, **kwargs):
        kwargs.setdefault("user_id", self.user)
        kwargs.setdefault("window_days", 30)
        kwargs.setdefault("as_of", None)
        kwargs.setdefault("store_ids", None)
        kwargs.setdefault("limit", 50)
        return self.app.get_market_summary(**kwargs)

    def _by_unit(self, body):
        """{(produto, unidade): linha} -- a chave da resposta."""
        return {(str(item["product_id"]), item["base_unit"]): item
                for item in body["prices"]}

    def _assert_status(self, expected, call):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            call()
        self.assertEqual(ctx.exception.status_code, expected, ctx.exception.detail)
        return ctx.exception


class MarketReadTests(MarketFixture):
    """Camada 2: mediana, minimo, janela, unidades e cobertura."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_mkt_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_mkt_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_median_is_exact_odd_and_even_and_min_is_the_lowest_store(self):
        # Impar: 3 lojas -> a do meio. Par: 2 lojas -> media exata dos centrais.
        self._observation(store=STORE_A, price="10.00000000")
        self._observation(store=STORE_B, price="12.00000000")
        self._observation(store=STORE_C, price="20.00000000")

        body = self._summary()
        rows = self._by_unit(body)
        self.assertEqual(len(rows), 1)
        item = rows[(PROD_RICE, "G")]
        self.assertEqual(item["state"], "COMPARABLE")
        self.assertEqual(item["store_count"], 3)
        self.assertEqual(item["median_price"], Decimal("12.00000000"))
        self.assertEqual(item["min_price"], Decimal("10.00000000"))
        # As tres lojas, do menor preco para o maior, com data e amostras.
        self.assertEqual([str(s["store_id"]) for s in item["stores"]],
                         [STORE_A, STORE_B, STORE_C])
        self.assertEqual([s["price"] for s in item["stores"]],
                         [Decimal("10.00000000"), Decimal("12.00000000"),
                          Decimal("20.00000000")])
        self.assertEqual({s["observed_at"] for s in item["stores"]}, {ANCHOR})
        self.assertEqual([s["samples"] for s in item["stores"]], [1, 1, 1])

        # Duas lojas: mediana = 11.00 exato, nao 11.00000001 por float.
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM price_refs WHERE user_id = %s", (self.user,))
        self._observation(store=STORE_A, price="10.00000000")
        self._observation(store=STORE_B, price="12.00000000")
        even = self._by_unit(self._summary())[(PROD_RICE, "G")]
        self.assertEqual(even["median_price"], Decimal("11.00000000"))
        self.assertEqual(even["min_price"], Decimal("10.00000000"))

    def test_each_store_contributes_its_latest_observation_inside_the_window(self):
        self._observation(store=STORE_A, ref_date=date(2026, 9, 20),
                          price="9.00000000")
        self._observation(store=STORE_A, ref_date=ANCHOR, price="10.00000000")
        self._observation(store=STORE_B, ref_date=date(2026, 10, 4),
                          price="12.00000000")

        item = self._by_unit(self._summary())[(PROD_RICE, "G")]
        stores = {str(s["store_id"]): s for s in item["stores"]}
        # A loja A aparece UMA vez, com o preco mais recente dela.
        self.assertEqual(len(stores), 2)
        self.assertEqual(stores[STORE_A]["price"], Decimal("10.00000000"))
        self.assertEqual(stores[STORE_A]["observed_at"], ANCHOR)
        self.assertEqual(stores[STORE_A]["samples"], 2)
        self.assertEqual(stores[STORE_B]["samples"], 1)
        self.assertEqual(item["median_price"], Decimal("11.00000000"))

    def test_the_window_is_inclusive_at_both_ends_and_anchored_on_the_data(self):
        # Loja B so tem uma observacao ANTES da borda da janela de 30 dias: com a
        # janela larga ela entra na comparacao, com a estreita nao.
        self._observation(store=STORE_A, ref_date=date(2026, 9, 5),
                          price="1.00000000")
        self._observation(store=STORE_A, ref_date=WINDOW_START_30,
                          price="10.00000000")
        self._observation(store=STORE_A, ref_date=ANCHOR, price="12.00000000")
        self._observation(store=STORE_B, ref_date=date(2026, 9, 5),
                          price="1.00000000")

        narrow = self._summary()
        self.assertEqual(narrow["scope"]["as_of"], ANCHOR,
                         "a ancora padrao nao e' a ultima observacao do titular")
        self.assertEqual(narrow["scope"]["window_start"], WINDOW_START_30)
        # A de 09-05 esta FORA: nao conta observacao nem loja.
        self.assertEqual(narrow["coverage"]["observations_in_window"], 2)
        self.assertEqual(narrow["coverage"]["stores_with_observation"], 1)
        self.assertEqual(narrow["coverage"]["earliest_observation_date"],
                         WINDOW_START_30)
        item = self._by_unit(narrow)[(PROD_RICE, "G")]
        self.assertEqual(item["store_count"], 1)
        self.assertEqual(item["state"], "SINGLE_STORE_OBSERVATION")
        self.assertIsNone(item["min_price"])
        self.assertEqual(item["stores"][0]["samples"], 2)
        self.assertEqual(item["stores"][0]["price"], Decimal("12.00000000"))

        # Janela de 31 dias alcanca a borda esquerda: a loja B entra e a base
        # passa a ser comparavel.
        wide = self._summary(window_days=31)
        self.assertEqual(wide["scope"]["window_start"], date(2026, 9, 5))
        self.assertEqual(wide["coverage"]["observations_in_window"], 4)
        self.assertEqual(wide["coverage"]["stores_with_observation"], 2)
        wide_item = self._by_unit(wide)[(PROD_RICE, "G")]
        self.assertEqual(wide_item["state"], "COMPARABLE")
        self.assertEqual(wide_item["min_price"], Decimal("1.00000000"))
        self.assertEqual(wide_item["median_price"], Decimal("6.50000000"))
        self.assertEqual({str(s["store_id"]) for s in wide_item["stores"]},
                         {STORE_A, STORE_B})
        samples = {str(s["store_id"]): s["samples"] for s in wide_item["stores"]}
        self.assertEqual(samples, {STORE_A: 3, STORE_B: 1})

    def test_as_of_moves_the_window_and_is_never_current_date(self):
        self._observation(ref_date=date(2026, 9, 20), price="10.00000000")
        self._observation(ref_date=ANCHOR, price="12.00000000")

        anchored = self._summary(as_of=date(2026, 9, 25))
        self.assertEqual(anchored["scope"]["as_of"], date(2026, 9, 25))
        self.assertEqual(anchored["scope"]["window_end"], date(2026, 9, 25))
        self.assertEqual(anchored["coverage"]["observations_in_window"], 1)
        item = self._by_unit(anchored)[(PROD_RICE, "G")]
        self.assertEqual(item["state"], "SINGLE_STORE_OBSERVATION")
        self.assertIsNone(item["median_price"])

        # Janela antes do primeiro preco: recorte vazio, nada inventado.
        before = self._summary(as_of=date(2026, 9, 1))
        self.assertEqual(before["prices"], [])
        self.assertEqual(before["scope"]["total"], 0)
        self.assertEqual(before["coverage"]["observations_in_window"], 0)

    def test_single_store_observation_publishes_no_aggregate(self):
        self._observation(product=PROD_MILK, store=STORE_B)

        item = self._by_unit(self._summary())[(PROD_MILK, "ML")]
        self.assertEqual(item["state"], "SINGLE_STORE_OBSERVATION")
        self.assertIsNone(item["median_price"])
        self.assertIsNone(item["min_price"])
        self.assertEqual(item["store_count"], 1)
        self.assertEqual(len(item["stores"]), 1)
        self.assertEqual(item["stores"][0]["price"], Decimal("0.00400000"))

    def test_mixed_units_are_two_rows_and_never_aggregated(self):
        # O MESMO produto com G em A e B e ML em C: a base deixa de ser uma so.
        self._observation(store=STORE_A, base_unit="G", price="0.01200000")
        self._observation(store=STORE_B, base_unit="G", price="0.01100000")
        self._observation(store=STORE_C, base_unit="ML", price="0.00400000")

        body = self._summary()
        rows = self._by_unit(body)
        self.assertEqual(set(rows), {(PROD_RICE, "G"), (PROD_RICE, "ML")},
                         "unidades diferentes foram agregadas no mesmo item")
        for item in rows.values():
            self.assertEqual(item["state"], "MIXED_UNITS")
            self.assertEqual(item["product_unit_count"], 2)
            # Ausencia, nao zero: nem mediana nem minimo publicados.
            self.assertIsNone(item["median_price"])
            self.assertIsNone(item["min_price"])
        # Cada linha traz as lojas e os precos da SUA unidade.
        self.assertEqual({str(s["store_id"]) for s in rows[(PROD_RICE, "G")]["stores"]},
                         {STORE_A, STORE_B})
        self.assertEqual({str(s["store_id"]) for s in rows[(PROD_RICE, "ML")]["stores"]},
                         {STORE_C})
        self.assertEqual(rows[(PROD_RICE, "G")]["store_count"], 2)
        self.assertEqual(rows[(PROD_RICE, "ML")]["store_count"], 1)
        self.assertIn("unidade mista", body["scope"]["label"])

    def test_coverage_is_a_separate_counter_block_not_the_price_aggregate(self):
        self._observation(product=PROD_RICE, store=STORE_A, price="10.00000000")
        self._observation(product=PROD_RICE, store=STORE_B, price="12.00000000")
        self._observation(product=PROD_MILK, store=STORE_B)
        # Observacao FORA da janela: conta na loja/produto do acervo, nao na
        # cobertura do recorte (que e a janela).
        self._observation(product=PROD_OIL, store=STORE_C,
                          ref_date=date(2026, 9, 1))

        body = self._summary()
        coverage = body["coverage"]
        self.assertEqual(coverage["stores_with_observation"], 2)
        self.assertEqual(coverage["products_with_observation"], 2)
        self.assertEqual(coverage["observations_in_window"], 3)
        self.assertEqual(coverage["earliest_observation_date"], date(2026, 10, 5))
        self.assertEqual(coverage["latest_observation_date"], ANCHOR)
        # Cobertura e preco vivem em blocos diferentes: o bloco de preco nao
        # publica contador de cobertura nem percentual (P02/G11).
        self.assertNotIn("coverage", body["prices"][0])
        self.assertNotIn("in_scope", coverage)
        self.assertNotIn("covered", coverage)
        # A loja C tem preco no acervo, mas nao na janela: ela continua no
        # recorte ecoado e nao aparece em nenhuma linha de preco.
        self.assertIn(STORE_C, [str(s) for s in body["scope"]["store_ids"]])
        self.assertNotIn(STORE_C, {str(s["store_id"])
                                   for item in body["prices"]
                                   for s in item["stores"]})

    def test_an_explicit_store_recut_limits_the_summary_and_is_echoed(self):
        self._observation(product=PROD_RICE, store=STORE_A, price="10.00000000")
        self._observation(product=PROD_RICE, store=STORE_B, price="12.00000000")

        body = self._summary(store_ids=[STORE_A])
        self.assertEqual(body["scope"]["store_mode"], "EXPLICIT")
        self.assertEqual([str(s) for s in body["scope"]["store_ids"]], [STORE_A])
        self.assertEqual(body["scope"]["stores_rule"].split(":")[0],
                         "lojas do recorte")
        item = self._by_unit(body)[(PROD_RICE, "G")]
        self.assertEqual(item["store_count"], 1)
        self.assertEqual(item["state"], "SINGLE_STORE_OBSERVATION")
        self.assertIsNone(item["median_price"])
        self.assertEqual(body["coverage"]["stores_with_observation"], 1)
        self.assertEqual(body["coverage"]["observations_in_window"], 1)

        # Loja do recorte sem observacao nenhuma: entra no recorte, nao no preco.
        empty = self._summary(store_ids=[STORE_A, STORE_EMPTY])
        self.assertEqual([str(s) for s in empty["scope"]["store_ids"]],
                         [STORE_A, STORE_EMPTY])
        self.assertEqual(empty["coverage"]["stores_with_observation"], 1)
        self.assertNotIn(STORE_EMPTY, {str(s["store_id"])
                                       for item in empty["prices"]
                                       for s in item["stores"]})

    def test_the_recut_is_echoed_once_even_if_repeated(self):
        self._observation(product=PROD_RICE, store=STORE_A, price="10.00000000")
        body = self._summary(store_ids=[STORE_A, STORE_A])
        self.assertEqual([str(s) for s in body["scope"]["store_ids"]], [STORE_A])

    def test_the_order_is_comparable_first_deterministic_and_limited(self):
        # COMPARABLE (RICE em A e B), SINGLE (MILK em C), MIXED (OIL em A e C).
        self._observation(product=PROD_RICE, store=STORE_A, price="10.00000000")
        self._observation(product=PROD_RICE, store=STORE_B, price="12.00000000")
        self._observation(product=PROD_MILK, store=STORE_C, price="0.00400000")
        self._observation(product=PROD_OIL, store=STORE_A, base_unit="UN",
                          price="7.99000000")
        self._observation(product=PROD_OIL, store=STORE_C, base_unit="ML",
                          price="0.00900000")

        body = self._summary()
        states = [item["state"] for item in body["prices"]]
        self.assertEqual(states, ["COMPARABLE", "SINGLE_STORE_OBSERVATION",
                                  "MIXED_UNITS", "MIXED_UNITS"])
        order = [(str(item["product_id"]), item["base_unit"]) for item in body["prices"]]
        self.assertEqual(order, [(PROD_RICE, "G"), (PROD_MILK, "ML"),
                                 (PROD_OIL, "ML"), (PROD_OIL, "UN")])
        # Duas chamadas devolvem a mesma ordem.
        self.assertEqual([(str(item["product_id"]), item["base_unit"])
                          for item in self._summary()["prices"]], order)

        page = self._summary(limit=2)
        self.assertEqual(page["scope"]["returned"], 2)
        self.assertEqual(page["scope"]["total"], 4)
        self.assertTrue(page["scope"]["has_more"])
        self.assertEqual(page["scope"]["limit"], 2)
        self.assertIn("há mais", page["scope"]["label"])
        self.assertEqual([(str(item["product_id"]), item["base_unit"])
                          for item in page["prices"]], order[:2])

    def test_a_holder_without_observations_gets_an_empty_recut(self):
        body = self._summary()
        self.assertEqual(body["prices"], [])
        self.assertEqual(body["scope"]["total"], 0)
        self.assertIsNone(body["scope"]["as_of"])
        self.assertEqual(body["scope"]["store_ids"], [])
        self.assertEqual(body["coverage"]["stores_with_observation"], 0)
        self.assertEqual(body["coverage"]["products_with_observation"], 0)
        self.assertIn("sem observação no recorte", body["scope"]["label"])

    def test_unknown_and_malformed_store_ids_raise_404_and_422(self):
        self._assert_status(404, lambda: self._summary(store_ids=[str(uuid.uuid4())]))
        self._assert_status(422, lambda: self._summary(store_ids=["nao-e-uuid"]))


class MarketRlsTests(MarketFixture):
    """Camada 3: `hs_app` + RLS -- o preco do outro titular nao entra em nada."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other = str(uuid.uuid4())
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute("INSERT INTO users(id, name, email) VALUES(%s, 'Outro', %s)",
                            (cls.other, cls.other + "@example.invalid"))
                # Mesmo produto/loja do titular, preco bem diferente e mais
                # recente -- e um produto que so o outro titular observou.
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-12-01', 0.00100000, 'G')
                    """,
                    (cls.other, PROD_RICE, STORE_A),
                )
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-12-01', 5.00000000, 'UN')
                    """,
                    (cls.other, PROD_OIL, STORE_EMPTY),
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
        spec = importlib.util.spec_from_file_location("hs_mkt_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_mkt_main_rls": module}):
            spec.loader.exec_module(module)
        self.app = module

    def test_the_other_holders_price_never_enters_the_aggregate_or_the_coverage(self):
        self._observation(store=STORE_A, price="10.00000000")
        self._observation(store=STORE_B, price="12.00000000")

        body = self._summary()
        item = self._by_unit(body)[(PROD_RICE, "G")]
        self.assertEqual(item["store_count"], 2)
        self.assertEqual(item["median_price"], Decimal("11.00000000"))
        self.assertEqual(item["min_price"], Decimal("10.00000000"))
        self.assertNotIn(Decimal("0.00100000"),
                         {s["price"] for s in item["stores"]})
        self.assertEqual(body["coverage"]["stores_with_observation"], 2)
        self.assertEqual(body["coverage"]["observations_in_window"], 2)
        # A ancora padrao e' a MINHA ultima observacao, nao a do outro titular.
        self.assertEqual(body["scope"]["as_of"], ANCHOR)
        # O produto que SO o outro titular observou nao aparece.
        self.assertNotIn(PROD_OIL, {str(item["product_id"]) for item in body["prices"]})

    def test_the_recut_of_a_store_only_the_other_holder_bought_in_is_empty(self):
        body = self._summary(store_ids=[STORE_EMPTY])
        self.assertEqual(body["prices"], [])
        self.assertEqual(body["scope"]["total"], 0)
        self.assertEqual(body["coverage"]["observations_in_window"], 0)
        self.assertIsNone(body["scope"]["as_of"])


if __name__ == "__main__":
    unittest.main()

"""Contrato de leitura da cobertura de preco por recorte (G11, P02 e P08 = A).

Tres camadas, como no resto da suite de rotas:

Camada 1 (ASGI, banco stubado): autenticacao, 422 de janela/recorte invalido,
404 de loja que nao existe no cadastro (antes de qualquer contagem) e o formato
no fio -- inteiros como inteiros, datas ISO, ids como string, e NENHUM
percentual/razao no corpo (P02).

Camada 2 (integracao, banco descartavel, papel dono): os contadores -- produtos
cobertos / produtos do recorte, lojas cobertas / lojas do recorte, observacoes
dentro da janela e as datas -- com janela inclusiva nas duas pontas ancorada no
dado, recorte explicito, janela estreita, as_of explicito e recorte sem base.

Camada 3 (integracao, `hs_app` + RLS): o preco do outro titular nao entra em
nenhum contador.

Dados sinteticos apenas. As datas do fixture sao fixas e a ancora e a ultima
observacao do recorte (nunca current_date), entao o resultado nao depende do dia
em que a suite roda.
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
# Mesma senha de tests/test_api_store_detail.py: as classes rodam no MESMO banco
# descartavel.
APP_ROLE_PASSWORD = "ci_login_test"

STORE_A = "aaaaaaaa-0000-4000-8000-00000000000a"
STORE_B = "bbbbbbbb-0000-4000-8000-00000000000b"
STORE_C = "cccccccc-0000-4000-8000-00000000000c"
# Existe no cadastro, o titular nunca comprou nela. Id/CNPJ proprios desta
# suite: as classes de test_api_store_detail.py rodam no MESMO banco e semeiam
# as lojas delas uma vez por classe -- reaproveitar id (ou cnpj, que e UNIQUE)
# faria o primeiro seed vencer e mudaria o fixture da outra suite.
STORE_EMPTY = "33333333-0000-4000-8000-0000000000ee"
CAT_FOOD = "eeeeeeee-0000-4000-8000-00000000000e"
# Ids e nomes proprios pelo mesmo motivo: products tem uk_products_name_brand.
PROD_RICE = "33333333-0000-4000-8000-000000000001"
PROD_MILK = "33333333-0000-4000-8000-000000000002"
PROD_SOAP = "33333333-0000-4000-8000-000000000003"

# Ancora = ultima observacao do recorte: 2026-10-05. Janela de 30 dias,
# inclusiva nas duas pontas: [2026-09-06, 2026-10-05].
ANCHOR = date(2026, 10, 5)
WINDOW_START = date(2026, 9, 6)

STORE_NAME = {
    STORE_A: "Synthetic Market A",
    STORE_B: "Synthetic Market B",
    STORE_C: "Synthetic Market C",
    STORE_EMPTY: "Synthetic Coverage Empty",
}
STORE_CNPJ = {
    STORE_A: "90000000000101",
    STORE_B: "90000000000102",
    STORE_C: "90000000000103",
    STORE_EMPTY: "90000000000199",
}
PRODUCT_NAME = {
    PROD_RICE: "ARROZ COBERTURA 5KG",
    PROD_MILK: "LEITE COBERTURA 1L",
    PROD_SOAP: "SABAO COBERTURA 1KG",
}


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_cov_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """O que o stub devolve por consulta, e o registro do que foi pedido."""

    def __init__(self, store_rows=(), coverage_row=None):
        self.store_rows = list(store_rows)
        self.coverage_row = coverage_row
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "FROM stores WHERE id = ANY" in sql:
            self._rows = self.recorder.store_rows
        elif sql.strip().startswith("WITH scope_stores"):
            self._rows = [self.recorder.coverage_row] if self.recorder.coverage_row else []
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

    def close(self):
        pass


def load_app(recorder):
    auth = load_auth()
    database = types.ModuleType("database")
    database.get_connection = lambda user_id=None: FakeConnection(recorder)  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("hs_cov_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_cov_main": module}):
        spec.loader.exec_module(module)
    return module, auth


def request(module, path, token=None, query_string=b""):
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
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


def _keys(obj):
    """Todas as chaves de um JSON, em qualquer profundidade."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from _keys(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from _keys(item)


class CoverageAsgiTests(unittest.TestCase):
    """Camada ASGI: quem le, com que erro, e o que sai no fio."""

    def test_coverage_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "/coverage")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_window_out_of_range_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        token = auth.create_access_token(str(uuid.uuid4()))
        for query in (b"window_days=0", b"window_days=366"):
            status, _ = request(app, "/coverage", token=token, query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [])

    def test_store_ids_that_are_not_uuids_are_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        status, body = request(app, "/coverage",
                               token=auth.create_access_token(str(uuid.uuid4())),
                               query_string=b"store_ids=nao-e-uuid")
        self.assertEqual(status, 422)
        self.assertEqual(body, {"detail": "store_ids deve conter UUIDs válidos"})
        self.assertEqual(recorder.calls, [])

    def test_unknown_store_in_the_recut_is_not_found_before_any_count(self):
        recorder = Recorder(store_rows=[])
        app, auth = load_app(recorder)
        status, body = request(
            app, "/coverage", token=auth.create_access_token(str(uuid.uuid4())),
            query_string=f"store_ids={uuid.uuid4()}".encode(),
        )
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Loja não encontrada"})
        self.assertFalse(
            any(sql.strip().startswith("WITH scope_stores") for sql, _ in recorder.calls),
            "contou cobertura de um recorte com loja que não existe",
        )

    def test_the_wire_format_is_the_declared_one(self):
        coverage = {
            "store_ids": [STORE_A, STORE_B],
            "stores_in_scope": 2, "products_in_scope": 3,
            "observations_in_window": 4,
            "stores_covered": 1, "products_covered": 2,
            "earliest_observation_date": date(2026, 9, 20),
            "latest_observation_date": date(2026, 10, 5),
            "as_of": date(2026, 10, 5),
        }
        app, auth = load_app(Recorder(store_rows=[{"id": uuid.UUID(STORE_A)},
                                                  {"id": uuid.UUID(STORE_B)}],
                                     coverage_row=coverage))
        status, body = request(
            app, "/coverage", token=auth.create_access_token(str(uuid.uuid4())),
            query_string=f"store_ids={STORE_A}&store_ids={STORE_B}".encode(),
        )
        self.assertEqual(status, 200, body)

        self.assertEqual(body["scope"]["store_mode"], "EXPLICIT")
        self.assertEqual(body["scope"]["store_ids"], [STORE_A, STORE_B])
        self.assertEqual(body["scope"]["window_days"], 30)
        self.assertEqual(body["scope"]["as_of"], "2026-10-05")
        self.assertEqual(body["scope"]["window_start"], "2026-09-06")
        self.assertEqual(body["scope"]["window_end"], "2026-10-05")
        for field in ("label", "window_rule", "stores_rule", "products_rule"):
            self.assertTrue(body["scope"][field], field)
        self.assertIn("2 loja(s)", body["scope"]["label"])

        self.assertEqual(body["products"], {"covered": 2, "in_scope": 3})
        self.assertEqual(body["stores"], {"covered": 1, "in_scope": 2})
        self.assertEqual(body["observations_in_window"], 4)
        self.assertEqual(body["earliest_observation_date"], "2026-09-20")
        self.assertEqual(body["latest_observation_date"], "2026-10-05")
        self.assertEqual(body["no_base_label"], "sem base de preço no recorte")
        self.assertIn("texto de limite", body["limit_rule"])

        # P02: cobertura e texto de limite -- nenhum percentual/razao no corpo.
        forbidden = ("pct", "percent", "ratio", "economia", "savings")
        for key in _keys(body):
            for word in forbidden:
                self.assertNotIn(word, key.lower(), f"campo derivado no payload: {key}")

    def test_the_recut_without_data_is_an_explicit_zero_not_an_invented_ratio(self):
        coverage = {
            "store_ids": None, "stores_in_scope": 0, "products_in_scope": 0,
            "observations_in_window": 0, "stores_covered": 0, "products_covered": 0,
            "earliest_observation_date": None, "latest_observation_date": None,
            "as_of": None,
        }
        app, auth = load_app(Recorder(coverage_row=coverage))
        status, body = request(app, "/coverage",
                               token=auth.create_access_token(str(uuid.uuid4())))
        self.assertEqual(status, 200, body)

        self.assertEqual(body["scope"]["store_mode"], "ALL_WITH_OBSERVATIONS")
        self.assertEqual(body["scope"]["store_ids"], [])
        self.assertIsNone(body["scope"]["as_of"])
        self.assertIsNone(body["scope"]["window_start"])
        self.assertIn("sem observação no recorte", body["scope"]["label"])
        # Zero e um valor legitimo aqui: os contadores existem e valem zero.
        self.assertEqual(body["products"], {"covered": 0, "in_scope": 0})
        self.assertEqual(body["stores"], {"covered": 0, "in_scope": 0})
        self.assertIsNone(body["latest_observation_date"])
        self.assertIsNone(body["earliest_observation_date"])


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
                VALUES (%s, 'Synthetic Food')
                ON CONFLICT DO NOTHING
                """,
                (CAT_FOOD,),
            )
            for product_id, (name, base_unit) in {
                PROD_RICE: (PRODUCT_NAME[PROD_RICE], "G"),
                PROD_MILK: (PRODUCT_NAME[PROD_MILK], "ML"),
                PROD_SOAP: (PRODUCT_NAME[PROD_SOAP], "UN"),
            }.items():
                cur.execute(
                    """
                    INSERT INTO products (id, name, category_id, base_unit)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (product_id, name, CAT_FOOD, base_unit),
                )


class CoverageFixture(unittest.TestCase):
    """Base comum: usuario novo por teste, catalogo semeado uma vez por classe."""

    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            conn.close()
            raise RuntimeError(f"Refusing writes outside {DB_PREFIX}*")
        cls.db_name = db
        seed_catalogue(conn)
        cls.conn = conn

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
        self._seed_prices()

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))

    # -- fixtures ------------------------------------------------------------

    def _ref(self, product, store, ref_date, price):
        """Uma observacao de preco do titular (unidade = a do produto)."""
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    SELECT %s, %s, %s, %s, %s, p.base_unit
                      FROM products p WHERE p.id = %s
                    """,
                    (self.user, product, store, ref_date, Decimal(price), product),
                )

    def _seed_prices(self):
        # Ancora do recorte: 2026-10-05. Janela de 30 dias: [2026-09-06, 2026-10-05].
        #   A: ARROZ duas vezes (10-05 e 09-20) -- as duas DENTRO da janela.
        #   B: ARROZ em 10-04 e LEITE em 10-02 -- as duas dentro.
        #   C: SABAO em 09-01 -- ANTES da janela: a loja e o produto estao no
        #      recorte (observacao em qualquer data) e nao estao cobertos.
        self._ref(PROD_RICE, STORE_A, "2026-10-05", "0.02500000")
        self._ref(PROD_RICE, STORE_A, "2026-09-20", "0.02000000")
        self._ref(PROD_RICE, STORE_B, "2026-10-04", "0.03000000")
        self._ref(PROD_MILK, STORE_B, "2026-10-02", "0.00400000")
        self._ref(PROD_SOAP, STORE_C, "2026-09-01", "1.50000000")

    # -- helpers -------------------------------------------------------------

    def _coverage(self, **kwargs):
        kwargs.setdefault("user_id", self.user)
        kwargs.setdefault("window_days", 30)
        kwargs.setdefault("as_of", None)
        kwargs.setdefault("store_ids", None)
        return self.app.get_price_coverage(**kwargs)

    def _assert_status(self, expected, call):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            call()
        self.assertEqual(ctx.exception.status_code, expected, ctx.exception.detail)
        return ctx.exception

    def _price_window_pairs(self, window_days, as_of):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT w.store_id, w.product_id, w.samples
                  FROM price_window(%s, %s, %s) w
                 WHERE w.samples > 0
                """,
                (self.user, window_days, as_of),
            )
            return cur.fetchall()


class CoverageCountersTests(CoverageFixture):
    """Camada 2: os contadores e a janela, sem RLS."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_cov_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_cov_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_the_default_recut_is_the_holders_own_price_base(self):
        body = self._coverage()

        self.assertEqual(body["scope"]["store_mode"], "ALL_WITH_OBSERVATIONS")
        self.assertEqual(sorted(str(s) for s in body["scope"]["store_ids"]),
                         sorted([STORE_A, STORE_B, STORE_C]))
        self.assertEqual(body["scope"]["as_of"], ANCHOR)
        self.assertEqual(body["scope"]["window_start"], WINDOW_START)
        self.assertEqual(body["scope"]["window_end"], ANCHOR)
        self.assertIn("3 loja(s)", body["scope"]["label"])
        self.assertIn("janela de 30 dias encerrada em 2026-10-05", body["scope"]["label"])

    def test_counters_split_products_and_stores_between_covered_and_in_scope(self):
        body = self._coverage()

        # Recorte: 3 lojas (A, B, C) e 3 produtos (ARROZ, LEITE, SABAO).
        self.assertEqual(body["stores"]["in_scope"], 3)
        self.assertEqual(body["products"]["in_scope"], 3)
        # Cobertos: A e B tem observacao na janela; C so tem a de 09-01.
        self.assertEqual(body["stores"]["covered"], 2)
        self.assertEqual(body["products"]["covered"], 2)
        # Observacoes dentro da janela: ARROZ@A (10-05, 09-20), ARROZ@B (10-04),
        # LEITE@B (10-02). A de SABAO@C (09-01) fica fora.
        self.assertEqual(body["observations_in_window"], 4)
        self.assertEqual(body["earliest_observation_date"], date(2026, 9, 20))
        self.assertEqual(body["latest_observation_date"], ANCHOR)

    def test_the_window_is_inclusive_at_both_ends_and_anchored_on_the_data(self):
        # 7 dias: [2026-09-29, 2026-10-05]. A de 09-20 sai; a ancora NAO muda de
        # lugar (nao e current_date, entao um fixture de 2026 continua medindo).
        body = self._coverage(window_days=7)

        self.assertEqual(body["scope"]["window_days"], 7)
        self.assertEqual(body["scope"]["window_start"], date(2026, 9, 29))
        self.assertEqual(body["scope"]["as_of"], ANCHOR)
        # ARROZ@A 10-05, ARROZ@B 10-04 e LEITE@B 10-02.
        self.assertEqual(body["observations_in_window"], 3)
        self.assertEqual(body["products"]["covered"], 2)      # ARROZ e LEITE
        self.assertEqual(body["stores"]["covered"], 2)        # A e B
        # O denominador do recorte nao depende da janela.
        self.assertEqual(body["products"]["in_scope"], 3)
        self.assertEqual(body["stores"]["in_scope"], 3)

    def test_the_lower_bound_of_the_window_is_inclusive_and_the_day_before_is_not(self):
        # Janela de 30 dias ancorada em 2026-10-05: [2026-09-06, 2026-10-05].
        # Uma observacao EXATAMENTE em 09-06 conta; a de 09-05 nao. `BETWEEN` e
        # `price_window` (`ref_date > as_of - window_days`) tem de concordar na
        # borda -- e uma borda errada aqui esvaziaria o painel sem erro nenhum.
        self._ref(PROD_SOAP, STORE_C, "2026-09-05", "1.40000000")
        self._ref(PROD_SOAP, STORE_C, "2026-09-06", "1.45000000")

        body = self._coverage()
        self.assertEqual(body["scope"]["window_start"], WINDOW_START)
        self.assertEqual(body["observations_in_window"], 5)
        self.assertEqual(body["earliest_observation_date"], WINDOW_START)
        self.assertEqual(body["latest_observation_date"], ANCHOR)
        self.assertEqual(body["products"]["covered"], 3)      # SABAO entra pela borda
        self.assertEqual(body["stores"]["covered"], 3)

        pairs = self._price_window_pairs(30, ANCHOR)
        self.assertEqual(body["observations_in_window"], sum(row[2] for row in pairs))

    def test_an_explicit_as_of_moves_the_window_and_can_leave_products_out(self):
        # Janela de 30 dias ate 2026-09-25: [2026-08-27, 2026-09-25].
        # Entram ARROZ@A 09-20 e SABAO@C 09-01; LEITE@B (10-02) e ARROZ@B (10-04)
        # estao DEPOIS da ancora e nao contam.
        body = self._coverage(as_of=date(2026, 9, 25))

        self.assertEqual(body["scope"]["as_of"], date(2026, 9, 25))
        self.assertEqual(body["scope"]["window_start"], date(2026, 8, 27))
        self.assertEqual(body["observations_in_window"], 2)
        self.assertEqual(body["products"]["covered"], 2)      # ARROZ e SABAO
        self.assertEqual(body["stores"]["covered"], 2)        # A e C
        self.assertEqual(body["products"]["in_scope"], 3)
        self.assertEqual(body["latest_observation_date"], date(2026, 9, 20))
        self.assertEqual(body["earliest_observation_date"], date(2026, 9, 1))

    def test_an_explicit_store_recut_includes_stores_without_any_observation(self):
        # STORE_EMPTY nao tem nenhuma observacao do titular: ela esta no recorte
        # (foi pedida) e nao esta coberta -- e isso que a tela precisa poder
        # escrever, em vez de sumir com a loja.
        body = self._coverage(store_ids=[STORE_A, STORE_EMPTY])

        self.assertEqual(body["scope"]["store_mode"], "EXPLICIT")
        self.assertEqual([str(s) for s in body["scope"]["store_ids"]],
                         [STORE_A, STORE_EMPTY])
        self.assertIn("2 loja(s)", body["scope"]["label"])
        self.assertEqual(body["stores"], {"covered": 1, "in_scope": 2})
        # Produtos do recorte: so os observados nessas lojas (ARROZ em A).
        self.assertEqual(body["products"], {"covered": 1, "in_scope": 1})
        self.assertEqual(body["observations_in_window"], 2)
        self.assertEqual(body["latest_observation_date"], ANCHOR)

    def test_the_recut_is_echoed_once_even_if_repeated(self):
        body = self._coverage(store_ids=[STORE_A, STORE_A, STORE_B])

        self.assertEqual([str(s) for s in body["scope"]["store_ids"]], [STORE_A, STORE_B])
        self.assertEqual(body["stores"]["in_scope"], 2)

    def test_a_recut_without_observations_reports_explicit_zeros(self):
        # Recorte explicito numa loja que existe e nunca foi comprada: 200, com
        # zero em todo contador e data nula -- nunca 404 nem percentual.
        body = self._coverage(store_ids=[STORE_EMPTY])

        self.assertEqual(body["stores"], {"covered": 0, "in_scope": 1})
        self.assertEqual(body["products"], {"covered": 0, "in_scope": 0})
        self.assertEqual(body["observations_in_window"], 0)
        self.assertIsNone(body["scope"]["as_of"])
        self.assertIsNone(body["scope"]["window_start"])
        self.assertIsNone(body["earliest_observation_date"])
        self.assertIsNone(body["latest_observation_date"])
        self.assertIn("sem observação no recorte", body["scope"]["label"])
        self.assertEqual(body["no_base_label"], "sem base de preço no recorte")

    def test_a_holder_without_any_price_has_zero_counters_and_no_dates(self):
        other = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO users(id, name, email) VALUES(%s, 'Vazio', %s)",
                            (other, other + "@example.invalid"))
        try:
            body = self.app.get_price_coverage(user_id=other, window_days=30,
                                               as_of=None, store_ids=None)
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM users WHERE id = %s", (other,))

        self.assertEqual(body["scope"]["store_ids"], [])
        self.assertEqual(body["stores"], {"covered": 0, "in_scope": 0})
        self.assertEqual(body["products"], {"covered": 0, "in_scope": 0})
        self.assertEqual(body["observations_in_window"], 0)
        self.assertIsNone(body["scope"]["as_of"])

    def test_the_counters_agree_with_the_price_window_function(self):
        # Duas superficies, uma aritmetica: `price_window` (db/016) e a rota tem
        # de contar as MESMAS observacoes na janela.
        body = self._coverage()
        pairs = self._price_window_pairs(30, ANCHOR)

        self.assertEqual(body["observations_in_window"], sum(row[2] for row in pairs))
        self.assertEqual(body["stores"]["covered"], len({str(row[0]) for row in pairs}))
        self.assertEqual(body["products"]["covered"], len({str(row[1]) for row in pairs}))

    def test_a_store_with_only_older_observations_stays_in_the_recut_uncovered(self):
        # STORE_C tem SABAO em 2026-09-01, antes da janela de 30 dias ancorada em
        # 2026-10-05. Ela continua no recorte (a loja tem preco do titular) e sai
        # da cobertura -- e isso que o texto de limite precisa poder dizer, em vez
        # de a loja desaparecer da contagem.
        body = self._coverage()
        self.assertEqual(body["stores"]["in_scope"], 3)
        self.assertEqual(body["stores"]["covered"], 2)
        self.assertEqual(body["products"]["in_scope"], 3)
        self.assertEqual(body["products"]["covered"], 2)
        # A ancora vem do dado mais recente do recorte, nao da loja mais recente
        # de cada loja: o tempo e o mesmo para todas as lojas da resposta.
        self.assertEqual(body["scope"]["as_of"], ANCHOR)

    def test_unknown_and_malformed_store_ids_raise_404(self):
        self._assert_status(404, lambda: self._coverage(store_ids=[str(uuid.uuid4())]))
        # Id que nem UUID e: 422 na validacao, antes do banco.
        self._assert_status(422, lambda: self._coverage(store_ids=["nao-e-uuid"]))


class CoverageRlsTests(CoverageFixture):
    """Camada 3: `hs_app` + RLS -- o dado do outro titular nao entra em nada."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other = str(uuid.uuid4())
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute("INSERT INTO users(id, name, email) VALUES(%s, 'Outro', %s)",
                            (cls.other, cls.other + "@example.invalid"))
                # Mesmo produto/loja (ARROZ em A), preco bem diferente, e um
                # produto que so o outro titular observou.
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-10-05', 9.99000000, 'G')
                    """,
                    (cls.other, PROD_RICE, STORE_A),
                )
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-10-05', 5.00000000, 'UN')
                    """,
                    (cls.other, PROD_SOAP, STORE_EMPTY),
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
        spec = importlib.util.spec_from_file_location("hs_cov_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_cov_main_rls": module}):
            spec.loader.exec_module(module)
        self.app = module

    def test_the_other_holders_observations_do_not_change_any_counter(self):
        body = self._coverage()

        # O recorte e o acervo DESTE titular: STORE_EMPTY nao entra (o outro
        # titular comprou nela), e SABAO continua fora da janela.
        self.assertEqual(sorted(str(s) for s in body["scope"]["store_ids"]),
                         sorted([STORE_A, STORE_B, STORE_C]))
        self.assertEqual(body["stores"], {"covered": 2, "in_scope": 3})
        self.assertEqual(body["products"], {"covered": 2, "in_scope": 3})
        # O ARROZ do outro titular em A nao soma observacao nem produto.
        self.assertEqual(body["observations_in_window"], 4)
        self.assertEqual(body["latest_observation_date"], ANCHOR)

    def test_an_explicit_recut_of_a_store_only_the_other_holder_bought_in_is_empty(self):
        body = self._coverage(store_ids=[STORE_EMPTY])

        self.assertEqual(body["stores"], {"covered": 0, "in_scope": 1})
        self.assertEqual(body["products"], {"covered": 0, "in_scope": 0})
        self.assertEqual(body["observations_in_window"], 0)
        self.assertIsNone(body["scope"]["as_of"])


if __name__ == "__main__":
    unittest.main()

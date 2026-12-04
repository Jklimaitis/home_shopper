"""Contrato da rota de preços por produto (G07/G08).

Três camadas, como o resto da suíte:

1. **ASGI com banco stubado** -- autenticação, 404/422 e a prova de que o
   titular vai como PARÂMETRO no SQL (não concatenado) e que a recusa acontece
   antes de qualquer leitura de preço.
2. **Integração no banco descartável (dono)** -- as regras de janela: última
   referência por loja, nº de amostras dentro da janela, âncora `as_of`,
   recorte explícito de lojas (inclusive as sem observação), média SIMPLES dos
   comparadores (sem peso por recência, sem peso por nº de amostras), loja
   única = observação (P07) e unidades heterogêneas sem cálculo (ADR-0003 §1).
3. **Integração como `hs_app` com `app.user_id`** -- a RLS limita as observações
   ao titular: o preço de outro titular não aparece no recorte nem entra na
   média.

Dados sintéticos apenas. Nenhum `CURRENT_DATE`: as datas são de 2026-06 e a
única âncora é a última observação do produto (ou o `as_of` pedido).
"""
import asyncio
import importlib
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
from urllib.parse import urlencode

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
API_DIR = ROOT / "api"
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}
USER_ID = "00000000-0000-4000-8000-0000000000a1"

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
APP_ROLE_PASSWORD = "ci_login_test"

# Catálogo sintético (ids fixos: semeados com ON CONFLICT; nomes únicos).
STORE_IDS = [f"11111111-1111-4111-8111-1111111111{n:02d}" for n in range(1, 6)]
S1, S2, S3, S4, S5 = STORE_IDS
STORE_NAMES = [f"Precos Sintetico {letter}" for letter in "ABCDE"]

PROD_MAIN = "33333333-3333-4333-8333-3333333333a1"
PROD_MIXED = "33333333-3333-4333-8333-3333333333a2"
PROD_MIXED_SELF = "33333333-3333-4333-8333-3333333333a3"
PROD_TIE = "33333333-3333-4333-8333-3333333333a4"
PROD_EMPTY = "33333333-3333-4333-8333-3333333333a5"
PROD_ISO = "33333333-3333-4333-8333-3333333333a6"


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_prices_auth", API_DIR / "auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def window_row(store_id, *, base_unit="G", unit_count=1, ref_date=date(2026, 6, 20),
               base_price="12.00", samples=2, coverage="OK", price_change_pct="20.00"):
    return {
        "store_id": uuid.UUID(store_id), "base_unit": base_unit, "unit_count": unit_count,
        "ref_date": ref_date, "base_price": Decimal(base_price),
        "price_change_pct": None if price_change_pct is None else Decimal(price_change_pct),
        "samples": samples, "price_min": Decimal(base_price),
        "price_max": Decimal(base_price), "coverage": coverage,
    }


class LastPurchasePayloadTests(unittest.TestCase):
    """O valor pago vem da linha da nota, não da média ponderada da ref."""

    def test_payload_carries_quantity_and_amount_paid(self):
        app, _ = load_app(Recorder())
        payload = app._last_purchase_payload({
            "purchase_date": date(2026, 10, 23),
            "quantity": Decimal("0.380"), "unit_price": Decimal("17.9900"),
            "paid_total": Decimal("6.84"), "sale_unit": "KG",
            "content_kind": "VARIABLE", "content_quantity": None,
            "content_unit": None, "multipack_quantity": None,
        })
        self.assertEqual(payload["paid_total"], 6.84)
        self.assertEqual(payload["quantity"], 0.38)
        self.assertEqual(payload["date"], date(2026, 10, 23))
        self.assertIsNone(payload["content_quantity"])

    def test_absent_line_is_none_and_not_zero(self):
        app, _ = load_app(Recorder())
        self.assertIsNone(app._last_purchase_payload(None))


class Recorder:
    """Estado que o stub devolve por consulta e o registro do que foi pedido."""

    def __init__(self, product_rows=None, as_of_rows=None, store_rows=None, window_rows=None):
        self.product_rows = [{"id": uuid.UUID(PROD_MAIN), "name": "SINTETICO",
                              "brand": None, "base_unit": "G"}] if product_rows is None else product_rows
        self.as_of_rows = [{"as_of": date(2026, 6, 20)}] if as_of_rows is None else as_of_rows
        self.store_rows = list(store_rows or [])
        self.window_rows = list(window_rows or [])
        self.calls = []

    def writes(self):
        return [sql for sql, _ in self.calls
                if sql.lstrip().upper().startswith(("UPDATE", "INSERT", "DELETE"))]


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "FROM products" in sql:
            self._rows = self.recorder.product_rows
        elif "max(ref_date)" in sql:
            self._rows = self.recorder.as_of_rows
        elif "FROM stores" in sql:
            self._rows = self.recorder.store_rows
        elif "price_window(" in sql:
            self._rows = self.recorder.window_rows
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
    spec = importlib.util.spec_from_file_location("hs_prices_main", API_DIR / "main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_prices_main": module}):
        spec.loader.exec_module(module)
    return module, auth


def request(module, method, path, body=None, token=None, query=None):
    payload = b"" if body is None else json.dumps(body).encode()
    query_string = b"" if not query else urlencode(query, doseq=True).encode()
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": path.encode(),
             "query_string": query_string, "root_path": "", "headers": headers,
             "client": ("127.0.0.1", 12345), "server": ("testserver", 80)}
    messages = []

    async def invoke():
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": payload, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        await module.app(scope, receive, send)

    asyncio.run(invoke())
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, (json.loads(content) if content else None)


class ProductPricesContractTests(unittest.TestCase):
    """Camada ASGI: autorização, recusas antes da leitura e escopo do titular."""

    def test_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, "GET", f"/products/{PROD_MAIN}/prices")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_unknown_product_is_404(self):
        recorder = Recorder(product_rows=[])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", f"/products/{PROD_MAIN}/prices",
                               token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Produto não encontrado"})

    def test_window_outside_the_allowed_range_is_rejected_before_querying(self):
        for value in ("0", "366", "-1"):
            recorder = Recorder()
            app, auth = load_app(recorder)
            status, _ = request(app, "GET", f"/products/{PROD_MAIN}/prices",
                                token=auth.create_access_token(USER_ID),
                                query=[("window_days", value)])
            self.assertEqual(status, 422, value)
            self.assertEqual(recorder.calls, [], value)

    def test_store_id_must_be_a_uuid(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        status, _ = request(app, "GET", f"/products/{PROD_MAIN}/prices",
                            token=auth.create_access_token(USER_ID),
                            query=[("store_ids", "nao-e-uuid")])
        self.assertEqual(status, 422)
        self.assertEqual(recorder.calls, [], "validou o recorte depois de consultar o banco")

    def test_unknown_store_in_the_cut_is_404_and_prices_are_not_read(self):
        recorder = Recorder(store_rows=[{"id": uuid.UUID(S1), "name": "Sintetico A"}])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", f"/products/{PROD_MAIN}/prices",
                               token=auth.create_access_token(USER_ID),
                               query=[("store_ids", S1), ("store_ids", S2)])
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Loja não encontrada"})
        self.assertFalse(
            [sql for sql, _ in recorder.calls if "price_window(" in sql],
            "leu preços antes de validar o recorte de lojas",
        )

    def test_owner_scope_goes_into_the_sql_as_a_parameter(self):
        recorder = Recorder(store_rows=[{"id": uuid.UUID(S1), "name": "Sintetico A"}],
                            window_rows=[window_row(S1)])
        app, auth = load_app(recorder)
        request(app, "GET", f"/products/{PROD_MAIN}/prices",
                token=auth.create_access_token(USER_ID),
                query=[("store_ids", S1)])
        calls = [(sql, params) for sql, params in recorder.calls if "price_window(" in sql]
        self.assertEqual(len(calls), 1, "a rota não consultou price_window()")
        sql, params = calls[0]
        self.assertEqual(params[0], USER_ID, "o titular não foi passado como parâmetro")
        self.assertNotIn(USER_ID, sql, "o titular foi interpolado no SQL")
        self.assertEqual(recorder.writes(), [])

    def test_response_declares_the_cut_and_the_comparison_state(self):
        recorder = Recorder(store_rows=[{"id": uuid.UUID(S1), "name": "Sintetico A"}],
                            window_rows=[window_row(S1, samples=1, coverage="INSUFFICIENT",
                                                    price_change_pct=None)])
        app, auth = load_app(recorder)
        status, body = request(app, "GET", f"/products/{PROD_MAIN}/prices",
                               token=auth.create_access_token(USER_ID),
                               query=[("store_ids", S1)])
        self.assertEqual(status, 200)
        self.assertEqual(body["scope"]["store_mode"], "EXPLICIT")
        self.assertEqual(body["scope"]["store_ids"], [S1])
        self.assertEqual(body["scope"]["as_of"], "2026-06-20")
        self.assertEqual(body["scope"]["window_days"], 30)
        self.assertEqual(body["scope"]["freshness_days"], 30)
        self.assertEqual(body["comparison"]["status"], "SINGLE_STORE_OBSERVATION")
        self.assertIsNone(body["comparison"]["lowest_price"])
        self.assertEqual(body["comparison"]["best_store_ids"], [])
        row = body["stores"][0]
        self.assertTrue(row["fresh"])
        self.assertEqual(row["samples"], 1)
        self.assertEqual(row["coverage"], "INSUFFICIENT")
        self.assertIsNone(row["price_change_pct"])
        self.assertIsNone(row["comparator_mean_price"])
        self.assertEqual(row["comparator_store_count"], 0)


    def test_store_made_is_never_a_comparison(self):
        """Produção da loja: histórico aparece, "melhor preço" nunca.

        "Bandeja de sushi 190 g" de dois mercados não é o mesmo alimento; comparar
        preço diria "é mais barato" quando é outra comida.
        """
        recorder = Recorder(
            product_rows=[{"id": uuid.UUID(PROD_MAIN), "name": "SUSHI 190G",
                           "brand": None, "base_unit": "G", "store_made": True}],
            store_rows=[{"id": uuid.UUID(S1), "name": "Sintetico A"},
                        {"id": uuid.UUID(S2), "name": "Sintetico B"}],
            window_rows=[window_row(S1, base_unit="G"), window_row(S2, base_unit="G", base_price="2.00")],
        )
        app, auth = load_app(recorder)
        status, body = request(app, "GET", f"/products/{PROD_MAIN}/prices",
                               token=auth.create_access_token(USER_ID),
                               query=[("store_ids", S1), ("store_ids", S2)])
        self.assertEqual(status, 200)
        self.assertTrue(body["product"]["store_made"])
        self.assertEqual(body["comparison"]["status"], "STORE_MADE")
        self.assertIsNone(body["comparison"]["lowest_price"])
        self.assertEqual(body["comparison"]["best_store_ids"], [])
        # O preço de cada loja continua exposto: é histórico, não comparação.
        self.assertTrue(all(row["price"] is not None for row in body["stores"]))


# ─── Camadas 2 e 3: integração no banco descartável ─────────────────────────

STORE_CNPJS = [f"9900000000000{n}" for n in range(1, 6)]


def _connect_admin():
    dsn = os.environ.get(DSN_ENV)
    if not dsn:
        raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
    conn = psycopg2.connect(dsn)
    with conn.cursor() as cur:
        cur.execute("SELECT current_database()")
        name = cur.fetchone()[0]
    if not name.startswith(DB_PREFIX):
        conn.close()
        raise RuntimeError(f"Refusing writes outside {DB_PREFIX}*")
    return dsn, name, conn


def _seed_catalogue(conn):
    with conn:
        with conn.cursor() as cur:
            for store_id, name, cnpj in zip(STORE_IDS, STORE_NAMES, STORE_CNPJS):
                cur.execute(
                    "INSERT INTO stores (id, name, cnpj, ibge_code) VALUES (%s, %s, %s, '3550308')"
                    " ON CONFLICT (id) DO NOTHING",
                    (store_id, name, cnpj),
                )
            products = [
                (PROD_MAIN, "SINTETICO PRECOS MAIN", "G"),
                (PROD_MIXED, "SINTETICO PRECOS MISTO ENTRE LOJAS", "G"),
                (PROD_MIXED_SELF, "SINTETICO PRECOS MISTO NA LOJA", "G"),
                (PROD_TIE, "SINTETICO PRECOS EMPATE", "G"),
                (PROD_EMPTY, "SINTETICO PRECOS SEM OBSERVACAO", "G"),
                (PROD_ISO, "SINTETICO PRECOS ISOLAMENTO", "G"),
            ]
            for product_id, name, base_unit in products:
                cur.execute(
                    "INSERT INTO products (id, name, base_unit) VALUES (%s, %s, %s)"
                    " ON CONFLICT (id) DO NOTHING",
                    (product_id, name, base_unit),
                )


def _seed_user(conn, user_id):
    with conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (id, name, email) VALUES (%s, 'Titular', %s)"
                " ON CONFLICT (id) DO NOTHING",
                (user_id, f"prices-{user_id}@example.invalid"),
            )


def _seed_prices(conn, user_id, rows):
    """rows = [(produto, loja, 'YYYY-MM-DD', preço, unidade, variação%|None)]"""
    with conn:
        with conn.cursor() as cur:
            for product_id, store_id, ref_date, base_price, base_unit, change in rows:
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price,
                         base_unit, price_change_pct)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (user_id, product_id, store_id, ref_date, Decimal(base_price),
                     base_unit, None if change is None else Decimal(change)),
                )


MAIN_ROWS = [
    (PROD_MAIN, S1, "2026-06-01", "10.00", "G", None),
    (PROD_MAIN, S1, "2026-06-20", "12.00", "G", "20.00"),
    (PROD_MAIN, S2, "2026-06-18", "9.00", "G", None),
    (PROD_MAIN, S3, "2026-06-10", "15.00", "G", None),
    (PROD_MAIN, S4, "2026-05-01", "7.00", "G", None),   # fora da janela de 30 d
]


class ProductPricesIntegrationTests(unittest.TestCase):
    """Regras de janela, recorte, média e unidades -- como dono do banco."""

    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.db_name, admin = _connect_admin()
        _seed_catalogue(admin)
        admin.close()

        auth = load_auth()
        database = types.ModuleType("database")
        database.get_connection = lambda user_id=None: psycopg2.connect(  # type: ignore[attr-defined]
            cls.dsn, cursor_factory=RealDictCursor
        )
        spec = importlib.util.spec_from_file_location("hs_prices_main_db", API_DIR / "main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_prices_main_db": module}):
            spec.loader.exec_module(module)
        cls.main = module
        cls.conn = psycopg2.connect(cls.dsn)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.user = str(uuid.uuid4())
        _seed_user(self.conn, self.user)

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))

    # -- helpers -------------------------------------------------------------

    def _prices(self, product_id=PROD_MAIN, rows=None,
                window_days=30, as_of=None, store_ids=None):
        if rows is not None:
            _seed_prices(self.conn, self.user, rows)
        # Chamada direta: os defaults de `Query(...)` só são resolvidos pelo
        # FastAPI, então todo parâmetro vai explícito.
        result = self.main.get_product_prices(
            product_id=product_id, user_id=self.user, window_days=window_days,
            as_of=as_of, store_ids=store_ids,
        )
        # O corpo é validado contra o response_model antes de qualquer asserção:
        # é o contrato que a tela recebe, não um dicionário livre.
        self.main.ProductPrices.model_validate(result)
        return result

    @staticmethod
    def _row(result, store_id):
        return next(row for row in result["stores"] if row["store_id"] == store_id)

    # -- janela --------------------------------------------------------------

    def test_returns_the_last_reference_per_store_with_samples_inside_the_window(self):
        result = self._prices(rows=MAIN_ROWS)

        self.assertEqual(result["scope"]["as_of"], date(2026, 6, 20))
        self.assertEqual(result["scope"]["window_days"], 30)
        self.assertEqual(result["scope"]["store_mode"], "ALL_WITH_OBSERVATIONS")
        # Recorte declarado: as quatro lojas com observação do produto, por nome.
        self.assertEqual(result["scope"]["store_ids"], [S1, S2, S3, S4])

        s1 = self._row(result, S1)
        self.assertEqual(s1["price"], Decimal("12.00"))     # a de 06-20, não a de 06-01
        self.assertEqual(s1["observed_at"], date(2026, 6, 20))
        self.assertEqual(s1["samples"], 2)                  # as duas dentro da janela
        self.assertEqual(s1["coverage"], "OK")
        self.assertEqual(s1["base_unit"], "G")
        self.assertEqual(s1["price_change_pct"], Decimal("20.00"))

        s2 = self._row(result, S2)
        self.assertEqual(s2["samples"], 1)
        self.assertEqual(s2["coverage"], "INSUFFICIENT")
        self.assertIsNone(s2["price_change_pct"], "variação com uma amostra é ficção")

        s4 = self._row(result, S4)
        self.assertFalse(s4["fresh"], "loja fora da janela não é fresca")
        self.assertEqual(s4["samples"], 0)
        self.assertEqual(s4["coverage"], "NO_OBSERVATIONS")
        self.assertIsNone(s4["price"], "loja sem observação na janela não tem preço")
        self.assertIsNone(s4["observed_at"])

    def test_window_parameter_changes_freshness_and_sample_count(self):
        result = self._prices(rows=MAIN_ROWS, window_days=7)

        self.assertEqual(result["scope"]["as_of"], date(2026, 6, 20), "a âncora acompanha o dado")
        self.assertEqual(result["scope"]["freshness_days"], 7)
        s1 = self._row(result, S1)
        self.assertEqual(s1["samples"], 1, "janela de 7 dias só contém 06-20")
        self.assertEqual(s1["coverage"], "INSUFFICIENT")
        s3 = self._row(result, S3)
        self.assertFalse(s3["fresh"])
        self.assertEqual(s3["coverage"], "NO_OBSERVATIONS")
        self.assertEqual(result["comparison"]["fresh_store_count"], 2)
        self.assertEqual(result["comparison"]["status"], "COMPARISON")

    def test_as_of_is_taken_from_the_parameter_and_never_from_today(self):
        result = self._prices(rows=MAIN_ROWS, as_of=date(2026, 6, 10))

        self.assertEqual(result["scope"]["as_of"], date(2026, 6, 10))
        s1 = self._row(result, S1)
        self.assertEqual(s1["observed_at"], date(2026, 6, 1), "06-20 é futuro em relação ao as_of")
        self.assertEqual(s1["price"], Decimal("10.00"))
        self.assertEqual(s1["samples"], 1)
        s2 = self._row(result, S2)
        self.assertFalse(s2["fresh"], "a observação de 06-18 está depois da âncora")
        s3 = self._row(result, S3)
        self.assertEqual(s3["price"], Decimal("15.00"))
        self.assertEqual(result["comparison"]["lowest_price"], Decimal("10.00"))
        self.assertEqual(result["comparison"]["best_store_ids"], [S1])

    def test_product_without_any_observation_declares_no_cut(self):
        result = self._prices(product_id=PROD_EMPTY)

        self.assertIsNone(result["scope"]["as_of"])
        self.assertEqual(result["scope"]["store_ids"], [])
        self.assertEqual(result["stores"], [])
        self.assertEqual(result["comparison"]["status"], "NO_FRESH_STORE")
        self.assertEqual(result["comparison"]["fresh_store_count"], 0)

    # -- recorte de lojas ----------------------------------------------------

    def test_explicit_cut_limits_and_echoes_the_stores_including_empty_ones(self):
        result = self._prices(rows=MAIN_ROWS, store_ids=[S2, S4, S5])

        self.assertEqual(result["scope"]["store_mode"], "EXPLICIT")
        self.assertEqual(result["scope"]["store_ids"], [S2, S4, S5], "ecoou na ordem pedida")
        self.assertEqual([row["store_id"] for row in result["stores"]], [S2, S4, S5])
        s5 = self._row(result, S5)
        self.assertFalse(s5["fresh"])
        self.assertEqual(s5["coverage"], "NO_OBSERVATIONS")
        self.assertEqual(s5["samples"], 0)
        self.assertIsNone(s5["price"])
        # Loja que tem observação mas ficou fora do recorte não aparece.
        self.assertNotIn(S1, [row["store_id"] for row in result["stores"]])

    def test_single_fresh_store_is_an_observation_not_a_best_price(self):
        result = self._prices(rows=MAIN_ROWS, store_ids=[S2, S4])

        self.assertEqual(result["comparison"]["status"], "SINGLE_STORE_OBSERVATION")
        self.assertEqual(result["comparison"]["fresh_store_count"], 1)
        self.assertIsNone(result["comparison"]["lowest_price"])
        self.assertEqual(result["comparison"]["best_store_ids"], [])
        self.assertEqual(result["comparison"]["base_unit"], "G")
        s2 = self._row(result, S2)
        self.assertIsNone(s2["comparator_mean_price"])
        self.assertEqual(s2["comparator_store_count"], 0)
        self.assertIsNone(s2["vs_comparator_mean_pct"])

    def test_duplicate_store_ids_are_not_duplicated_in_the_response(self):
        result = self._prices(rows=MAIN_ROWS, store_ids=[S2, S2])

        self.assertEqual(result["scope"]["store_ids"], [S2])
        self.assertEqual(len(result["stores"]), 1)

    # -- média dos comparadores (P04) ---------------------------------------

    def test_comparator_mean_is_the_simple_mean_of_the_other_fresh_stores(self):
        result = self._prices(rows=MAIN_ROWS)

        self.assertEqual(result["comparison"]["status"], "COMPARISON")
        self.assertEqual(result["comparison"]["base_unit"], "G")
        self.assertEqual(result["comparison"]["fresh_store_count"], 3)
        self.assertEqual(result["comparison"]["lowest_price"], Decimal("9.00"))
        self.assertEqual(result["comparison"]["best_store_ids"], [S2])

        s1, s2, s3 = (self._row(result, store) for store in (S1, S2, S3))
        # S1 tem DUAS amostras; se houvesse peso por nº de amostras a média que
        # S2 compara seria (12*2 + 15)/3 = 13,0. É 13,5: média simples.
        self.assertEqual(s2["comparator_mean_price"], Decimal("13.5"))
        self.assertEqual(s2["comparator_store_count"], 2)
        self.assertAlmostEqual(float(s2["vs_comparator_mean_pct"]), -33.333333, places=6)

        self.assertEqual(s1["comparator_mean_price"], Decimal("12"))
        self.assertEqual(float(s1["vs_comparator_mean_pct"]), 0.0)
        self.assertEqual(s3["comparator_mean_price"], Decimal("10.5"))
        self.assertAlmostEqual(float(s3["vs_comparator_mean_pct"]), 42.857143, places=6)
        # Nenhuma classe de movimento: o limiar de ±10% é apresentação (P06).
        self.assertNotIn("movement", json.dumps(result, default=str))

    def test_tied_lowest_price_returns_every_store_at_that_price(self):
        result = self._prices(rows=[
            (PROD_TIE, S1, "2026-06-20", "5.00", "G", None),
            (PROD_TIE, S2, "2026-06-19", "5.00", "G", None),
            (PROD_TIE, S3, "2026-06-18", "6.00", "G", None),
        ], product_id=PROD_TIE)

        self.assertEqual(result["comparison"]["lowest_price"], Decimal("5.00"))
        self.assertEqual(result["comparison"]["best_store_ids"], [S1, S2])
        self.assertEqual(result["comparison"]["fresh_store_count"], 3)

    # -- unidades (ADR-0003 §1) ---------------------------------------------

    def test_heterogeneous_units_between_stores_are_not_compared(self):
        result = self._prices(rows=[
            (PROD_MIXED, S1, "2026-06-20", "5.00", "G", None),
            (PROD_MIXED, S2, "2026-06-20", "5.00", "UN", None),
        ], product_id=PROD_MIXED)

        self.assertEqual(result["comparison"]["status"], "MIXED_UNITS")
        self.assertIsNone(result["comparison"]["lowest_price"])
        self.assertEqual(result["comparison"]["best_store_ids"], [])
        self.assertIsNone(result["comparison"]["base_unit"])
        for row in result["stores"]:
            self.assertIsNone(row["comparator_mean_price"])
            self.assertIsNone(row["vs_comparator_mean_pct"])
            self.assertEqual(row["comparator_store_count"], 0)
            # Cada loja mantém o próprio preço/unidade: o que não existe é a
            # comparação entre eles.
            self.assertIsNotNone(row["price"])
            self.assertIsNotNone(row["base_unit"])

    def test_a_store_window_with_more_than_one_unit_exposes_no_price(self):
        result = self._prices(rows=[
            (PROD_MIXED_SELF, S1, "2026-06-01", "10.00", "G", None),
            (PROD_MIXED_SELF, S1, "2026-06-19", "0.20", "UN", None),
            (PROD_MIXED_SELF, S2, "2026-06-19", "3.00", "G", None),
        ], product_id=PROD_MIXED_SELF)

        self.assertEqual(result["comparison"]["status"], "MIXED_UNITS")
        self.assertIsNone(result["comparison"]["lowest_price"])
        s1 = self._row(result, S1)
        self.assertEqual(s1["unit_count"], 2)
        self.assertIsNone(s1["price"], "preço sem unidade atribuível não é preço")
        self.assertIsNone(s1["base_unit"])
        self.assertEqual(s1["samples"], 2)
        self.assertEqual(self._row(result, S2)["price"], Decimal("3.00"))

    # -- recusas contra o banco de verdade ----------------------------------

    def test_malformed_product_id_is_404(self):
        with self.assertRaises(Exception) as caught:
            self.main.get_product_prices(product_id="nao-e-uuid", user_id=self.user,
                                         window_days=30, as_of=None, store_ids=None)
        self.assertEqual(getattr(caught.exception, "status_code", None), 404,
                         f"{type(caught.exception).__name__}: {caught.exception}")

    def test_unknown_store_in_the_cut_is_404(self):
        with self.assertRaises(Exception) as caught:
            self.main.get_product_prices(product_id=PROD_MAIN, user_id=self.user,
                                         window_days=30, as_of=None,
                                         store_ids=[str(uuid.uuid4())])
        self.assertEqual(getattr(caught.exception, "status_code", None), 404,
                         f"{type(caught.exception).__name__}: {caught.exception}")


# ─── Camada 3: papel da aplicação + RLS ─────────────────────────────────────

USER_A = "00000000-0000-4000-8000-0000000000b1"
USER_B = "00000000-0000-4000-8000-0000000000b2"


class ProductPricesRlsTests(unittest.TestCase):
    """A RLS limita as observações ao titular -- inclusive dentro da média."""

    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.db_name, admin = _connect_admin()
        _seed_catalogue(admin)
        with admin:
            with admin.cursor() as cur:
                cur.execute(f"ALTER ROLE hs_app PASSWORD '{APP_ROLE_PASSWORD}'")
        _seed_user(admin, USER_A)
        _seed_user(admin, USER_B)
        with admin:
            with admin.cursor() as cur:
                cur.execute("DELETE FROM price_refs WHERE user_id IN (%s, %s)", (USER_A, USER_B))
        _seed_prices(admin, USER_A, [
            (PROD_ISO, S1, "2026-06-20", "12.00", "G", None),
            (PROD_ISO, S2, "2026-06-18", "9.00", "G", None),
        ])
        # O outro titular tem preço MENOR na mesma loja e numa loja que A nunca
        # visitou: nenhum dos dois pode aparecer na resposta de A.
        _seed_prices(admin, USER_B, [
            (PROD_ISO, S1, "2026-06-19", "1.00", "G", None),
            (PROD_ISO, S3, "2026-06-19", "2.00", "G", None),
        ])

        parsed = psycopg2.extensions.parse_dsn(cls.dsn)
        cls.settings = {
            "JWT_SECRET_KEY": os.urandom(32).hex(),
            "AUTH_PEPPER": os.urandom(12).hex(),
            "DB_APP_USER": "hs_app",
            "DB_APP_PASSWORD": APP_ROLE_PASSWORD,
            "DB_USER": "hs_app",
            "DB_PASSWORD": APP_ROLE_PASSWORD,
            "DB_NAME": cls.db_name,
            "DB_HOST": parsed.get("host", "127.0.0.1"),
            "DB_PORT": str(parsed.get("port", 5432)),
        }
        # Caminho de produção: `import main` com `api/` no sys.path, para que
        # `database` e `auth` sejam os módulos reais.
        if str(API_DIR) not in sys.path:
            sys.path.insert(0, str(API_DIR))
        with patch.dict(os.environ, cls.settings, clear=False):
            cls.auth = importlib.import_module("auth")
            cls.main = importlib.import_module("main")
        admin.close()

    def _get(self, user_id, query=None, path=None):
        token = self.auth.create_access_token(user_id)
        with patch.dict(os.environ, self.settings, clear=False):
            status, body = request(self.main, "GET", path or f"/products/{PROD_ISO}/prices",
                                   token=token, query=query)
        return status, body

    def test_the_cut_only_names_the_stores_of_the_owner(self):
        status, body = self._get(USER_A)
        self.assertEqual(status, 200)
        self.assertEqual(body["scope"]["store_ids"], [S1, S2])
        self.assertNotIn(S3, body["scope"]["store_ids"])

    def test_another_owner_price_neither_appears_nor_enters_the_mean(self):
        status, body = self._get(USER_A)
        self.assertEqual(status, 200)
        rows = {row["store_id"]: row for row in body["stores"]}
        # A comprou S1 a 12,00 em 06-20; B comprou a mesma loja a 1,00 em 06-19.
        self.assertEqual(rows[S1]["price"], 12.0)
        self.assertEqual(rows[S1]["observed_at"], "2026-06-20")
        self.assertEqual(body["comparison"]["lowest_price"], Decimal("9.00"))
        self.assertEqual(body["comparison"]["best_store_ids"], [S2])
        # O comparador de S1 é só a loja de A (9,00): o 1,00 de B não entra.
        self.assertEqual(rows[S1]["comparator_mean_price"], 9.0)
        self.assertEqual(rows[S1]["comparator_store_count"], 1)
        self.assertAlmostEqual(float(rows[S1]["vs_comparator_mean_pct"]), 33.333333, places=6)

    def test_the_other_owner_sees_only_their_own_rows(self):
        status, body = self._get(USER_B)
        self.assertEqual(status, 200)
        self.assertEqual(body["scope"]["store_ids"], [S1, S3])
        rows = {row["store_id"]: row for row in body["stores"]}
        self.assertEqual(rows[S1]["price"], 1.0)
        self.assertEqual(body["comparison"]["lowest_price"], 1.0)
        self.assertEqual(body["comparison"]["best_store_ids"], [S1])

    def test_explicit_cut_still_cannot_reveal_another_owner_store(self):
        status, body = self._get(USER_A, query=[("store_ids", S3)])
        self.assertEqual(status, 200)
        row = body["stores"][0]
        self.assertEqual(row["store_id"], S3)
        # A loja existe no catálogo, mas para A ela não tem observação.
        self.assertEqual(row["coverage"], "NO_OBSERVATIONS")
        self.assertFalse(row["fresh"])
        self.assertIsNone(row["price"])


if __name__ == "__main__":
    unittest.main()

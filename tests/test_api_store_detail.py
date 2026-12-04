"""Contrato de leitura do detalhe da loja (G10, decisões P04 = A e P08 = A).

Três camadas, como no resto da suíte de rotas:

Camada 1 (ASGI, banco stubado): autenticação, 404 de loja inexistente/id que não
é UUID (antes de qualquer leitura de preço) e 422 de paginação inválida.

Camada 2 (integração, banco descartável, papel dono): a aritmética de P04 -- a
média é das ÚLTIMAS referências das OUTRAS lojas, dentro da janela de 30 dias,
na MESMA unidade, com contador e data; sem base os campos ficam nulos (nunca
zero). E o bloco de cobertura (P08), que não herda os filtros da lista.

Camada 3 (integração, `hs_app` + RLS): o mesmo dado de outro titular não entra
nem como preço da loja nem como comparador.

Dados sintéticos apenas. A janela é ancorada na última referência da própria
loja (não em current_date), então as datas do fixture são fixas e o resultado
não depende do dia em que a suíte roda.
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
# Mesma senha usada por tests/test_api_review_write.py e test_api_login_rls.py:
# as três classes rodam no MESMO banco descartável.
APP_ROLE_PASSWORD = "ci_login_test"

STORE_A = "aaaaaaaa-0000-4000-8000-00000000000a"
STORE_B = "bbbbbbbb-0000-4000-8000-00000000000b"
STORE_C = "cccccccc-0000-4000-8000-00000000000c"
STORE_D = "dddddddd-0000-4000-8000-00000000000d"
# Existe no catálogo, mas o titular nunca comprou nela.
STORE_EMPTY = "dddddddd-0000-4000-8000-0000000000ee"
CAT_FOOD = "eeeeeeee-0000-4000-8000-00000000000e"
CAT_CLEAN = "ffffffff-0000-4000-8000-00000000000f"
PROD_RICE = "11111111-0000-4000-8000-000000000011"
PROD_MILK = "11111111-0000-4000-8000-000000000012"
PROD_SOAP = "11111111-0000-4000-8000-000000000013"
PROD_RLS = "11111111-0000-4000-8000-000000000014"
PRES_RICE = "22222222-0000-4000-8000-000000000021"
PRES_MILK = "22222222-0000-4000-8000-000000000022"

# A âncora do fixture é a última referência de STORE_A: 2026-10-05.
# Janela de 30 dias inclusive nas duas pontas: [2026-09-06, 2026-10-05].
ANCHOR = date(2026, 10, 5)
WINDOW_FIRST_DAY = date(2026, 9, 6)

STORE_CNPJ = {
    STORE_A: "90000000000101",
    STORE_B: "90000000000102",
    STORE_C: "90000000000103",
    STORE_D: "90000000000104",
    STORE_EMPTY: "90000000000105",
}


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_store_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """O que o stub devolve por consulta, e o registro do que foi pedido."""

    def __init__(self, store_rows=(), detail_rows=(), coverage_row=None,
                 invalid_uuid=False, matched=0):
        self.store_rows = list(store_rows)
        self.matched = matched
        self.detail_rows = list(detail_rows)
        self.coverage_row = coverage_row
        self.invalid_uuid = invalid_uuid
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if self.recorder.invalid_uuid and "::uuid" in sql:
            from psycopg2.errors import InvalidTextRepresentation
            raise InvalidTextRepresentation("invalid input syntax for type uuid")
        if "FROM stores" in sql:
            self._rows = self.recorder.store_rows
        elif "count(*)::int AS matched" in sql:
            # Contagem do fallback, com os mesmos filtros da lista.
            self._rows = [{"matched": self.recorder.matched}]
        elif sql.strip().startswith("WITH latest"):
            self._rows = self.recorder.detail_rows
        elif sql.strip().startswith("WITH obs"):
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
    spec = importlib.util.spec_from_file_location("hs_store_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_store_main": module}):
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


class StoreDetailAsgiTests(unittest.TestCase):
    """Camada ASGI: quem lê, com que erro, e sem tocar no banco antes disso."""

    def test_detail_requires_authentication(self):
        recorder = Recorder()
        app, _ = load_app(recorder)
        status, _ = request(app, f"/stores/{STORE_A}/products")
        self.assertEqual(status, 401)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco sem autenticar")

    def test_unknown_store_is_not_found(self):
        recorder = Recorder(store_rows=[])
        app, auth = load_app(recorder)
        status, body = request(app, f"/stores/{uuid.uuid4()}/products",
                               token=auth.create_access_token(str(uuid.uuid4())))
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Loja não encontrada"})
        # Não basta não achar a loja: nenhuma consulta de preço pode ter rodado.
        self.assertFalse(
            any(sql.strip().startswith("WITH latest") for sql, _ in recorder.calls),
            "leu preços de uma loja que não existe",
        )

    def test_malformed_store_id_is_not_found(self):
        recorder = Recorder(invalid_uuid=True)
        app, auth = load_app(recorder)
        status, body = request(app, "/stores/nao-e-uuid/products",
                               token=auth.create_access_token(str(uuid.uuid4())))
        self.assertEqual(status, 404)
        self.assertEqual(body, {"detail": "Loja não encontrada"})

    def test_pagination_out_of_range_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app, auth = load_app(recorder)
        token = auth.create_access_token(str(uuid.uuid4()))
        for query in (b"limit=0", b"limit=201", b"offset=-1"):
            status, _ = request(app, f"/stores/{STORE_A}/products", token=token,
                                query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [])

    def test_catalogue_models_accept_the_uuid_columns_the_database_returns(self):
        """Regressão do defeito encontrado nesta entrega.

        `Store`, `Product`, `Category`, `User` e `PriceRef` anotavam ids de
        coluna UUID como `str`. O pydantic v2 recusa UUID em `str` (não há
        coerção), então `GET /stores`, `GET /products` etc. respondiam 500 assim
        que o banco devolvia uma linha. O tipo do modelo passa a ser o da coluna
        e o fio continua string.
        """
        app, _ = load_app(Recorder())
        ids = {name: uuid.uuid4() for name in ("store", "product", "category", "user", "ref")}

        store = app.Store.model_validate({"id": ids["store"], "name": "S", "cnpj": None,
                                          "ibge_code": None, "trade_name": None})
        product = app.Product.model_validate({"id": ids["product"], "name": "P",
                                              "brand": None, "base_unit": "G"})
        category = app.Category.model_validate({"id": ids["category"], "name": "C",
                                                "parent_id": None})
        user = app.User.model_validate({"id": ids["user"]})
        price_ref = app.PriceRef.model_validate({
            "id": ids["ref"], "user_id": ids["user"], "product_id": ids["product"],
            "store_id": ids["store"], "ref_date": date(2026, 10, 5),
            "base_price": 0.025, "base_unit": "G",
        })

        for model, key in ((store, "store"), (product, "product"),
                           (category, "category"), (user, "user")):
            self.assertEqual(json.loads(model.model_dump_json())["id"], str(ids[key]))
        wire = json.loads(price_ref.model_dump_json())
        self.assertEqual(wire["id"], str(ids["ref"]))
        self.assertEqual(wire["store_id"], str(ids["store"]))

    def test_the_wire_format_is_the_declared_one(self):
        """Tipos no fio: id/UUID como string, dinheiro como string decimal, nulo nulo.
        (UUID, Decimal, date) -- é o que prova que o `response_model` aceita o
        que o banco entrega.
        """
        store = {"id": uuid.UUID(STORE_A), "name": "Synthetic Market A",
                 "cnpj": STORE_CNPJ[STORE_A], "ibge_code": "3550308",
                 "trade_name": None}
        common = {"base_unit": "G", "total_matched": 2}
        detail_rows = [
            {**common, "product_id": uuid.UUID(PROD_RICE), "product_name": "ARROZ BRANCO 5KG",
             "brand": None, "category_name": "Synthetic Food",
             "base_price": Decimal("0.02500000"), "ref_date": date(2026, 10, 5),
             "samples": 2, "comparators_count": 2,
             "comparators_mean": Decimal("0.03250000"),
             "latest_comparator_date": date(2026, 10, 4),
             "comparator_store_ids": [STORE_B, STORE_C]},
            {**common, "product_id": uuid.UUID(PROD_MILK), "product_name": "LEITE UHT 1L",
             "brand": "Synthetic", "category_name": None,
             "base_price": Decimal("0.00400000"), "ref_date": date(2026, 10, 2),
             "samples": 1, "comparators_count": None, "comparators_mean": None,
             "latest_comparator_date": None, "comparator_store_ids": None},
        ]
        coverage = {"products": 3, "observations": 4,
                    "first_ref_date": date(2026, 9, 20), "last_ref_date": date(2026, 10, 5),
                    "notes": 2, "first_purchase_date": date(2026, 9, 10),
                    "last_purchase_date": date(2026, 10, 2),
                    "amount_paid_total": Decimal("150.50"),
                    "notes_with_access_key": 1, "notes_without_access_key": 1, "lines": 1}

        recorder = Recorder(store_rows=[store], detail_rows=detail_rows,
                            coverage_row=coverage)
        app, auth = load_app(recorder)
        status, body = request(app, f"/stores/{STORE_A}/products",
                               token=auth.create_access_token(str(uuid.uuid4())))
        self.assertEqual(status, 200, body)

        self.assertEqual(body["store"]["id"], STORE_A)
        with_base = body["products"][0]
        self.assertEqual(with_base["product_id"], PROD_RICE)
        self.assertEqual(with_base["price"], "0.02500000")
        self.assertEqual(with_base["ref_date"], "2026-10-05")
        self.assertEqual(with_base["comparators_mean"], "0.03250000")
        self.assertEqual(with_base["comparator_store_ids"], [STORE_B, STORE_C])
        # Sem base: nulo no JSON, nunca 0 nem lista vazia.
        without_base = body["products"][1]
        self.assertIsNone(without_base["comparators_count"])
        self.assertIsNone(without_base["comparators_mean"])
        self.assertIsNone(without_base["latest_comparator_date"])
        self.assertIsNone(without_base["comparator_store_ids"])
        self.assertIsNone(without_base["category"])
        self.assertEqual(body["coverage"]["fiscal"]["amount_paid_total"], "150.50")


# ─── Camadas 2 e 3: integração contra banco descartável ──────────────────────


def seed_catalogue(conn):
    """Catálogo sintético + lojas: ids fixos, semeados uma vez por classe."""
    with conn:
        with conn.cursor() as cur:
            for store_id, (name, cnpj) in {
                STORE_A: ("Synthetic Market A", STORE_CNPJ[STORE_A]),
                STORE_B: ("Synthetic Market B", STORE_CNPJ[STORE_B]),
                STORE_C: ("Synthetic Market C", STORE_CNPJ[STORE_C]),
                STORE_D: ("Synthetic Market D", STORE_CNPJ[STORE_D]),
                STORE_EMPTY: ("Synthetic Market Empty", STORE_CNPJ[STORE_EMPTY]),
            }.items():
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES (%s, %s, %s, '3550308')
                    ON CONFLICT DO NOTHING
                    """,
                    (store_id, name, cnpj),
                )
            cur.execute(
                """
                INSERT INTO categories (id, name)
                VALUES (%s, 'Synthetic Food'), (%s, 'Synthetic Cleaning')
                ON CONFLICT DO NOTHING
                """,
                (CAT_FOOD, CAT_CLEAN),
            )
            cur.execute(
                """
                INSERT INTO products (id, name, category_id, base_unit)
                VALUES (%s, 'ARROZ BRANCO 5KG', %s, 'G'),
                       (%s, 'LEITE UHT 1L', %s, 'ML'),
                       (%s, 'SABAO EM PO 1KG', %s, 'UN'),
                       (%s, 'PRODUTO SO DO TITULAR B', %s, 'G')
                ON CONFLICT DO NOTHING
                """,
                (PROD_RICE, CAT_FOOD, PROD_MILK, CAT_FOOD,
                 PROD_SOAP, CAT_CLEAN, PROD_RLS, CAT_FOOD),
            )
            cur.execute(
                """
                INSERT INTO presentations
                    (id, product_id, factor_base, sale_unit_recognized,
                     content_kind, content_quantity, content_unit,
                     container_type, multipack_quantity)
                VALUES (%s, %s, 5000, 'PC', 'FIXED', 5000, 'G', 'pc', NULL),
                       (%s, %s, 1000, 'UN', 'FIXED', 1000, 'ML', 'un', NULL)
                ON CONFLICT DO NOTHING
                """,
                (PRES_RICE, PROD_RICE, PRES_MILK, PROD_MILK),
            )


class StoreDetailFixture(unittest.TestCase):
    """Base comum: usuário novo por teste, catálogo semeado uma vez por classe."""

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
        self._seed_fiscal()

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))

    # -- fixtures ------------------------------------------------------------

    def _ref(self, product, store, ref_date, price, unit=None):
        """Uma observação de preço do titular (unidade = a do produto por padrão)."""
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    SELECT %s, %s, %s, %s, %s, coalesce(%s::base_unit, p.base_unit)
                      FROM products p WHERE p.id = %s
                    """,
                    (self.user, product, store, ref_date, Decimal(price), unit, product),
                )

    def _seed_prices(self):
        # ARROZ: a loja da rota tem DUAS observações (amostras = 2);
        # B tem três (uma antes e uma DEPOIS da janela: só a de 2026-10-04 conta);
        # C está na borda inferior da janela (inclusive); D está fora da janela.
        self._ref(PROD_RICE, STORE_A, "2026-09-20", "0.02000000")
        self._ref(PROD_RICE, STORE_A, "2026-10-05", "0.02500000")
        self._ref(PROD_RICE, STORE_B, "2026-09-20", "0.04000000")
        self._ref(PROD_RICE, STORE_B, "2026-10-04", "0.03000000")
        self._ref(PROD_RICE, STORE_B, "2026-10-06", "0.09000000")
        self._ref(PROD_RICE, STORE_C, "2026-09-15", "0.03500000")
        self._ref(PROD_RICE, STORE_D, "2026-09-01", "0.05000000")
        # LEITE: B tem o MESMO produto em OUTRA unidade -- nunca é comparador.
        self._ref(PROD_MILK, STORE_A, "2026-10-02", "0.00400000")
        self._ref(PROD_MILK, STORE_B, "2026-10-02", "0.05000000", unit="G")
        # SABAO: um único comparador (a média passa a ser o preço daquela loja).
        self._ref(PROD_SOAP, STORE_A, "2026-10-03", "1.50000000")
        self._ref(PROD_SOAP, STORE_B, "2026-10-03", "1.70000000")

    def _seed_fiscal(self):
        """Duas notas em STORE_A: uma com chave de acesso, outra sem; uma linha."""
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO purchase_notes
                        (user_id, store_id, access_key, purchase_date, amount_paid)
                    VALUES (%s, %s, %s, '2026-09-10', 100.00),
                           (%s, %s, NULL, '2026-10-02', 50.50)
                    RETURNING id, access_key
                    """,
                    (self.user, STORE_A, "9" * 44, self.user, STORE_A),
                )
                notes = cur.fetchall()
        keyed = next(note for note in notes if note[1] is not None)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO line_items
                        (note_id, product_id, presentation_id, line_no,
                         unit_price, quantity, discount_line, line_total)
                    VALUES (%s, %s, %s, 1, 20.00, 2, 0, 40.00)
                    """,
                    (keyed[0], PROD_RICE, PRES_RICE),
                )

    # -- helpers -------------------------------------------------------------

    def _row(self, body, product_id):
        for row in body["products"]:
            if str(row["product_id"]) == product_id:
                return row
        self.fail(f"{product_id} não está na resposta: {[str(r['product_id']) for r in body['products']]}")

    def _detail(self, **kwargs):
        kwargs.setdefault("store_id", STORE_A)
        kwargs.setdefault("user_id", self.user)
        kwargs.setdefault("limit", 50)
        kwargs.setdefault("offset", 0)
        return self.app.get_store_detail(**kwargs)

    def _assert_status(self, expected, call):
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            call()
        self.assertEqual(ctx.exception.status_code, expected, ctx.exception.detail)
        return ctx.exception


class StoreDetailArithmeticTests(StoreDetailFixture):
    """Camada 2: a leitura e a aritmética de P04/P08, sem RLS."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_store_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_store_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_header_and_the_declared_comparison_recut_are_in_the_payload(self):
        body = self._detail()

        self.assertEqual(str(body["store"]["id"]), STORE_A)
        self.assertEqual(body["store"]["name"], "Synthetic Market A")
        self.assertEqual(body["store"]["cnpj"], STORE_CNPJ[STORE_A])

        # O recorte de P04 vai no corpo, não só na documentação.
        comparison = body["comparison"]
        self.assertEqual(comparison["window_days"], 30)
        self.assertEqual(comparison["no_base_label"], "sem base comparável")
        for field in ("window_rule", "comparators_scope", "mean_rule"):
            self.assertTrue(comparison[field], field)

    def test_price_ref_date_and_sample_count_come_from_the_latest_reference(self):
        row = self._row(self._detail(), PROD_RICE)

        self.assertEqual(row["name"], "ARROZ BRANCO 5KG")
        self.assertEqual(row["category"], "Synthetic Food")
        self.assertEqual(row["base_unit"], "G")
        self.assertEqual(row["price"], Decimal("0.02500000"))
        self.assertEqual(row["ref_date"], ANCHOR)
        # Duas observações do par dentro da janela [2026-09-06, 2026-10-05].
        self.assertEqual(row["samples"], 2)

    def test_mean_is_the_simple_average_of_the_other_stores_inside_the_window(self):
        row = self._row(self._detail(), PROD_RICE)

        # B entra com a sua ÚLTIMA referência na janela (2026-10-04, 0.03);
        # a de 2026-10-06 está DEPOIS da âncora e a de 09-20 é anterior à última.
        # C entra com a referência da borda inferior (2026-09-15, 0.035).
        # D (2026-09-01) está fora da janela: não é comparadora.
        self.assertEqual(row["comparators_count"], 2)
        self.assertEqual(row["comparators_mean"], Decimal("0.0325"))
        self.assertEqual(row["latest_comparator_date"], date(2026, 10, 4))
        self.assertEqual(sorted(str(s) for s in row["comparator_store_ids"]),
                         sorted([STORE_B, STORE_C]))
        self.assertNotIn(STORE_A, [str(s) for s in row["comparator_store_ids"]],
                         "a própria loja entrou como comparadora")
        self.assertNotIn(STORE_D, [str(s) for s in row["comparator_store_ids"]])

    def test_a_different_base_unit_is_never_a_comparator(self):
        row = self._row(self._detail(), PROD_MILK)

        self.assertEqual(row["base_unit"], "ML")
        self.assertEqual(row["price"], Decimal("0.00400000"))
        # B tem o mesmo produto em G (0.05): comparar seria erro de milhar.
        self.assertIsNone(row["comparators_count"])
        self.assertIsNone(row["comparators_mean"])
        self.assertIsNone(row["latest_comparator_date"])
        self.assertIsNone(row["comparator_store_ids"])

    def test_without_a_comparable_base_every_field_is_null_never_zero(self):
        row = self._row(self._detail(), PROD_MILK)

        # `0` afirmaria "medi e deu zero"; o honesto é não haver base.
        for field in ("comparators_count", "comparators_mean",
                      "latest_comparator_date", "comparator_store_ids"):
            self.assertIsNone(row[field], field)
        self.assertNotEqual(row["comparators_count"], 0)

    def test_a_single_comparator_is_exposed_as_one_store(self):
        row = self._row(self._detail(), PROD_SOAP)

        self.assertEqual(row["comparators_count"], 1)
        self.assertEqual(row["comparators_mean"], Decimal("1.70000000"))
        self.assertEqual(row["comparator_store_ids"], [STORE_B])

    def test_samples_and_price_agree_with_the_price_window_function(self):
        # Duas superfícies, uma aritmética: a mesma janela de 30 dias de db/016,
        # ancorada na última referência do par.
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT samples, base_price, ref_date FROM price_window(%s, 30, %s) "
                "WHERE product_id = %s AND store_id = %s",
                (self.user, ANCHOR, PROD_RICE, STORE_A),
            )
            window = cur.fetchone()
        self.assertIsNotNone(window, "price_window não devolveu o par")

        row = self._row(self._detail(), PROD_RICE)
        self.assertEqual(row["samples"], window[0])
        self.assertEqual(row["price"], window[1])
        self.assertEqual(row["ref_date"], window[2])

    def test_list_filters_do_not_shrink_the_coverage_block(self):
        body = self._detail(q="ARROZ", limit=1)

        self.assertEqual(body["page"]["matched"], 1)
        self.assertEqual(body["page"]["returned"], 1)
        self.assertEqual(len(body["products"]), 1)
        # P08 = A: cobertura tem recorte próprio e não herda o filtro da lista.
        self.assertEqual(body["coverage"]["products"], 3)
        self.assertEqual(body["coverage"]["observations"], 4)
        self.assertEqual(body["coverage"]["first_ref_date"], date(2026, 9, 20))
        self.assertEqual(body["coverage"]["last_ref_date"], ANCHOR)
        self.assertIn("nao herda", body["coverage"]["scope"])

    def test_fiscal_block_has_its_own_scope_and_counts_the_store_notes(self):
        body = self._detail()
        fiscal = body["coverage"]["fiscal"]

        self.assertIn("independe dos filtros", fiscal["scope"])
        self.assertEqual(fiscal["notes"], 2)
        self.assertEqual(fiscal["notes_with_access_key"], 1)
        self.assertEqual(fiscal["notes_without_access_key"], 1)
        self.assertEqual(fiscal["lines"], 1)
        self.assertEqual(fiscal["amount_paid_total"], Decimal("150.50"))
        self.assertEqual(fiscal["first_purchase_date"], date(2026, 9, 10))
        self.assertEqual(fiscal["last_purchase_date"], date(2026, 10, 2))

    def test_category_filter_narrows_the_list_only(self):
        body = self._detail(category_id=uuid.UUID(CAT_CLEAN))

        self.assertEqual(body["page"]["matched"], 1)
        self.assertEqual([str(r["product_id"]) for r in body["products"]], [PROD_SOAP])
        self.assertEqual(body["coverage"]["products"], 3)
        self.assertEqual(body["coverage"]["fiscal"]["notes"], 2)

    def test_pagination_reports_the_filtered_total_not_the_page(self):
        first = self._detail(limit=1, offset=0)
        self.assertEqual((first["page"]["matched"], first["page"]["returned"],
                          first["page"]["has_more"]), (3, 1, True))

        last = self._detail(limit=1, offset=2)
        self.assertEqual((last["page"]["matched"], last["page"]["returned"],
                          last["page"]["has_more"]), (3, 1, False))

    def test_search_wildcards_are_matched_literally(self):
        # '%' não pode virar "todos os produtos": é texto digitado, não padrão.
        self.assertEqual(self._detail(q="%")["page"]["matched"], 0)

    def test_a_store_with_only_out_of_window_observations_has_no_base(self):
        # STORE_D tem preço do titular (0.05 em 2026-09-01), mas nenhuma outra
        # loja observou o produto na janela de 30 dias ancorada nessa data --
        # o caso em que a tela escreve "sem base comparável", não uma média.
        row = self._row(self._detail(store_id=STORE_D), PROD_RICE)
        self.assertEqual(row["price"], Decimal("0.05000000"))
        self.assertEqual(row["ref_date"], date(2026, 9, 1))
        self.assertEqual(row["samples"], 1)
        self.assertIsNone(row["comparators_count"])
        self.assertIsNone(row["comparators_mean"])

    def test_a_store_the_titular_never_bought_from_returns_an_empty_list(self):
        # A loja existe (200, não 404), mas "sem dado deste titular" não é
        # "loja inexistente": lista vazia, contadores de cobertura em zero e
        # data nula -- a tela escreve "nenhuma compra nesta loja".
        body = self._detail(store_id=STORE_EMPTY)
        self.assertEqual(body["store"]["name"], "Synthetic Market Empty")
        self.assertEqual(body["products"], [])
        self.assertEqual(body["page"]["matched"], 0)
        self.assertFalse(body["page"]["has_more"])
        self.assertEqual(body["coverage"]["products"], 0)
        self.assertEqual(body["coverage"]["observations"], 0)
        self.assertIsNone(body["coverage"]["first_ref_date"])
        self.assertEqual(body["coverage"]["fiscal"]["notes"], 0)
        self.assertIsNone(body["coverage"]["fiscal"]["amount_paid_total"])

    def test_unknown_store_raises_404(self):
        self._assert_status(404, lambda: self._detail(store_id=str(uuid.uuid4())))
        self._assert_status(404, lambda: self._detail(store_id="nao-e-uuid"))


class StoreDetailRlsTests(StoreDetailFixture):
    """Camada 3: `hs_app` + RLS -- o dado do outro titular não entra em nada."""

    OTHER = "99999999-0000-4000-8000-000000000099"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other = str(uuid.uuid4())
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(id, name, email) VALUES(%s, 'Outro', %s)",
                    (cls.other, cls.other + "@example.invalid"),
                )
                # Mesmo produto, mesma loja e mesma unidade -- preço bem diferente.
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-10-05', 9.99000000, 'G'),
                           (%s, %s, %s, '2026-10-05', 5.00000000, 'G')
                    """,
                    (cls.other, PROD_RICE, STORE_A, cls.other, PROD_RLS, STORE_A),
                )
                # E uma nota do outro titular na mesma loja.
                cur.execute(
                    """
                    INSERT INTO purchase_notes (user_id, store_id, purchase_date, amount_paid)
                    VALUES (%s, %s, '2026-10-04', 77.00)
                    """,
                    (cls.other, STORE_A),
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
        spec = importlib.util.spec_from_file_location("hs_store_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_store_main_rls": module}):
            spec.loader.exec_module(module)
        self.app = module

    def test_the_other_holders_price_never_appears_as_price_or_comparator(self):
        body = self._detail()

        # O produto que só o outro titular observou não existe para este titular.
        self.assertNotIn(PROD_RLS, [str(r["product_id"]) for r in body["products"]])

        row = self._row(body, PROD_RICE)
        # O preço é o DESTE titular (0.025), não o do outro (9.99).
        self.assertEqual(row["price"], Decimal("0.02500000"))
        # STORE_A é a própria loja: o preço do outro titular não pode voltar
        # como comparador nem empurrar a média.
        self.assertEqual(row["comparators_count"], 2)
        self.assertEqual(row["comparators_mean"], Decimal("0.0325"))

        # Idem no bloco de cobertura e no fiscal.
        self.assertEqual(body["coverage"]["products"], 3)
        self.assertEqual(body["coverage"]["observations"], 4)
        self.assertEqual(body["coverage"]["fiscal"]["notes"], 2)
        self.assertEqual(body["coverage"]["fiscal"]["amount_paid_total"], Decimal("150.50"))


if __name__ == "__main__":
    unittest.main()


class StoreDetailBeyondTheEndTests(unittest.TestCase):
    def test_a_page_beyond_the_end_still_reports_the_total(self):
        """Q5: página além do fim não pode zerar o total da loja."""
        cobertura = {"products": 12, "observations": 30,
                     "first_ref_date": date(2026, 9, 1), "last_ref_date": date(2026, 10, 1),
                     "notes": 3, "first_purchase_date": date(2026, 9, 1),
                     "last_purchase_date": date(2026, 10, 1),
                     "amount_paid_total": Decimal("99.90"),
                     "notes_with_access_key": 2, "notes_without_access_key": 1, "lines": 12}
        recorder = Recorder(store_rows=[{"id": STORE_A, "name": "Loja A"}], detail_rows=[],
                            coverage_row=cobertura, matched=12)
        app, auth = load_app(recorder)
        status, body = request(app, f"/stores/{STORE_A}/products",
                               query_string=b"offset=500",
                               token=auth.create_access_token(str(uuid.uuid4())))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["products"], [])
        self.assertEqual(body["page"]["matched"], 12)
        self.assertFalse(body["page"]["has_more"])

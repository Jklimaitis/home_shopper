"""Contrato da descoberta de catalogo (G06, P08 = A).

Tres camadas, como no resto da suite de rotas:

Camada 1 (ASGI, banco stubado): a rota e publica (sem JWT), a validacao de
`limit`/`offset`/`category_id`/`sort` acontece ANTES de qualquer leitura, o
formato no fio e o declarado (`{page, products}` com `category_id`/`category` por
produto) e o array cru de `Product` continua disponivel em `GET /products/list`.

Camada 2 (integracao, banco descartavel, papel dono): o filtro de categoria, o
filtro de texto com curingas escapados, a pagina (`matched`/`returned`/
`has_more`), as duas ordenacoes e -- criterio 3 do card -- o produto SEM
categoria continuar aparecendo quando nao ha filtro de categoria.

Camada 3 (integracao, `hs_app` + RLS): o catalogo e COMPARTILHADO (ADR-0004);
a rota le sem `app.user_id` e o papel da aplicacao enxerga o mesmo catalogo.

Dados sinteticos apenas. Os nomes carregam um token unico por teste porque o
banco descartavel e o MESMO das outras classes de integracao (`HS_INGEST_TEST_DSN`):
todo filtro por `q` e ancorado no token, entao a contagem nao depende do que as
outras classes deixaram no catalogo.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
# Mesma senha usada por tests/test_api_store_detail.py e test_api_login_rls.py.
APP_ROLE_PASSWORD = "ci_login_test"


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_catalog_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """O que o duble devolve por consulta, e o registro do que foi pedido."""

    def __init__(self, rows=(), matched=0, legacy_rows=()):
        self.rows = list(rows)
        self.matched = matched
        self.legacy_rows = list(legacy_rows)
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "count(*)::int AS matched" in sql:
            self._rows = [{"matched": self.recorder.matched}]
        elif "FROM products p" in sql:
            self._rows = self.recorder.rows
        elif "FROM products ORDER BY name" in sql:
            self._rows = self.recorder.legacy_rows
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
    spec = importlib.util.spec_from_file_location("hs_catalog_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth,
                                 "hs_catalog_main": module}):
        spec.loader.exec_module(module)
    return module


def request(module, path, query_string=b"", token=None):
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


PROD_A = "33333333-0000-4000-8000-0000000000a1"
PROD_B = "33333333-0000-4000-8000-0000000000a2"
CAT_A = "44444444-0000-4000-8000-0000000000c1"


class CatalogAsgiTests(unittest.TestCase):
    """Camada 1: quem pode ler, com que erro, e o formato no fio."""

    def test_discovery_needs_no_token_and_no_user_scope(self):
        """Catalogo e compartilhado (ADR-0004): publico e sem recorte por titular."""
        recorder = Recorder()
        app = load_app(recorder)
        with patch.object(app, "get_connection", return_value=FakeConnection(recorder)) as connect:
            status, body = request(app, "/products")
        self.assertEqual(status, 200, body)
        # `get_connection()` sem argumento: nenhum `user_id` vai para a conexao.
        connect.assert_called_once_with()

    def test_the_search_reaches_name_or_brand_with_the_expanded_forms(self):
        """`q` casa em nome OU marca, e o termo vai expandido (camada 1)."""
        recorder = Recorder()
        app = load_app(recorder)
        with patch.object(app, "get_connection", return_value=FakeConnection(recorder)):
            status, _ = request(app, "/products", query_string=b"q=hellmanns")
        self.assertEqual(status, 200)
        consultas = [c for c in recorder.calls if "FROM products p" in c[0]]
        self.assertTrue(consultas, "a rota não consultou o catálogo")
        sql, params = consultas[0]
        self.assertIn("coalesce(p.brand, '') ILIKE ANY", sql)
        self.assertEqual(params["q_patterns"], ["%hellmanns%"])

    def test_pagination_out_of_range_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app = load_app(recorder)
        for query in (b"limit=0", b"limit=201", b"offset=-1"):
            status, _ = request(app, "/products", query_string=query)
            self.assertEqual(status, 422, query)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco com pagina invalida")

    def test_category_id_that_is_not_a_uuid_is_rejected_before_any_database_access(self):
        recorder = Recorder()
        app = load_app(recorder)
        status, _ = request(app, "/products", query_string=b"category_id=nao-e-uuid")
        self.assertEqual(status, 422)
        self.assertEqual(recorder.calls, [])

    def test_sort_outside_the_whitelist_is_rejected_before_any_database_access(self):
        # `sort` escolhe uma chave do dicionario; texto livre nunca entra no SQL.
        recorder = Recorder()
        app = load_app(recorder)
        status, _ = request(app, "/products", query_string=b"sort=base_price")
        self.assertEqual(status, 422)
        self.assertEqual(recorder.calls, [])

    def test_the_wire_format_is_the_declared_one(self):
        rows = [
            {"id": uuid.UUID(PROD_A), "name": "ARROZ BRANCO 5KG", "brand": None,
             "base_unit": "G", "category_id": uuid.UUID(CAT_A),
             "category_name": "Synthetic Food", "total_matched": 2,
             "brand_origem": None, "brand_status": "sem_marca"},
            {"id": uuid.UUID(PROD_B), "name": "LEITE UHT 1L", "brand": "Synthetic",
             "base_unit": "ML", "category_id": None,
             "category_name": None, "total_matched": 2,
             "brand_origem": "derivado", "brand_status": "com_marca"},
        ]
        recorder = Recorder(rows=rows, matched=2)
        app = load_app(recorder)
        status, body = request(app, "/products", query_string=b"limit=2")
        self.assertEqual(status, 200, body)

        self.assertEqual(body["page"], {"limit": 2, "offset": 0, "matched": 2,
                                        "returned": 2, "has_more": False})
        first, second = body["products"]
        self.assertEqual(first["id"], PROD_A)
        self.assertEqual(first["category_id"], CAT_A)
        self.assertEqual(first["category"], "Synthetic Food")
        # Produto sem categoria: nulo no JSON, nunca string vazia nem "None".
        self.assertIsNone(second["category_id"])
        self.assertIsNone(second["category"])

    def test_an_empty_page_reports_the_measured_total(self):
        """Pagina vazia com filtro que casa: `matched` e o total medido, nao zero."""
        recorder = Recorder(rows=[], matched=7)
        app = load_app(recorder)
        status, body = request(app, "/products", query_string=b"offset=999")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["products"], [])
        self.assertEqual(body["page"]["matched"], 7)
        self.assertEqual(body["page"]["returned"], 0)
        self.assertFalse(body["page"]["has_more"])

    def test_the_legacy_flat_list_is_still_the_raw_array_of_product(self):
        """`GET /products/list` e a superficie v1: `list[Product]`, sem categoria."""
        legacy = [{"id": uuid.UUID(PROD_A), "name": "ARROZ BRANCO 5KG",
                   "brand": None, "base_unit": "G"}]
        recorder = Recorder(legacy_rows=legacy)
        app = load_app(recorder)
        status, body = request(app, "/products/list")
        self.assertEqual(status, 200, body)
        self.assertIsInstance(body, list)
        self.assertEqual(body, [{"id": PROD_A, "name": "ARROZ BRANCO 5KG",
                                 "brand": None, "base_unit": "G"}])
        # O `Product` v1 nao ganhou campo: quem itera a lista antiga nao quebra.
        self.assertEqual(set(body[0]), {"id", "name", "brand", "base_unit"})


# ─── Camadas 2 e 3: integracao contra banco descartavel ──────────────────────


class CatalogFixture(unittest.TestCase):
    """Base comum: duas categorias e cinco produtos com token unico por teste."""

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
        cls.conn = conn

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.token = uuid.uuid4().hex[:8].upper()
        self.cat_a = str(uuid.uuid4())
        self.cat_b = str(uuid.uuid4())
        self.name_a = f"AAZ Synthetic Food {self.token}"
        self.name_b = f"ZZZ Synthetic Cleaning {self.token}"
        self.products = {
            "arroz": (str(uuid.uuid4()), f"AAA ARROZ {self.token}", self.cat_a, "G"),
            "leite": (str(uuid.uuid4()), f"BBB LEITE {self.token}", self.cat_a, "ML"),
            "sabao": (str(uuid.uuid4()), f"CCC SABAO {self.token}", self.cat_b, "UN"),
            "sem_categoria": (str(uuid.uuid4()), f"DDD SEM CATEGORIA {self.token}", None, "UN"),
            "promo": (str(uuid.uuid4()), f"EEE PROMO 10% {self.token}", self.cat_a, "UN"),
        }
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO categories (id, name) VALUES (%s, %s), (%s, %s)",
                    (self.cat_a, self.name_a, self.cat_b, self.name_b),
                )
                for product_id, name, category_id, base_unit in self.products.values():
                    cur.execute(
                        "INSERT INTO products (id, name, category_id, base_unit) "
                        "VALUES (%s, %s, %s, %s)",
                        (product_id, name, category_id, base_unit),
                    )

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM products WHERE id = ANY(%s::uuid[])",
                            ([pid for pid, _, _, _ in self.products.values()],))
                cur.execute("DELETE FROM categories WHERE id = ANY(%s::uuid[])",
                            ([self.cat_a, self.cat_b],))

    # -- helpers -------------------------------------------------------------

    def _catalog(self, **kwargs):
        kwargs.setdefault("limit", 50)
        kwargs.setdefault("offset", 0)
        kwargs.setdefault("sort", "name")
        return self.app.list_products(**kwargs)

    def _names(self, body):
        return [row["name"] for row in body["products"]]

    def _ids(self, body):
        return {str(row["id"]) for row in body["products"]}

    def _seed_names(self):
        return {name for _, name, _, _ in self.products.values()}


class CatalogFilterTests(CatalogFixture):
    """Camada 2: filtro de categoria, texto, pagina e ordenacao (P08 = A)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_catalog_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_catalog_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_category_filter_returns_only_that_category_and_the_filtered_total(self):
        body = self._catalog(q=self.token, category_id=uuid.UUID(self.cat_a))

        self.assertEqual(body["page"]["matched"], 3)
        self.assertEqual(body["page"]["returned"], 3)
        self.assertFalse(body["page"]["has_more"])
        self.assertEqual(self._names(body), [f"AAA ARROZ {self.token}",
                                             f"BBB LEITE {self.token}",
                                             f"EEE PROMO 10% {self.token}"])

    def test_each_item_carries_the_category_so_the_filter_is_verifiable(self):
        """G06: sem `category_id`/`category` na resposta o filtro nao e conferivel."""
        body = self._catalog(q=self.token, category_id=uuid.UUID(self.cat_b))

        self.assertEqual(body["page"]["matched"], 1)
        row = body["products"][0]
        self.assertEqual(str(row["category_id"]), self.cat_b)
        self.assertEqual(row["category"], self.name_b)
        self.assertEqual(row["name"], f"CCC SABAO {self.token}")

    def test_product_without_category_is_still_listed_when_no_category_filter_is_applied(self):
        """Criterio 3 do card: `category_id IS NULL` nao some do catalogo."""
        body = self._catalog(q=self.token)

        self.assertEqual(body["page"]["matched"], 5)
        self.assertEqual(self._ids(body), {pid for pid, _, _, _ in self.products.values()})
        orphan = next(row for row in body["products"]
                      if row["name"] == f"DDD SEM CATEGORIA {self.token}")
        self.assertIsNone(orphan["category_id"])
        self.assertIsNone(orphan["category"])

    def test_the_category_filter_excludes_the_product_without_category(self):
        body = self._catalog(q=self.token, category_id=uuid.UUID(self.cat_a))

        self.assertNotIn(f"DDD SEM CATEGORIA {self.token}", self._names(body))

    def test_text_and_category_filters_combine_with_and(self):
        # "SABAO" existe, mas na categoria A: o par de filtros nao pode casar.
        combined = self._catalog(q="SABAO", category_id=uuid.UUID(self.cat_a))
        self.assertEqual(combined["page"]["matched"], 0)
        self.assertEqual(combined["products"], [])

        only_text = self._catalog(q=f"SABAO {self.token}")
        self.assertEqual(only_text["page"]["matched"], 1)
        self.assertEqual(only_text["products"][0]["name"], f"CCC SABAO {self.token}")

    def test_search_wildcards_are_matched_literally(self):
        """`%` e texto digitado, nao "todos os produtos" (o catalogo tem 384 linhas)."""
        body = self._catalog(q="%")

        self.assertEqual(body["page"]["matched"], 1)
        self.assertEqual(self._names(body), [f"EEE PROMO 10% {self.token}"])

    def test_pagination_reports_the_filtered_total_not_the_page(self):
        first = self._catalog(q=self.token, limit=2, offset=0)
        self.assertEqual((first["page"]["matched"], first["page"]["returned"],
                          first["page"]["has_more"]), (5, 2, True))

        last = self._catalog(q=self.token, limit=2, offset=4)
        self.assertEqual((last["page"]["matched"], last["page"]["returned"],
                          last["page"]["has_more"]), (5, 1, False))

    def test_paging_through_the_catalogue_visits_every_product_once(self):
        seen = []
        for offset in (0, 2, 4):
            seen.extend(self._ids(self._catalog(q=self.token, limit=2, offset=offset)))
        self.assertEqual(len(seen), 5)
        self.assertEqual(set(seen), {pid for pid, _, _, _ in self.products.values()})

    def test_a_page_beyond_the_end_still_reports_the_filtered_total(self):
        # O `count(*) OVER ()` nao tem linha para carregar quando a pagina esta
        # vazia; devolver zero afirmaria "o filtro nao casou nada".
        body = self._catalog(q=self.token, offset=999)

        self.assertEqual(body["products"], [])
        self.assertEqual(body["page"]["matched"], 5)
        self.assertEqual(body["page"]["returned"], 0)
        self.assertFalse(body["page"]["has_more"])

    def test_an_unknown_category_returns_an_empty_page(self):
        body = self._catalog(category_id=uuid.uuid4())

        self.assertEqual(body["products"], [])
        self.assertEqual(body["page"]["matched"], 0)

    def test_ordering_by_category_puts_the_uncategorised_product_last(self):
        body = self._catalog(q=self.token, sort="category")

        self.assertEqual([row["category"] for row in body["products"]],
                         [self.name_a, self.name_a, self.name_a, self.name_b, None])
        self.assertEqual(self._names(body), [f"AAA ARROZ {self.token}",
                                             f"BBB LEITE {self.token}",
                                             f"EEE PROMO 10% {self.token}",
                                             f"CCC SABAO {self.token}",
                                             f"DDD SEM CATEGORIA {self.token}"])

    def test_ordering_by_name_is_the_default_and_is_alphabetical(self):
        default = self._catalog(q=self.token)
        explicit = self._catalog(q=self.token, sort="name")

        expected = sorted(self._seed_names())
        self.assertEqual(self._names(default), expected)
        self.assertEqual(self._names(explicit), expected)


class CatalogQueryStringTests(CatalogFixture):
    """Camada 2b: query string -> FastAPI -> SQL -> psycopg2.

    A classe de defeito do G10-FIX (`can't adapt type 'UUID'`): o FastAPI converte
    `category_id` em `uuid.UUID` e o psycopg2 nao adapta esse tipo. Aqui o caminho
    inteiro e exercitado -- query string de verdade, nao chamada direta da view.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_catalog_main_qs", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_catalog_main_qs": module}):
            spec.loader.exec_module(module)
        cls.module = module

    def test_category_id_in_the_query_string_is_adapted_by_the_driver(self):
        query = f"q={self.token}&category_id={self.cat_b}".encode()
        status, body = request(self.module, "/products", query_string=query)

        self.assertEqual(status, 200, body)
        self.assertEqual(body["page"]["matched"], 1)
        self.assertEqual(body["products"][0]["name"], f"CCC SABAO {self.token}")
        self.assertEqual(body["products"][0]["category_id"], self.cat_b)

    def test_sort_and_limit_from_the_query_string(self):
        query = f"q={self.token}&sort=category&limit=2".encode()
        status, body = request(self.module, "/products", query_string=query)

        self.assertEqual(status, 200, body)
        self.assertEqual((body["page"]["limit"], body["page"]["returned"],
                          body["page"]["has_more"]), (2, 2, True))
        self.assertEqual([row["category"] for row in body["products"]],
                         [self.name_a, self.name_a])

    def test_the_legacy_flat_list_route_is_reachable_next_to_the_product_id_route(self):
        """"list" nao pode ser lido como id de produto (ordem de registro)."""
        status, body = request(self.module, "/products/list")

        self.assertEqual(status, 200, body)
        self.assertIsInstance(body, list)
        self.assertIn(f"AAA ARROZ {self.token}", [row["name"] for row in body])


class CatalogRlsTests(CatalogFixture):
    """Camada 3: `hs_app` sem `app.user_id` le o catalogo compartilhado."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()
        parsed = psycopg2.extensions.parse_dsn(cls.dsn)
        cls.app_dsn = (
            f"host={parsed.get('host', '127.0.0.1')} port={parsed.get('port', 5432)} "
            f"dbname={cls.db_name} user=hs_app password={APP_ROLE_PASSWORD}"
        )
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute(f"ALTER ROLE hs_app PASSWORD '{APP_ROLE_PASSWORD}'")

        def app_role_connection(user_id=None):
            # A rota publica NAO passa `user_id`: a conexao fica sem `app.user_id`.
            conn = psycopg2.connect(cls.app_dsn, cursor_factory=RealDictCursor)
            if user_id is not None:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
            return conn

        database = types.ModuleType("database")
        database.get_connection = app_role_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_catalog_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_catalog_main_rls": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_the_app_role_reads_the_shared_catalogue_without_a_user_scope(self):
        """O catalogo nao tem recorte por titular (ADR-0004): a RLS nao o esconde."""
        body = self._catalog(q=self.token, category_id=uuid.UUID(self.cat_a))

        self.assertEqual(body["page"]["matched"], 3)
        self.assertEqual([row["category"] for row in body["products"]],
                         [self.name_a, self.name_a, self.name_a])

    def test_the_uncategorised_product_is_readable_by_the_app_role_too(self):
        body = self._catalog(q=self.token)

        self.assertEqual(body["page"]["matched"], 5)
        self.assertIn(f"DDD SEM CATEGORIA {self.token}", self._names(body))


if __name__ == "__main__":
    unittest.main()

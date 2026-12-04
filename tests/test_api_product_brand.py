"""Contrato da marca no catalogo: procedencia, filtro e lista de marcas (db/026).

Quatro camadas, no mesmo desenho das outras rotas:

Camada 1 (ASGI, banco stubado): `GET /products` e `GET /brands` sao PUBLICAS e
chamam `get_connection()` sem `user_id` (catalogo compartilhado, ADR-0004);
`brand_status` fora da lista e 422 ANTES de qualquer leitura; o formato no fio
carrega `brand_origem`/`brand_status` (nulos quando nao ha registro) e
`/brands` devolve `{brand, product_count}`. A superficie v1 (`/products/list`)
NAO ganhou os campos novos.

Camada 2 (integracao, banco descartavel, papel dono): o filtro de marca filtra
de verdade -- duas marcas diferentes devolvem conjuntos diferentes e disjuntos --,
sem diferenciar caixa; marca que nao existe devolve pagina vazia com
`matched = 0`; `brand_status = sem_marca` devolve SO os decididos; o produto
legado (marca preenchida, `brand_status` nulo) sai com os dois campos nulos; sem
filtro, o conjunto e o mesmo de antes, com dois campos a mais. `GET /brands`
nao lista marca inexistente (produto `sem_marca`/`pendente` nao tem marca), nao
duplica a mesma marca escrita em caixas diferentes e ordena por nome.

Camada 2b (query string -> FastAPI -> SQL -> psycopg2): `?brand=` com espaco
(codificado), `?brand_status=` e `/brands` alcancavel pela rota de verdade.

Camada 3 (integracao, `hs_app` + RLS): o papel da aplicacao, sem `app.user_id`,
le o mesmo recorte de marca -- `products` nao esta sob RLS.

Dados sinteticos apenas. Todo nome e toda marca carregam um token unico por
teste, porque o banco descartavel e o MESMO das outras classes de integracao
(`HS_INGEST_TEST_DSN`) e `GET /brands` le o catalogo inteiro: as assercoes da
lista sao ancoradas no token, nunca no total global.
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
from urllib.parse import urlencode

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
# Mesma senha das outras classes de integracao (mesmo banco descartavel).
APP_ROLE_PASSWORD = "ci_login_test"


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_brand_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    """O que o duble devolve por consulta, e o registro do que foi pedido."""

    def __init__(self, rows=(), matched=0, legacy_rows=(), brand_rows=()):
        self.rows = list(rows)
        self.matched = matched
        self.legacy_rows = list(legacy_rows)
        self.brand_rows = list(brand_rows)
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if "por_grafia" in sql:
            self._rows = self.recorder.brand_rows
        elif "count(*)::int AS matched" in sql:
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
    spec = importlib.util.spec_from_file_location("hs_brand_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth,
                                 "hs_brand_main": module}):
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


PROD_A = "55555555-0000-4000-8000-0000000000a1"
PROD_B = "55555555-0000-4000-8000-0000000000a2"
CAT_A = "66666666-0000-4000-8000-0000000000c1"


class BrandAsgiTests(unittest.TestCase):
    """Camada 1: quem pode ler, com que erro, e o formato no fio."""

    def test_brand_filter_and_brand_list_are_public_and_take_no_user_scope(self):
        """Catalogo e compartilhado (ADR-0004): publico e sem recorte por titular."""
        recorder = Recorder()
        app = load_app(recorder)
        with patch.object(app, "get_connection",
                          side_effect=lambda *a, **k: FakeConnection(recorder)) as connect:
            status, body = request(app, "/products",
                                   query_string=urlencode({"brand": "Marca Um"}).encode())
            self.assertEqual(status, 200, body)
            status, body = request(app, "/brands")
            self.assertEqual(status, 200, body)
        self.assertEqual([call.args + tuple(call.kwargs.values())
                          for call in connect.call_args_list], [(), ()],
                         "alguma rota de marca passou user_id para a conexao")

    def test_brand_status_outside_the_list_is_rejected_before_any_database_access(self):
        # `brand_status` e vocabulario fechado: valor inventado e 422, nunca
        # lista vazia silenciosa (vazio se confunde com "nada tem essa marca").
        recorder = Recorder()
        app = load_app(recorder)
        for value in ("com_marcas", "sem-marca", "SEM_MARCA", ""):
            status, _ = request(app, "/products",
                                query_string=urlencode({"brand_status": value}).encode())
            self.assertEqual(status, 422, value)
        self.assertEqual(recorder.calls, [], "a rota consultou o banco com estado invalido")

    def test_the_product_wire_format_carries_the_brand_provenance(self):
        rows = [
            {"id": uuid.UUID(PROD_A), "name": "ARROZ BRANCO 5KG", "brand": None,
             "base_unit": "G", "category_id": uuid.UUID(CAT_A),
             "category_name": "Synthetic Food", "total_matched": 2,
             "brand_origem": None, "brand_status": "sem_marca"},
            {"id": uuid.UUID(PROD_B), "name": "LEITE UHT 1L", "brand": "Synthetic",
             "base_unit": "ML", "category_id": None, "category_name": None,
             "total_matched": 2, "brand_origem": "derivado",
             "brand_status": "com_marca"},
        ]
        recorder = Recorder(rows=rows, matched=2)
        app = load_app(recorder)
        status, body = request(app, "/products", query_string=b"limit=2")
        self.assertEqual(status, 200, body)

        first, second = body["products"]
        self.assertEqual(set(first), {"id", "name", "brand", "base_unit",
                                      "category_id", "category", "brand_origem",
                                      "brand_status"})
        # "sem marca por decisao": valor nulo E o estado que diz que foi decidido.
        self.assertIsNone(first["brand"])
        self.assertIsNone(first["brand_origem"])
        self.assertEqual(first["brand_status"], "sem_marca")
        self.assertEqual(second["brand"], "Synthetic")
        self.assertEqual(second["brand_origem"], "derivado")
        self.assertEqual(second["brand_status"], "com_marca")

    def test_the_brand_list_wire_format_is_name_plus_count(self):
        recorder = Recorder(brand_rows=[{"brand": "Marca Um", "product_count": 3},
                                        {"brand": "Marca Dois", "product_count": 1}])
        app = load_app(recorder)
        status, body = request(app, "/brands")
        self.assertEqual(status, 200, body)
        self.assertEqual(body, [{"brand": "Marca Um", "product_count": 3},
                                {"brand": "Marca Dois", "product_count": 1}])

    def test_the_legacy_flat_list_did_not_gain_the_brand_fields(self):
        """`/products/list` e a superficie v1 congelada: quatro campos, como antes."""
        legacy = [{"id": uuid.UUID(PROD_A), "name": "ARROZ BRANCO 5KG",
                   "brand": None, "base_unit": "G"}]
        recorder = Recorder(legacy_rows=legacy)
        app = load_app(recorder)
        status, body = request(app, "/products/list")
        self.assertEqual(status, 200, body)
        self.assertEqual(set(body[0]), {"id", "name", "brand", "base_unit"})


# ─── Camadas 2, 2b e 3: integracao contra banco descartavel ──────────────────


class BrandFixture(unittest.TestCase):
    """Base comum: oito produtos cobrindo os quatro estados de marca do banco.

    O catalogo do fixture (token unico por teste, para conviver no mesmo banco
    descartavel das outras classes):

      * duas grafias da MESMA marca ("Marca Alfa TOKEN" e "marca alfa TOKEN");
      * uma marca diferente ("Marca Beta TOKEN") -- e a prova de que o filtro
        filtra: os dois recortes tem de ser disjuntos;
      * dois produtos `sem_marca` (decisao: brand e brand_origem nulos);
      * um produto `pendente` (aguardando avaliacao, tambem sem marca);
      * um produto LEGADO: `brand` preenchida e `brand_status`/`brand_origem`
        nulos -- valor herdado, sem procedencia registrada;
      * um produto com marca EM BRANCO (texto vazio), que nao e marca.
    """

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
        self.alfa = f"Marca Alfa {self.token}"
        self.alfa_minuscula = f"marca alfa {self.token}"
        self.beta = f"Marca Beta {self.token}"
        self.legado = f"Marca Legado {self.token}"
        # (chave, nome, unidade, brand, brand_origem, brand_status)
        self.seed = {
            "alfa_a": (f"AAA ALFA A {self.token}", "G", self.alfa, "derivado", "com_marca"),
            "alfa_b": (f"BBB ALFA B {self.token}", "G", self.alfa_minuscula,
                       "informado", "com_marca"),
            "beta": (f"CCC BETA {self.token}", "UN", self.beta, "derivado", "com_marca"),
            "sem_marca_1": (f"DDD SEM MARCA 1 {self.token}", "G", None, None, "sem_marca"),
            "sem_marca_2": (f"EEE SEM MARCA 2 {self.token}", "ML", None, None, "sem_marca"),
            "legado": (f"FFF LEGADO {self.token}", "UN", self.legado, None, None),
            "pendente": (f"GGG PENDENTE {self.token}", "UN", None, None, "pendente"),
            "marca_vazia": (f"HHH MARCA VAZIA {self.token}", "UN", "", None, None),
        }
        self.products = {}
        with self.conn:
            with self.conn.cursor() as cur:
                for chave, (name, base_unit, brand, origem, status) in self.seed.items():
                    product_id = str(uuid.uuid4())
                    cur.execute(
                        "INSERT INTO products (id, name, base_unit, brand, "
                        "brand_origem, brand_status) VALUES (%s, %s, %s, %s, %s, %s)",
                        (product_id, name, base_unit, brand, origem, status),
                    )
                    self.products[chave] = {"id": product_id, "name": name}

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM products WHERE id = ANY(%s::uuid[])",
                            ([row["id"] for row in self.products.values()],))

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

    def _seed_ids(self):
        return {row["id"] for row in self.products.values()}

    def _brands_with_token(self):
        return [row for row in self.app.list_brands()
                if str(row["brand"]).endswith(self.token)]


class BrandFilterTests(BrandFixture):
    """Camada 2: o filtro de marca e o de estado, com o total filtrado."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_brand_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_brand_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_two_different_brands_return_two_different_disjoint_sets(self):
        # O criterio do card: prova de que o filtro filtra. Se a rota ignorasse
        # `brand`, os dois recortes devolveriam os mesmos 8 produtos do token.
        alfa = self._catalog(q=self.token, brand=self.alfa)
        beta = self._catalog(q=self.token, brand=self.beta)

        self.assertEqual(alfa["page"]["matched"], 2)
        self.assertEqual(beta["page"]["matched"], 1)
        self.assertEqual(self._names(alfa), [f"AAA ALFA A {self.token}",
                                             f"BBB ALFA B {self.token}"])
        self.assertEqual(self._names(beta), [f"CCC BETA {self.token}"])
        self.assertEqual(self._ids(alfa) & self._ids(beta), set())
        self.assertEqual(len(self._ids(alfa) | self._ids(beta)), 3)
        self.assertNotIn(self.products["beta"]["name"], self._names(alfa))

    def test_the_brand_filter_does_not_care_about_case(self):
        for spelling in (self.alfa, self.alfa.upper(), self.alfa.lower(),
                         self.alfa_minuscula, f"  {self.alfa}  "):
            body = self._catalog(q=self.token, brand=spelling)
            self.assertEqual(self._ids(body),
                             {self.products["alfa_a"]["id"],
                              self.products["alfa_b"]["id"]}, spelling)

    def test_a_brand_that_does_not_exist_is_an_empty_page_not_a_broken_one(self):
        body = self._catalog(q=self.token, brand=f"Marca Inexistente {self.token}")

        self.assertEqual(body["products"], [])
        self.assertEqual(body["page"]["matched"], 0)
        self.assertEqual(body["page"]["returned"], 0)
        self.assertFalse(body["page"]["has_more"])

    def test_brand_status_sem_marca_returns_only_the_decided_products(self):
        # Criterio do card: "sem marca por decisao" e pedivel. O produto legado
        # (marca preenchida, status nulo) e o `pendente` NAO sao sem_marca.
        body = self.app.list_products(brand_status="sem_marca", limit=200,
                                      offset=0, sort="name")

        names = self._names(body)
        self.assertIn(self.products["sem_marca_1"]["name"], names)
        self.assertIn(self.products["sem_marca_2"]["name"], names)
        self.assertNotIn(self.products["legado"]["name"], names)
        self.assertNotIn(self.products["pendente"]["name"], names)
        self.assertNotIn(self.products["alfa_a"]["name"], names)
        for row in body["products"]:
            self.assertIsNone(row["brand"], row["name"])
            self.assertIsNone(row["brand_origem"], row["name"])
            self.assertEqual(row["brand_status"], "sem_marca", row["name"])

    def test_brand_status_pendente_is_the_unreviewed_catalogue(self):
        body = self._catalog(q=self.token, brand_status="pendente")

        self.assertEqual(self._names(body), [self.products["pendente"]["name"]])
        self.assertEqual(body["page"]["matched"], 1)

    def test_the_legacy_product_keeps_its_brand_and_has_null_provenance(self):
        body = self._catalog(q=self.token)
        rows = {row["name"]: row for row in body["products"]}

        legacy = rows[self.products["legado"]["name"]]
        self.assertEqual(legacy["brand"], self.legado)
        # Nulo e "sem procedencia registrada", nao "sem marca": o valor existe.
        self.assertIsNone(legacy["brand_origem"])
        self.assertIsNone(legacy["brand_status"])

        informed = rows[self.products["alfa_b"]["name"]]
        self.assertEqual(informed["brand_origem"], "informado")
        self.assertEqual(informed["brand_status"], "com_marca")

    def test_without_a_brand_filter_the_catalogue_is_the_same_set_as_before(self):
        # Compatibilidade: nenhum filtro novo, nenhum produto a menos -- so os
        # dois campos de procedencia a mais em cada item.
        body = self._catalog(q=self.token)

        self.assertEqual(body["page"]["matched"], 8)
        self.assertEqual(self._ids(body), self._seed_ids())
        for row in body["products"]:
            self.assertIn("brand_origem", row)
            self.assertIn("brand_status", row)

    def test_a_blank_or_padded_brand_is_absence_of_filter(self):
        # "todas" num formulario chega como `brand=`: ausencia de filtro, nunca
        # um filtro por marca de nome vazio.
        for value in ("", "   "):
            body = self._catalog(q=self.token, brand=value)
            self.assertEqual(self._ids(body), self._seed_ids(), repr(value))

    def test_brand_and_state_filters_combine_with_and(self):
        # Alfa tem marca; sem_marca nao tem. O par nao pode casar nada.
        combined = self._catalog(q=self.token, brand=self.alfa,
                                 brand_status="sem_marca")
        self.assertEqual(combined["products"], [])
        self.assertEqual(combined["page"]["matched"], 0)

        consistent = self._catalog(q=self.token, brand=self.alfa,
                                   brand_status="com_marca")
        self.assertEqual(consistent["page"]["matched"], 2)


class BrandsListTests(BrandFixture):
    """Camada 2: `GET /brands` -- marcas reais, sem duplicata, ordenadas."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_brands_main_db", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_brands_main_db": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_brands_lists_each_brand_once_with_its_product_count(self):
        rows = {str(row["brand"]).lower(): row for row in self._brands_with_token()}

        self.assertIn(self.alfa.lower(), rows)
        self.assertEqual(rows[self.alfa.lower()]["product_count"], 2)
        self.assertEqual(rows[self.beta.lower()]["product_count"], 1)
        self.assertEqual(rows[self.legado.lower()]["product_count"], 1)

    def test_a_brand_written_in_two_cases_is_one_row_not_two(self):
        # O filtro de `GET /products` nao diferencia caixa, entao duas grafias
        # seriam duas opcoes devolvendo o mesmo conjunto -- e cada contagem
        # seria meia verdade.
        alfa_rows = [row for row in self._brands_with_token()
                     if str(row["brand"]).lower() == self.alfa.lower()]
        self.assertEqual(len(alfa_rows), 1)
        # Grafia escolhida: a mais frequente; no empate (1x1), a alfabetica.
        self.assertEqual(alfa_rows[0]["brand"], self.alfa)

    def test_products_without_a_brand_do_not_create_a_brand_option(self):
        # Criterio do card: `sem_marca` (e `pendente`, e marca em branco) nao
        # tem marca para listar. A soma das contagens do token prova que os
        # quatro produtos sem marca nao viraram linha nenhuma.
        token_rows = self._brands_with_token()

        self.assertEqual(sum(row["product_count"] for row in token_rows), 4)
        self.assertEqual(len(token_rows), 3)
        for row in token_rows:
            self.assertNotEqual(str(row["brand"]).strip(), "")

    def test_the_list_is_ordered_by_name_and_has_no_empty_name(self):
        rows = self.app.list_brands()
        names = [str(row["brand"]) for row in rows]

        self.assertEqual(names, sorted(names, key=str.lower))
        self.assertNotIn("", names)
        self.assertTrue(all(name.strip() for name in names))


class BrandQueryStringTests(BrandFixture):
    """Camada 2b: query string -> FastAPI -> SQL -> psycopg2."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth = load_auth()

        def get_connection(user_id=None):
            return psycopg2.connect(cls.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_brand_main_qs", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_brand_main_qs": module}):
            spec.loader.exec_module(module)
        cls.module = module

    def test_brand_from_the_query_string_filters_through_the_driver(self):
        # Marca com espaco, codificada como o navegador/formulario faria.
        query = urlencode({"q": self.token, "brand": self.alfa}).encode()
        status, body = request(self.module, "/products", query_string=query)

        self.assertEqual(status, 200, body)
        self.assertEqual(body["page"]["matched"], 2)
        self.assertEqual(sorted(row["name"] for row in body["products"]),
                         [f"AAA ALFA A {self.token}", f"BBB ALFA B {self.token}"])
        self.assertEqual([row["brand_status"] for row in body["products"]],
                         ["com_marca", "com_marca"])

    def test_brand_status_from_the_query_string_is_used(self):
        query = urlencode({"q": self.token, "brand_status": "sem_marca"}).encode()
        status, body = request(self.module, "/products", query_string=query)

        self.assertEqual(status, 200, body)
        self.assertEqual(body["page"]["matched"], 2)
        self.assertEqual(sorted(row["name"] for row in body["products"]),
                         [f"DDD SEM MARCA 1 {self.token}",
                          f"EEE SEM MARCA 2 {self.token}"])

    def test_the_brand_list_route_is_reachable(self):
        status, body = request(self.module, "/brands")

        self.assertEqual(status, 200, body)
        self.assertIsInstance(body, list)
        self.assertIn(self.beta.lower(),
                      [str(row["brand"]).lower() for row in body])


class BrandRlsTests(BrandFixture):
    """Camada 3: `hs_app` sem `app.user_id` le o mesmo recorte de marca."""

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
            conn = psycopg2.connect(cls.app_dsn, cursor_factory=RealDictCursor)
            if user_id is not None:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
            return conn

        database = types.ModuleType("database")
        database.get_connection = app_role_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_brand_main_rls", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": auth,
                                      "hs_brand_main_rls": module}):
            spec.loader.exec_module(module)
        cls.app = module

    def test_the_app_role_reads_the_same_brand_filter(self):
        body = self._catalog(q=self.token, brand=self.beta)

        self.assertEqual(body["page"]["matched"], 1)
        self.assertEqual(self._names(body), [f"CCC BETA {self.token}"])
        self.assertEqual(body["products"][0]["brand_origem"], "derivado")

    def test_the_app_role_reads_the_same_brand_list(self):
        rows = {str(row["brand"]).lower(): row for row in self._brands_with_token()}

        self.assertEqual(rows[self.alfa.lower()]["product_count"], 2)


if __name__ == "__main__":
    unittest.main()

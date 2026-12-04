"""Contrato de `GET /catalog/options` — pares produto+apresentação para o vínculo manual.

Por que existe: a revisão decide `CONFIRMED` com DOIS identificadores
(`product_id` + `presentation_id`) e o catálogo não tinha superfície que
devolvesse o par. A tela de revisão só oferecia o candidato do matcher; o
caminho manual pedia dois UUIDs digitados à mão.

Camadas, como no resto da suíte de rotas:

Camada 1 (ASGI, banco stubado): a rota é pública (sem JWT), o termo curto e a
paginação inválida são recusados ANTES de qualquer leitura, e o formato no fio é
o declarado — incluindo o rótulo do conteúdo, que nunca inventa medida.

Camada 2 (integração, banco descartável): produto sem apresentação não aparece
(o par seria incompleto e o `PATCH` recusaria), produto fundido
(`merged_into`) não aparece, os curingas do ILIKE são literais e a paginação
reporta o total medido.

Dados sintéticos apenas; cada nome carrega um token único por teste porque o
banco descartável é o mesmo das outras classes de integração.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
import uuid
from urllib.parse import quote
from pathlib import Path
from unittest.mock import patch

import psycopg2
from psycopg2.extras import RealDictCursor

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

DSN_ENV = "HS_INGEST_TEST_DSN"

PROD_A = "55555555-0000-4000-8000-0000000000a1"
PROD_B = "55555555-0000-4000-8000-0000000000a2"
PRES_A = "66666666-0000-4000-8000-0000000000b1"
PRES_B = "66666666-0000-4000-8000-0000000000b2"


# ─── Camada 1: ASGI com banco stubado ────────────────────────────────────────


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_options_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class Recorder:
    def __init__(self, rows=(), error=None, matched=0):
        self.rows = list(rows)
        self.error = error
        self.matched = matched
        self.calls = []


class FakeCursor:
    def __init__(self, recorder):
        self.recorder = recorder
        self._rows = []

    def execute(self, sql, params=None):
        self.recorder.calls.append((sql, params))
        if self.recorder.error is not None:
            raise self.recorder.error
        if "count(*)::int AS matched" in sql:
            # Consulta de contagem do fallback (página além do fim).
            self._rows = [{"matched": self.recorder.matched}]
        elif "JOIN presentations pr" in sql:
            self._rows = self.recorder.rows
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

    def cursor(self, **_kwargs):
        # `tuple_cursor` pede `cursor_factory=...`; o dublê aceita e ignora —
        # sem isto, qualquer serviço que leia por posição quebra na suíte.
        return FakeCursor(self.recorder)

    def close(self):
        pass


def load_app(recorder):
    auth = load_auth()
    database = types.ModuleType("database")
    database.get_connection = lambda user_id=None: FakeConnection(recorder)  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("hs_options_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth,
                                 "hs_options_main": module}):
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


class CatalogOptionsAsgiTests(unittest.TestCase):
    """Camada 1: quem pode ler, o que é recusado antes do banco e o formato."""

    def test_options_need_no_token_and_no_user_scope(self):
        recorder = Recorder()
        app = load_app(recorder)
        with patch.object(app, "get_connection", return_value=FakeConnection(recorder)) as connect:
            status, body = request(app, "/catalog/options", query_string=b"q=leite")
        self.assertEqual(status, 200, body)
        connect.assert_called_once_with()
        self.assertTrue(recorder.calls, "a rota não consultou o banco")

    def test_term_shorter_than_two_characters_is_rejected_before_any_read(self):
        for query in (b"", b"q=", b"q=l"):
            recorder = Recorder()
            app = load_app(recorder)
            status, _ = request(app, "/catalog/options", query_string=query)
            self.assertEqual(status, 422, query)
            self.assertEqual(recorder.calls, [], query)

    def test_pagination_out_of_range_is_rejected_before_any_read(self):
        for query in (b"q=leite&limit=0", b"q=leite&limit=51", b"q=leite&offset=-1"):
            recorder = Recorder()
            app = load_app(recorder)
            status, _ = request(app, "/catalog/options", query_string=query)
            self.assertEqual(status, 422, query)
            self.assertEqual(recorder.calls, [], query)

    def test_the_wire_format_carries_the_pair_the_decision_needs(self):
        rows = [
            {"product_id": uuid.UUID(PROD_A), "product_name": "LEITE UHT 1L",
             "brand": "Synthetic", "base_unit": "ML", "presentation_id": uuid.UUID(PRES_A),
             "content_quantity": 1000, "content_unit": "ML", "factor_base": 1000,
             "total_matched": 2},
            {"product_id": uuid.UUID(PROD_B), "product_name": "ARROZ BRANCO 5KG",
             "brand": None, "base_unit": "G", "presentation_id": uuid.UUID(PRES_B),
             "content_quantity": None, "content_unit": None, "factor_base": 1,
             "total_matched": 2},
        ]
        recorder = Recorder(rows=rows)
        app = load_app(recorder)
        status, body = request(app, "/catalog/options", query_string=b"q=leite")
        self.assertEqual(status, 200, body)

        self.assertEqual(body["query"], "leite")
        self.assertEqual(body["matched"], 2)
        self.assertEqual(body["returned"], 2)
        self.assertFalse(body["has_more"])

        first, second = body["options"]
        self.assertEqual(first["product_id"], PROD_A)
        self.assertEqual(first["presentation_id"], PRES_A)
        # 1000.000000 não pode virar "1E+3".
        self.assertEqual(first["presentation_label"], "1000 ML")
        # Sem conteúdo medido o rótulo diz a ausência — nunca inventa medida.
        self.assertEqual(second["presentation_label"], "conteúdo não declarado")
        self.assertIsNone(second["brand"])
        self.assertIsNone(second["content_quantity"])

    def test_a_page_beyond_the_end_still_reports_the_total(self):
        """Q5: sem linha não existe `count(*) OVER ()`; o total vinha zero."""
        recorder = Recorder(rows=[], matched=7)
        app = load_app(recorder)
        status, body = request(app, "/catalog/options", query_string=b"q=leite&offset=500")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["options"], [])
        self.assertEqual(body["matched"], 7)
        self.assertFalse(body["has_more"])

    def test_an_empty_page_still_reports_zero_and_no_options(self):
        recorder = Recorder(rows=[])
        app = load_app(recorder)
        status, body = request(app, "/catalog/options", query_string=b"q=zzzz")
        self.assertEqual(status, 200, body)
        self.assertEqual(body["options"], [])
        self.assertEqual(body["matched"], 0)
        self.assertEqual(body["returned"], 0)
        self.assertFalse(body["has_more"])


# ─── Camada 2: integração contra banco descartável ───────────────────────────


class CatalogOptionsIntegrationTests(unittest.TestCase):
    """O que o SQL garante: par completo, sem fundido, com curinga literal."""

    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            name = cur.fetchone()[0]
        conn.close()
        if not name.startswith("hs_ingest_test_"):
            raise unittest.SkipTest(f"DSN não é de banco descartável ({name})")
        cls.auth = load_auth()

    def setUp(self):
        self.token = uuid.uuid4().hex[:8].upper()
        self.conn = psycopg2.connect(self.dsn, cursor_factory=RealDictCursor)
        self.product_with_presentation = str(uuid.uuid4())
        self.product_without_presentation = str(uuid.uuid4())
        self.merged_product = str(uuid.uuid4())
        self.survivor = str(uuid.uuid4())
        self.percent_product = str(uuid.uuid4())
        self.name = f"LEITE OPTIONS {self.token}"

        def get_connection(user_id=None):
            return psycopg2.connect(self.dsn, cursor_factory=RealDictCursor)

        database = types.ModuleType("database")
        database.get_connection = get_connection  # type: ignore[attr-defined]
        spec = importlib.util.spec_from_file_location("hs_options_it_main", ROOT / "api/main.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"database": database, "auth": self.auth,
                                     "hs_options_it_main": module}):
            spec.loader.exec_module(module)
        self.app = module

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM presentations WHERE product_id = ANY(%s::uuid[])",
                    ([self.product_with_presentation, self.percent_product],),
                )
                cur.execute(
                    "DELETE FROM products WHERE id = ANY(%s::uuid[])",
                    ([self.product_with_presentation, self.product_without_presentation,
                      self.merged_product, self.survivor, self.percent_product],),
                )
        self.conn.close()

    def _seed(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (id, name, base_unit) VALUES (%s, %s, 'ML'), "
                    "(%s, %s, 'G'), (%s, %s, 'G'), (%s, %s, 'G'), (%s, %s, 'UN')",
                    (
                        self.product_with_presentation, self.name,
                        self.product_without_presentation, f"SEM APRESENTACAO {self.token}",
                        self.merged_product, f"FUNDIDO {self.token}",
                        self.survivor, f"SOBREVIVENTE {self.token}",
                        self.percent_product, f"CEM 100% {self.token}",
                    ),
                )
                cur.execute(
                    "UPDATE products SET merged_into = %s, merged_at = now() WHERE id = %s",
                    (self.survivor, self.merged_product),
                )
                cur.execute(
                    "INSERT INTO presentations (id, product_id, factor_base, content_kind, "
                    "content_quantity, content_unit) VALUES (%s, %s, 1000, 'FIXED', 1000, 'ML'), "
                    "(%s, %s, 1, 'UNKNOWN', NULL, NULL), "
                    "(%s, %s, 1, 'UNKNOWN', NULL, NULL)",
                    (
                        str(uuid.uuid4()), self.product_with_presentation,
                        str(uuid.uuid4()), self.merged_product,
                        str(uuid.uuid4()), self.percent_product,
                    ),
                )

    def test_only_products_with_a_presentation_are_offered(self):
        self._seed()
        status, body = request(self.app, "/catalog/options", query_string=f"q={self.token}".encode())
        self.assertEqual(status, 200, body)
        names = [option["product_name"] for option in body["options"]]
        self.assertIn(self.name, names)
        self.assertNotIn(f"SEM APRESENTACAO {self.token}", names,
                         "produto sem apresentação não pode virar opção: o PATCH recusaria")
        for option in body["options"]:
            self.assertTrue(option["product_id"])
            self.assertTrue(option["presentation_id"])

    def test_a_merged_product_is_not_offerable(self):
        self._seed()
        status, body = request(self.app, "/catalog/options", query_string=f"q={self.token}".encode())
        self.assertEqual(status, 200, body)
        names = [option["product_name"] for option in body["options"]]
        self.assertNotIn(f"FUNDIDO {self.token}", names)

    def test_the_percent_sign_is_matched_literally(self):
        self._seed()
        status, body = request(self.app, "/catalog/options",
                               query_string=f"q=100%25".encode())
        self.assertEqual(status, 200, body)
        for option in body["options"]:
            self.assertIn("%", option["product_name"],
                          "o curinga do ILIKE não pode casar qualquer coisa")

    def test_the_term_is_normalised_before_the_query(self):
        """O termo passa por `normalize_name`: "500G" vira "500 g" no padrão."""
        capturado = {}

        class _Cur:
            def execute(self, sql, params=None):
                capturado["sql"] = sql
                capturado["params"] = params

            def fetchall(self):
                return []

            def fetchone(self):
                return {"matched": 0}

            def close(self):
                pass

        class _Conn:
            def cursor(self, **_kwargs):
                return _Cur()

            def close(self):
                pass

        with patch.object(self.app, "get_connection", lambda user_id=None: _Conn(), create=True):
            status, _ = request(self.app, "/catalog/options", query_string=b"q=500G")
        self.assertEqual(status, 200)
        self.assertEqual(capturado["params"]["q_patterns"], ["%500 g%"],
                         "sem sinônimo carregado, o padrão é um só")
        self.assertIn("coalesce(p.brand, '') ILIKE", capturado["sql"],
                      "a busca tem de casar também pela marca")

    def test_brand_is_searchable_and_case_insensitive(self):
        produto = str(uuid.uuid4())
        marca = f"MARCATESTE{self.token}"
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (id, name, brand, base_unit) "
                    "VALUES (%s, %s, %s, 'G')",
                    (produto, f"item sem marca no nome {self.token.lower()}", marca.lower()),
                )
                cur.execute(
                    "INSERT INTO presentations (product_id, factor_base, content_kind, "
                    "  content_quantity, content_unit, sale_unit_recognized) "
                    "VALUES (%s, 500, 'FIXED', 500, 'G', 'UN')",
                    (produto,),
                )
        try:
            status, body = request(self.app, "/catalog/options",
                                   query_string=f"q={marca}".encode())
            self.assertEqual(status, 200, body)
            self.assertIn(produto, [o["product_id"] for o in body["options"]])
        finally:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM presentations WHERE product_id = %s", (produto,))
                    cur.execute("DELETE FROM products WHERE id = %s", (produto,))

    def test_the_label_reads_the_declared_content(self):
        self._seed()
        status, body = request(self.app, "/catalog/options", query_string=f"q={self.token}".encode())
        self.assertEqual(status, 200, body)
        labels = {option["product_name"]: option["presentation_label"] for option in body["options"]}
        self.assertEqual(labels[self.name], "1000 ML")


if __name__ == "__main__":
    unittest.main()

"""Prova de existencia e de recorte das duas rotas cruas de `price_refs`.

Camada 1 (ASGI, banco stubado) do backfill pedido pelo card M-02 da fila noturna.

O que cada bloco prova:

* `GET /price_refs` e `GET /price_refs/product/{product_id}` estão no OpenAPI e
  exigem token — se alguém remover a rota, o teste falha por 404, não por
  asserção de string;
* as duas rotas filtram por `user_id` **na consulta** (não depois de ler);
* a paginação é keyset: `limit + 1` linhas pedidas, `has_more` e
  `next_cursor` derivados da última linha da página;
* cursor malformado e UUID inválido respondem 422 **antes** de abrir conexão.

Não cobre semântica de janela: esta rota não tem janela (é a leitura legada, sem
recorte de lojas). O contrato da comparação é `/products/{id}/prices`, provado em
`tests/test_api_product_prices.py`.
"""
import asyncio
import importlib.util
import json
import os
import types
import unittest
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}
USER_ID = "6f6f6f6f-0000-4000-8000-000000000001"
OTHER_ID = "6f6f6f6f-0000-4000-8000-000000000002"
PRODUCT_ID = "6f606060-0000-4000-8000-000000000001"
STORE_ID = "6f616161-0000-4000-8000-000000000001"


def load_auth(overrides=None):
    settings = dict(SETTINGS)
    for chave, valor in (overrides or {}).items():
        settings[chave] = valor
    spec = importlib.util.spec_from_file_location("hs_refs_auth", ROOT / "api/auth.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, settings, clear=True):
        spec.loader.exec_module(module)
    return module


def load_app(auth):
    database = types.ModuleType("database")

    def proibido(*_a, **_k):
        raise AssertionError("a rota abriu conexão antes de recusar o pedido")

    setattr(database, "get_connection", proibido)
    setattr(database, "get_admin_connection", proibido)
    spec = importlib.util.spec_from_file_location("hs_refs_main", ROOT / "api/main.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict("sys.modules", {"database": database, "auth": auth, "hs_refs_main": module}):
        spec.loader.exec_module(module)
    return module


class FakeCursor:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.calls = []
        self.closed = False
        self._fetch = self.rows

    def execute(self, query, params=None):
        self.calls.append((query, params))

    def fetchall(self):
        return self._fetch

    def fetchone(self):
        return self._fetch[0] if self._fetch else None

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, rows=None):
        self.cur = FakeCursor(rows)
        self.closed = False

    def cursor(self, **_kwargs):  # tuple_cursor passa cursor_factory
        return self.cur

    def close(self):
        self.closed = True


def request(app, method, path, body=None, token=None):
    path_only, _, query = path.partition("?")
    payload = json.dumps(body).encode() if body is not None else b""
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "scheme": "http", "path": path_only,
        "raw_path": path_only.encode(), "query_string": query.encode(),
        "root_path": "", "headers": headers, "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    messages = []

    async def invoke():
        enviado = False

        async def receive():
            nonlocal enviado
            if not enviado:
                enviado = True
                return {"type": "http.request", "body": payload, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        await app(scope, receive, send)

    asyncio.run(invoke())
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, json.loads(content) if content else None


def linha(ref_date, ref_id=None):
    return {
        "id": ref_id or str(uuid.uuid4()),
        "user_id": USER_ID,
        "product_id": PRODUCT_ID,
        "store_id": STORE_ID,
        "ref_date": ref_date,
        "base_price": 9.99,
        "base_unit": "UN",
        "updated_at": datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc),
        "price_change_pct": -3.5,
    }


class PriceRefRouteExistenceTests(unittest.TestCase):
    def setUp(self):
        self.auth = load_auth()
        self.main = load_app(self.auth)

    def test_both_routes_are_published_with_security(self):
        paths = self.main.app.openapi()["paths"]
        for rota in ("/price_refs", "/price_refs/product/{product_id}"):
            with self.subTest(rota=rota):
                self.assertIn(rota, paths)
                self.assertIn("get", paths[rota])
                self.assertTrue(paths[rota]["get"].get("security"))

    def test_both_routes_reject_anonymous_before_database(self):
        for rota in ("/price_refs", "/price_refs/product/" + PRODUCT_ID):
            with self.subTest(rota=rota):
                status, _ = request(self.main.app, "GET", rota)
                self.assertEqual(status, 401)


class ListPriceRefsTests(unittest.TestCase):
    def setUp(self):
        self.auth = load_auth()
        self.main = load_app(self.auth)
        self.token = self.auth.create_access_token(USER_ID)

    def test_page_asks_one_extra_row_and_reports_has_more(self):
        conn = FakeConnection([linha(date(2026, 12, 3)), linha(date(2026, 12, 2)),
                               linha(date(2026, 12, 1))])
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "GET", "/price_refs?limit=2", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["data"]), 2)
        self.assertTrue(body["has_more"])
        self.assertTrue(body["next_cursor"].startswith("2026-12-02,"))
        query, params = conn.cur.calls[-1]
        self.assertIn("WHERE user_id = %s", query)
        self.assertEqual(params, (USER_ID, 3))
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_last_page_has_no_cursor(self):
        conn = FakeConnection([linha(date(2026, 12, 3))])
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "GET", "/price_refs?limit=2", token=self.token)
        self.assertEqual(status, 200)
        self.assertFalse(body["has_more"])
        self.assertIsNone(body["next_cursor"])

    def test_cursor_turns_into_keyset_predicate_scoped_by_user(self):
        conn = FakeConnection([linha(date(2026, 11, 1))])
        cursor = "2026-12-02," + str(uuid.uuid4())
        with patch.object(self.main, "get_connection", return_value=conn):
            status, _ = request(self.main.app, "GET", "/price_refs?cursor=" + cursor, token=self.token)
        self.assertEqual(status, 200)
        query, params = conn.cur.calls[-1]
        self.assertIn("(ref_date, id) < (%s, %s)", query)
        self.assertEqual(params[0], USER_ID)
        self.assertEqual(params[1], date(2026, 12, 2))
        self.assertEqual(str(params[2]), cursor.split(",")[1])

    def test_malformed_cursor_is_422_without_touching_database(self):
        status, body = request(self.main.app, "GET", "/price_refs?cursor=lixo", token=self.token)
        self.assertEqual(status, 422)
        self.assertIn("Cursor", body["detail"])

    def test_limit_bounds_are_validated_before_database(self):
        for limite in ("0", "201"):
            with self.subTest(limit=limite):
                status, _ = request(self.main.app, "GET", "/price_refs?limit=" + limite,
                                    token=self.token)
                self.assertEqual(status, 422)


class ProductPriceRefsTests(unittest.TestCase):
    def setUp(self):
        self.auth = load_auth()
        self.main = load_app(self.auth)
        self.token = self.auth.create_access_token(USER_ID)

    def test_reads_every_reference_of_the_product_for_the_titular(self):
        conn = FakeConnection([linha(date(2026, 12, 3), "6f626262-0000-4000-8000-000000000001"),
                               linha(date(2026, 12, 1), "6f626262-0000-4000-8000-000000000002")])
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "GET",
                                   "/price_refs/product/" + PRODUCT_ID, token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["data"]), 2)
        self.assertFalse(body["has_more"])
        query, params = conn.cur.calls[-1]
        self.assertIn("product_id = %s AND user_id = %s", query)
        self.assertEqual(params, (PRODUCT_ID, USER_ID))
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_invalid_uuid_is_422_and_closes_the_connection(self):
        conn = FakeConnection()
        with patch.object(conn.cur, "execute",
                          side_effect=psycopg2.errors.InvalidTextRepresentation()), \
                patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "GET", "/price_refs/product/nao-e-uuid",
                                   token=self.token)
        self.assertEqual(status, 422)
        self.assertIn("UUID", body["detail"])
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_the_other_titular_never_appears(self):
        """O recorte é do titular: o `user_id` do token vai como parâmetro do SQL."""
        conn = FakeConnection([])
        outro = self.auth.create_access_token(OTHER_ID)
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "GET",
                                   "/price_refs/product/" + PRODUCT_ID, token=outro)
        self.assertEqual(status, 200)
        self.assertEqual(body["data"], [])
        _, params = conn.cur.calls[-1]
        self.assertEqual(params, (PRODUCT_ID, OTHER_ID))
        self.assertNotIn(USER_ID, params)


if __name__ == "__main__":
    unittest.main()

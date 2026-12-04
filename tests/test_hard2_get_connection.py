"""Teste RED: verifica que rotas autenticadas passam user_id para get_connection.

Este teste falha ANTES da correção (database.py não aceita user_id) e passa
DEPOIS. É o registro de RED exigido pelo card.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch, call

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}
USER_ID = "00000000-0000-4000-8000-000000000001"
RECEIPT_ID = "00000000-0000-4000-8000-000000000003"


def load_auth():
    spec = importlib.util.spec_from_file_location("hs_red_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, SETTINGS, clear=True):
        spec.loader.exec_module(module)
    return module


class FakeCursor:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class FakeConnection:
    def __init__(self):
        self.cur = FakeCursor()
        self.closed = False

    def cursor(self, **_kwargs):  # tuple_cursor passa cursor_factory
        return self.cur

    def close(self):
        self.closed = True


def load_app():
    auth = load_auth()
    database = types.ModuleType("database")
    database.get_connection = lambda user_id=None: FakeConnection()  # type: ignore[attr-defined]
    spec = importlib.util.spec_from_file_location("hs_red_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"database": database, "auth": auth, "hs_red_main": module}):
        spec.loader.exec_module(module)
    return module, auth


def request(module, method, path, token=None):
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
        "query_string": b"", "root_path": "", "headers": headers,
        "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
    }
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
    return status, (json.loads(content) if content else None)


class GetConnectionUserIdTests(unittest.TestCase):
    """Verifica que rotas autenticadas passam user_id do JWT para get_connection."""

    def test_list_users_passes_user_id_to_get_connection(self):
        app, auth = load_app()
        token = auth.create_access_token(USER_ID)

        with patch.object(app, "get_connection", return_value=FakeConnection()) as mock_conn:
            status, _ = request(app, "GET", "/users", token=token)
            self.assertEqual(status, 200)
            mock_conn.assert_called_once_with(USER_ID)

    def test_list_price_refs_passes_user_id_to_get_connection(self):
        app, auth = load_app()
        token = auth.create_access_token(USER_ID)

        with patch.object(app, "get_connection", return_value=FakeConnection()) as mock_conn:
            status, _ = request(app, "GET", "/price_refs", token=token)
            self.assertEqual(status, 200)
            mock_conn.assert_called_once_with(USER_ID)

    def test_list_staging_receipts_passes_user_id_to_get_connection(self):
        app, auth = load_app()
        token = auth.create_access_token(USER_ID)

        with patch.object(app, "get_connection", return_value=FakeConnection()) as mock_conn:
            status, _ = request(app, "GET", "/staging/receipts", token=token)
            self.assertEqual(status, 200)
            mock_conn.assert_called_once_with(USER_ID)

    def test_list_staging_lines_passes_user_id_to_get_connection(self):
        app, auth = load_app()
        token = auth.create_access_token(USER_ID)

        conn = FakeConnection()
        conn.cur.fetchone = lambda: {"id": RECEIPT_ID, "user_id": USER_ID}
        with patch.object(app, "get_connection", return_value=conn) as mock_conn:
            status, _ = request(app, "GET", f"/staging/receipts/{RECEIPT_ID}/lines", token=token)
            self.assertEqual(status, 200)
            mock_conn.assert_called_once_with(USER_ID)

    def test_catalog_routes_do_not_pass_user_id_to_get_connection(self):
        """Rotas públicas de catálogo não têm JWT; get_connection deve ser chamado sem user_id."""
        app, _ = load_app()

        with patch.object(app, "get_connection", return_value=FakeConnection()) as mock_conn:
            status, _ = request(app, "GET", "/products")
            self.assertEqual(status, 200)
            mock_conn.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
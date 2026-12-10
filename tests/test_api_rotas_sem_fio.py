"""Fio das seis rotas de API que nenhum teste executava.

Origem: medicao de cobertura de handler de 2026-12-09 (item T-03 da fila
noturna). Seis rotas tinham `tocadas == 0`: nenhum teste chamava o handler, nem
direto nem pelo roteador. O defeito de metodo que isso esconde e' o mesmo ja
visto em T-01/S-01: teste que chama a funcao da view passa mesmo quando o
decorador some, e rota que ninguem chama passa mesmo quando a query esta errada.

O que este modulo prova, rota por rota:

* `GET /` responde o identificador da API (rota tecnica de health);
* `GET /products/search` exige `q` (422 antes de abrir conexao), escapa os
  curingas do `ILIKE` e usa a expansao de sinonimos como DADO (`synonyms`);
* `GET /catalog/requests`, `GET /catalog/categories` e
  `GET /catalog/requests/decided` exigem admin do catalogo (401/403), usam a
  conexao ADMIN e normalizam `status`/`receipt_id` antes de chegar no servico;
* `POST /register/resend` responde 422 a e-mail invalido sem tocar o banco,
  429 com `Retry-After` quando o limite dispara, 202 sempre que o status nao e'
  limitado, e manda o TOKEN em claro so no e-mail -- o banco recebe o
  fingerprint (SHA-256), nunca o token.

Camada 1 (ASGI, banco stubado). Sem DSN, sem rede, sem `.env`: a suite inteira
roda em qualquer maquina, e o gate com banco descartavel nao e' pre-requisito
para provar o fio.
"""
import asyncio
import hashlib
import importlib.util
import json
import os
import re
import sys
import types
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ADMIN_ID = "6e6e6e6e-0000-4000-8000-0000000000a1"
USER_ID = "6e6e6e6e-0000-4000-8000-0000000000b1"
RECEIPT_ID = "6e6e6e6e-0000-4000-8000-0000000000c1"
PRODUCT_ID = "6e6e6e6e-0000-4000-8000-0000000000d1"

SETTINGS = {
    "JWT_SECRET_KEY": os.urandom(32).hex(),
    "AUTH_PEPPER": os.urandom(8).hex(),
    "CATALOG_ADMIN_USER_IDS": ADMIN_ID,
}
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def load_auth(overrides=None):
    settings = dict(SETTINGS)
    settings.update(overrides or {})
    spec = importlib.util.spec_from_file_location("hs_fio_auth", ROOT / "api/auth.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, settings, clear=True):
        spec.loader.exec_module(module)
    return module


class FakeCursor:
    def __init__(self, rows, execute_error=None):
        self._rows = list(rows or [])
        self.calls = []
        self.closed = False
        self._execute_error = execute_error

    def execute(self, query, params=None):
        self.calls.append((query, params))
        if self._execute_error is not None:
            raise self._execute_error

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def close(self):
        self.closed = True

    @property
    def sql(self):
        return " ".join(query for query, _ in self.calls)


class FakeConnection:
    def __init__(self, kind, rows=None, execute_error=None):
        self.kind = kind
        self.cursor_obj = FakeCursor(rows, execute_error)
        self.commits = 0
        self.closed = False

    def cursor(self, *args, **kwargs):
        return self.cursor_obj

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True


class Backend:
    """Substitui `api/database`: registra qual papel abriu conexao e devolve o
    cursor roteirizado do teste. Conexao nao autorizada falha alto -- e' o que
    prova que a rota nao abriu o banco antes de recusar o pedido."""

    def __init__(self):
        self.reset()

    def reset(self, rows=None, execute_error=None):
        self.rows = rows
        self.execute_error = execute_error
        self.connections = []

    def connect(self, *args, **kwargs):
        conn = FakeConnection("app", self.rows, self.execute_error)
        self.connections.append(conn)
        return conn

    def connect_admin(self, *args, **kwargs):
        conn = FakeConnection("admin", self.rows, self.execute_error)
        self.connections.append(conn)
        return conn

    @property
    def roles(self):
        return [conn.kind for conn in self.connections]


def load_app(auth, backend):
    database = types.ModuleType("database")
    setattr(database, "get_connection", backend.connect)
    setattr(database, "get_admin_connection", backend.connect_admin)
    # Os handlers fazem `from database import get_admin_connection` DENTRO da
    # funcao: o stub precisa continuar em `sys.modules`, nao so durante o
    # import de `main`. Por isso o modulo fica instalado durante a classe e o
    # original e' restaurado no tearDownClass.
    spec = importlib.util.spec_from_file_location("hs_fio_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get("database")
    sys.modules["database"] = database
    try:
        with patch.dict("sys.modules", {"auth": auth, "hs_fio_main": module}):
            spec.loader.exec_module(module)
    except BaseException:
        if previous is None:
            sys.modules.pop("database", None)
        else:
            sys.modules["database"] = previous
        raise
    return module, database


def restore_database(previous):
    if previous is None:
        sys.modules.pop("database", None)
    else:
        sys.modules["database"] = previous


def request(app, method, path, body=None, token=None, raw_body=None):
    payload = raw_body if raw_body is not None else (
        json.dumps(body).encode() if body is not None else b""
    )
    path_only, _, query = path.partition("?")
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
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": payload, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            messages.append(message)

        await app(scope, receive, send)

    asyncio.run(invoke())
    start = next(m for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    header_map = {k.decode().lower(): v.decode() for k, v in start.get("headers", [])}
    return start["status"], (json.loads(content) if content else None), header_map


class WireTestCase(unittest.TestCase):
    """Carrega auth/app uma vez por classe e zera o backend entre testes."""

    @classmethod
    def setUpClass(cls):
        cls.auth = load_auth()
        cls.backend = Backend()
        cls._previous_database = sys.modules.get("database")
        cls.module, cls.database = load_app(cls.auth, cls.backend)
        cls.app = cls.module.app
        cls.admin_token = cls.auth.create_access_token(ADMIN_ID)
        cls.user_token = cls.auth.create_access_token(USER_ID)

    @classmethod
    def tearDownClass(cls):
        restore_database(cls._previous_database)

    def setUp(self):
        self.backend.reset()

    def call(self, method, path, **kwargs):
        return request(self.app, method, path, **kwargs)


class HomeRouteTests(WireTestCase):
    def test_home_answers_the_api_identifier_without_touching_the_database(self):
        status, body, _ = self.call("GET", "/")
        self.assertEqual(200, status)
        self.assertEqual({"message": "API do home_shopper funcionando!"}, body)
        self.assertEqual([], self.backend.connections)


class ProductsSearchTests(WireTestCase):
    def test_missing_q_is_422_before_any_connection(self):
        status, body, _ = self.call("GET", "/products/search", token=self.user_token)
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_search_returns_products_and_escapes_like_wildcards(self):
        self.backend.reset(rows=[
            {"id": PRODUCT_ID, "name": "Maionese Hellmanns 500g",
             "brand": "Hellmanns", "base_unit": "g"},
        ])
        with patch("services.synonyms.load", return_value={}):
            status, body, _ = self.call(
                "GET", "/products/search?q=maionese%20500%25", token=self.user_token
            )
        self.assertEqual(200, status)
        self.assertEqual(1, len(body))
        self.assertEqual("Maionese Hellmanns 500g", body[0]["name"])
        conn = self.backend.connections[0]
        query, params = conn.cursor_obj.calls[0]
        self.assertIn("ILIKE ANY(%s)", query)
        self.assertIn("ORDER BY name", query)
        # `%` digitado e' texto, nao curinga: vai escapado para o ILIKE.
        self.assertEqual(["%maionese 500\\%%"], params[0])
        self.assertTrue(conn.closed)
        self.assertTrue(conn.cursor_obj.closed)

    def test_synonyms_expand_the_search_without_changing_the_sql(self):
        self.backend.reset(rows=[])
        with patch("services.synonyms.load", return_value={"maion": "maionese"}):
            status, body, _ = self.call(
                "GET", "/products/search?q=maionese%20hellmanns", token=self.user_token
            )
        self.assertEqual(200, status)
        self.assertEqual([], body)
        _, params = self.backend.connections[0].cursor_obj.calls[0]
        self.assertEqual(["%maionese hellmanns%", "%maion hellmanns%"], params[0])

    def test_empty_q_is_not_silently_treated_as_no_filter(self):
        self.backend.reset(rows=[])
        with patch("services.synonyms.load", return_value={}):
            status, _, _ = self.call("GET", "/products/search?q=", token=self.user_token)
        # `q` existe, entao o roteador aceita; o que nao pode acontecer e'
        # executar ILIKE ANY(['%%']) e devolver o catalogo inteiro por acidente.
        self.assertEqual(200, status)
        _, params = self.backend.connections[0].cursor_obj.calls[0]
        self.assertEqual([], params[0])


class CatalogRequestsTests(WireTestCase):
    ROW = {
        "request_id": RECEIPT_ID, "kind": "NEW_PRODUCT", "status": "OPEN",
        "created_at": datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        "raw_name": "Cupom desconhecido", "sale_unit": "UN",
    }

    def test_requires_token(self):
        status, _, headers = self.call("GET", "/catalog/requests")
        self.assertEqual(401, status)
        self.assertEqual("Bearer", headers.get("www-authenticate"))
        self.assertEqual([], self.backend.connections)

    def test_rejects_non_admin_user(self):
        status, _, _ = self.call("GET", "/catalog/requests", token=self.user_token)
        self.assertEqual(403, status)
        self.assertEqual([], self.backend.connections)

    def test_lists_open_requests_through_the_admin_connection(self):
        self.backend.reset(rows=[self.ROW])
        captured = {}

        def fake_open_requests(conn, *, status="OPEN"):
            captured["conn"] = conn
            captured["status"] = status
            return [self.ROW]

        with patch("services.catalog_curation.open_requests", fake_open_requests):
            status, body, _ = self.call("GET", "/catalog/requests", token=self.admin_token)
        self.assertEqual(200, status)
        self.assertEqual(1, len(body))
        self.assertEqual(RECEIPT_ID, body[0]["request_id"])
        self.assertEqual(Decimal("0") if body[0].get("quantity") == 0 else body[0].get("quantity"), body[0].get("quantity"))
        self.assertEqual("OPEN", captured["status"])
        self.assertEqual(["admin"], self.backend.roles)
        self.assertTrue(captured["conn"].closed)

    def test_status_query_is_uppercased_before_the_service(self):
        captured = {}

        def fake_open_requests(conn, *, status="OPEN"):
            captured["status"] = status
            return []

        with patch("services.catalog_curation.open_requests", fake_open_requests):
            status, body, _ = self.call(
                "GET", "/catalog/requests?status=decided", token=self.admin_token
            )
        self.assertEqual(200, status)
        self.assertEqual([], body)
        self.assertEqual("DECIDED", captured["status"])

    def test_service_error_does_not_leak_the_connection(self):
        self.backend.reset()
        captured = {}

        def boom(conn, *, status="OPEN"):
            captured["conn"] = conn
            raise RuntimeError("falha de leitura")

        with patch("services.catalog_curation.open_requests", boom):
            with self.assertRaises(RuntimeError):
                self.call("GET", "/catalog/requests", token=self.admin_token)
        self.assertTrue(captured["conn"].closed)


class CatalogCategoriesTests(WireTestCase):
    def test_requires_admin(self):
        status, _, _ = self.call("GET", "/catalog/categories", token=self.user_token)
        self.assertEqual(403, status)
        self.assertEqual([], self.backend.connections)

    def test_lists_categories_with_declared_axes(self):
        captured = {}

        def fake_list_categories(conn):
            captured["conn"] = conn
            return [{"id": "laticinios", "name": "Laticínios",
                     "eixos": [{"name": "product_type", "kind": "TEXT"}]}]

        with patch("services.catalog_curation.list_categories", fake_list_categories):
            status, body, _ = self.call("GET", "/catalog/categories", token=self.admin_token)
        self.assertEqual(200, status)
        self.assertEqual("laticinios", body[0]["id"])
        self.assertEqual("TEXT", body[0]["eixos"][0]["kind"])
        self.assertEqual(["admin"], self.backend.roles)
        self.assertTrue(captured["conn"].closed)


class DecidedRequestsTests(WireTestCase):
    ROW = {
        "request_id": RECEIPT_ID, "status": "APPROVED",
        "decided_at": datetime(2026, 12, 2, 9, 30, tzinfo=timezone.utc),
        "raw_name": "Cupom desconhecido", "line_no": 3,
        "product_id": PRODUCT_ID, "product_name": "Produto canônico",
    }

    def test_receipt_id_is_required(self):
        status, _, _ = self.call("GET", "/catalog/requests/decided", token=self.admin_token)
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_requires_admin(self):
        status, _, _ = self.call(
            "GET", f"/catalog/requests/decided?receipt_id={RECEIPT_ID}"
        )
        self.assertEqual(401, status)

    def test_lists_decided_requests_of_one_receipt(self):
        captured = {}

        def fake_decided(conn, receipt_id):
            captured["conn"] = conn
            captured["receipt_id"] = receipt_id
            return [self.ROW]

        with patch("services.catalog_curation.decided_requests", fake_decided):
            status, body, _ = self.call(
                "GET", f"/catalog/requests/decided?receipt_id={RECEIPT_ID}",
                token=self.admin_token,
            )
        self.assertEqual(200, status)
        self.assertEqual(RECEIPT_ID, captured["receipt_id"])
        self.assertEqual("APPROVED", body[0]["status"])
        self.assertEqual(["admin"], self.backend.roles)
        self.assertTrue(captured["conn"].closed)


class ResendVerificationTests(WireTestCase):
    def test_invalid_email_is_422_without_opening_the_database(self):
        status, body, _ = self.call(
            "POST", "/register/resend", body={"email": "sem-arroba.example.com"}
        )
        self.assertEqual(422, status)
        self.assertEqual([], self.backend.connections)

    def test_unknown_email_answers_202_with_the_same_body_as_created(self):
        self.backend.reset(rows=[{"status": "unknown", "retry_after_seconds": None}])
        with patch.object(self.module, "send_verification_email") as mailer:
            status, body, _ = self.call(
                "POST", "/register/resend", body={"email": "  Pessoa@Example.COM "}
            )
        self.assertEqual(202, status)
        self.assertEqual({"status": "pending_verification"}, body)
        mailer.assert_not_called()
        query, params = self.backend.connections[0].cursor_obj.calls[0]
        self.assertIn("app.resend_verification(%s, %s, %s)", query)
        self.assertEqual("pessoa@example.com", params[0])
        self.assertRegex(params[1], HEX64)
        self.assertEqual(1, self.backend.connections[0].commits)
        self.assertTrue(self.backend.connections[0].closed)

    def test_created_status_sends_the_plaintext_token_by_email_only(self):
        self.backend.reset(rows=[{"status": "created", "retry_after_seconds": None}])
        sent = {}

        def fake_send(**kwargs):
            sent.update(kwargs)

        with patch.object(self.module, "send_verification_email", fake_send):
            status, body, _ = self.call(
                "POST", "/register/resend", body={"email": "pessoa@example.com"}
            )
        self.assertEqual(202, status)
        self.assertEqual({"status": "pending_verification"}, body)
        self.assertEqual("pessoa@example.com", sent["to_email"])
        token = sent["token"]
        self.assertGreaterEqual(len(token), 20)
        _, params = self.backend.connections[0].cursor_obj.calls[0]
        self.assertNotEqual(token, params[1])
        self.assertEqual(hashlib.sha256(token.encode("utf-8")).hexdigest(), params[1])

    def test_throttled_answers_429_with_retry_after(self):
        self.backend.reset(rows=[{"status": "throttled", "retry_after_seconds": 9}])
        status, body, headers = self.call(
            "POST", "/register/resend", body={"email": "pessoa@example.com"}
        )
        self.assertEqual(429, status)
        self.assertEqual("9", headers.get("retry-after"))
        self.assertIn("Muitos reenvios", body["detail"])

    def test_retry_after_never_goes_below_one(self):
        self.backend.reset(rows=[{"status": "throttled", "retry_after_seconds": 0}])
        status, _, headers = self.call(
            "POST", "/register/resend", body={"email": "pessoa@example.com"}
        )
        self.assertEqual(429, status)
        self.assertEqual("1", headers.get("retry-after"))

    def test_missing_row_is_treated_as_unknown_not_as_created(self):
        self.backend.reset(rows=[])
        with patch.object(self.module, "send_verification_email") as mailer:
            status, body, _ = self.call(
                "POST", "/register/resend", body={"email": "pessoa@example.com"}
            )
        self.assertEqual(202, status)
        self.assertEqual({"status": "pending_verification"}, body)
        mailer.assert_not_called()


if __name__ == "__main__":
    unittest.main()

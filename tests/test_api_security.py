"""API security regressions using synthetic settings and a database stub.

HTTP calls exercise the ASGI application directly; no extra HTTP client dependency,
private .env, server socket or database is needed.
"""
import asyncio
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
import types
import unittest
from unittest.mock import patch

import bcrypt

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {
    "JWT_SECRET_KEY": os.urandom(32).hex(),
    "AUTH_PEPPER": os.urandom(8).hex(),
}
USER_ID = "00000000-0000-4000-8000-000000000001"
OTHER_ID = "00000000-0000-4000-8000-000000000002"
PRODUCT_ID = "00000000-0000-4000-8000-000000000003"


def load_auth(overrides=None):
    settings = dict(SETTINGS)
    for key, value in (overrides or {}).items():
        if value is None:
            settings.pop(key, None)
        else:
            settings[key] = value
    spec = importlib.util.spec_from_file_location("hs_test_auth", ROOT / "api/auth.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, settings, clear=True):
        spec.loader.exec_module(module)
    return module


def load_app(auth):
    database = types.ModuleType("database")

    def forbidden_connection():
        raise AssertionError("Database access must be stubbed by the test")

    setattr(database, "get_connection", forbidden_connection)
    spec = importlib.util.spec_from_file_location("hs_test_main", ROOT / "api/main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict("sys.modules", {"database": database, "auth": auth, "hs_test_main": module}):
        spec.loader.exec_module(module)
    return module


def request(app, method, path, body=None, token=None, raw_body=None, root_path=""):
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
        "raw_path": path_only.encode(), "query_string": query, "root_path": root_path,
        "headers": headers, "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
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
    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    content = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return status, json.loads(content) if content else None


class PasswordHashTests(unittest.TestCase):
    def test_short_and_unicode_passwords_hash_and_verify(self):
        auth = load_auth()
        for password in ("x", "short-test", "senha-curta-á"):
            with self.subTest(case_length=len(password)):
                try:
                    hashed = auth.hash_password(password)
                    valid = auth.verify_password(password, hashed)
                except ValueError:
                    self.fail("Password backend rejected a valid short synthetic password")
                self.assertTrue(hashed.startswith("$2b$"))
                self.assertTrue(valid)
                self.assertFalse(auth.verify_password(password + "different", hashed))

    def test_password_limit_counts_utf8_bytes_including_pepper(self):
        auth = load_auth()
        budget = 72 - len(auth.PEPPER.encode("utf-8"))
        boundary = "x" * budget
        stored = auth.hash_password(boundary)
        self.assertTrue(auth.verify_password(boundary, stored))
        for password in (boundary + "x", "á" * budget):
            with self.subTest(byte_length=len(password.encode("utf-8"))):
                with self.assertRaises(ValueError):
                    auth.hash_password(password)
                self.assertFalse(auth.verify_password(password, stored))

    def test_empty_password_is_not_hashed_or_accepted(self):
        auth = load_auth()
        with self.assertRaises(ValueError):
            auth.hash_password("")
        self.assertFalse(auth.verify_password("", "not-a-hash"))

    def test_non_ascii_or_missing_stored_hash_is_rejected(self):
        auth = load_auth()
        for stored in ("inválido", None):
            self.assertFalse(auth.verify_password("synthetic", stored))

    def test_same_password_has_independent_salts(self):
        auth = load_auth()
        try:
            first = auth.hash_password("synthetic-password")
            second = auth.hash_password("synthetic-password")
        except ValueError:
            self.fail("Password backend failed while generating independent salts")
        self.assertTrue(first != second)

    def test_existing_bcrypt_hashes_remain_compatible(self):
        auth = load_auth()
        for prefix in (b"2a", b"2b"):
            with self.subTest(prefix=prefix.decode()):
                encoded = ("legacy-synthetic" + SETTINGS["AUTH_PEPPER"]).encode()
                legacy = bcrypt.hashpw(encoded, bcrypt.gensalt(rounds=12, prefix=prefix)).decode()
                try:
                    accepted = auth.verify_password("legacy-synthetic", legacy)
                except ValueError:
                    self.fail("Password backend rejected a compatible bcrypt hash")
                self.assertTrue(accepted)

    def test_malformed_stored_hash_is_rejected_without_exception(self):
        auth = load_auth()
        try:
            accepted = auth.verify_password("synthetic", "not-a-password-hash")
        except ValueError:
            self.fail("Malformed stored hash escaped password verification")
        self.assertFalse(accepted)


class AuthenticationConfigurationTests(unittest.TestCase):
    def test_missing_empty_or_whitespace_settings_abort_import(self):
        for key in ("JWT_SECRET_KEY", "AUTH_PEPPER"):
            for value in (None, "", "   "):
                with self.subTest(variable=key, state="absent" if value is None else "blank"):
                    with self.assertRaises(RuntimeError):
                        load_auth({key: value})

    def test_short_signing_key_is_rejected(self):
        with self.assertRaises(RuntimeError):
            load_auth({"JWT_SECRET_KEY": os.urandom(8).hex()})

    def test_pepper_must_leave_room_for_password_bytes(self):
        with self.assertRaises(RuntimeError):
            load_auth({"AUTH_PEPPER": os.urandom(36).hex()})

    def test_config_errors_do_not_include_supplied_values(self):
        value = os.urandom(8).hex()
        with self.assertRaises(RuntimeError) as raised:
            load_auth({"JWT_SECRET_KEY": value})
        self.assertNotIn(value, str(raised.exception))

    def test_configured_values_are_preserved_not_normalized(self):
        padded = " " + SETTINGS["AUTH_PEPPER"] + " "
        self.assertEqual(load_auth({"AUTH_PEPPER": padded}).PEPPER, padded)


class FakeCursor:
    def __init__(self):
        self.calls = []
        self.closed = False
        self.rowcount = 1
        self.row = {"id": PRODUCT_ID, "name": "synthetic-product", "brand": None, "base_unit": "UN"}
        self.users = [{"id": USER_ID, "email": "synthetic-owner@example.com"},
                      {"id": OTHER_ID, "email": "synthetic-other@example.com"}]

    def execute(self, query, params=None):
        if params is not None and not isinstance(params, (tuple, list, dict)):
            raise AssertionError("Database parameters must be a sequence or mapping, not a scalar")
        self.calls.append((query, params))

    def fetchone(self) -> dict | None:
        # A descoberta de catalogo (`GET /products`, G06) conta o conjunto
        # filtrado numa consulta propria quando a pagina vem vazia: o duble
        # responde a ela com o contador em vez da linha de produto.
        if self.calls and "AS matched" in self.calls[-1][0]:
            return {"matched": 0}
        return self.row

    def fetchall(self):
        query, params = self.calls[-1]
        if "FROM users" in query:
            return [row for row in self.users if not params or row["id"] == params[0]]
        return []

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self):
        self.cur = FakeCursor()
        self.closed = False
        self.commits = 0

    def cursor(self, **_kwargs):  # tuple_cursor passa cursor_factory
        return self.cur

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


class EndpointAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.auth = load_auth({"CATALOG_ADMIN_USER_IDS": USER_ID})
        self.main = load_app(self.auth)

    def test_mutations_and_user_listing_reject_anonymous_requests_before_database(self):
        # `POST /products`, `PUT`/`DELETE /products/{id}` e `GET /products/{id}`
        # saíram da API em 2026-12-04 (docs/api/2026-12-04-remocao-superficie-morta-produtos.md).
        # A superfície de escrita do catálogo que sobrou é a da curadoria e a da fusão:
        # é ela que precisa continuar fechada antes de qualquer conexão.
        endpoints = (
            ("POST", "/products/" + PRODUCT_ID + "/curation", {"nome": "synthetic"}),
            ("POST", "/products/" + PRODUCT_ID + "/merge", {"duplicate_ids": [PRODUCT_ID]}),
            ("GET", "/users", None),
        )
        for method, path, body in endpoints:
            with self.subTest(method=method, path=path):
                with patch.object(self.main, "get_connection", return_value=FakeConnection()) as connect:
                    status, _ = request(self.main.app, method, path, body)
                    self.assertIn(status, (401, 403))
                    connect.assert_not_called()

    def test_invalid_bearer_is_rejected_before_database(self):
        with patch.object(self.main, "get_connection", return_value=FakeConnection()) as connect:
            status, _ = request(self.main.app, "GET", "/users", token="invalid-synthetic-token")
            self.assertEqual(status, 401)
            connect.assert_not_called()

    def test_authenticated_nonadmin_cannot_mutate_catalog(self):
        token = self.auth.create_access_token(OTHER_ID)
        for method, path, body in (("POST", "/products/" + PRODUCT_ID + "/curation", {"nome": "synthetic"}),
                                   ("POST", "/products/" + PRODUCT_ID + "/merge",
                                    {"duplicate_ids": [PRODUCT_ID]})):
            with self.subTest(method=method, path=path):
                with patch.object(self.main, "get_connection", return_value=FakeConnection()) as connect:
                    status, _ = request(self.main.app, method, path, body, token=token)
                    self.assertEqual(status, 403)
                    connect.assert_not_called()

    def test_explicit_admin_reaches_the_catalog_curation_handler(self):
        """O admin do catálogo passa pelo gate e chega ao serviço de curadoria.

        A escrita de verdade (`rename_product`) é exercitada com banco
        descartável em `tests/test_catalog_curation.py`; aqui o serviço é um
        dublê e o que se prova é a rota: o dependente deixa o admin entrar, o
        corpo chega ao serviço com o produto do caminho e a conexão é fechada.
        """
        token = self.auth.create_access_token(USER_ID)
        conn = FakeConnection()
        database = types.ModuleType("database")
        setattr(database, "get_connection", lambda *a, **k: conn)
        setattr(database, "get_admin_connection", lambda *a, **k: conn)
        chamadas = []
        curadoria = importlib.import_module("services.catalog_curation")

        def fake_rename(connection, product_id, *, nome, marca=None, actor_user_id=None):
            chamadas.append((connection, product_id, nome, marca, actor_user_id))
            return {"product_id": product_id, "name": nome, "brand": marca}

        with patch.dict(sys.modules, {"database": database}), \
                patch.object(curadoria, "rename_product", side_effect=fake_rename):
            status, body = request(self.main.app, "POST",
                                   "/products/" + PRODUCT_ID + "/curation",
                                   {"nome": "synthetic"}, token=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "synthetic")
        self.assertEqual(chamadas[0][1], PRODUCT_ID)
        self.assertEqual(chamadas[0][2], "synthetic")
        self.assertEqual(chamadas[0][4], USER_ID)
        self.assertTrue(conn.closed)

    def test_empty_admin_list_denies_authenticated_mutation(self):
        auth = load_auth()
        main = load_app(auth)
        with patch.object(main, "get_connection", return_value=FakeConnection()) as connect:
            status, _ = request(main.app, "POST", "/products/" + PRODUCT_ID + "/curation",
                                {"nome": "synthetic"},
                                token=auth.create_access_token(USER_ID))
            self.assertEqual(status, 403)
            connect.assert_not_called()

    def test_user_listing_is_scoped_and_omits_email(self):
        conn = FakeConnection()
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "GET", "/users",
                                   token=self.auth.create_access_token(USER_ID))
        self.assertEqual(status, 200)
        self.assertEqual(body, [{"id": USER_ID}])
        query, params = conn.cur.calls[-1]
        self.assertIn("WHERE id = %s", query)
        self.assertNotIn("email", query)
        self.assertEqual(params, (USER_ID,))
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_user_listing_closes_resources_on_database_failure(self):
        import psycopg2
        conn = FakeConnection()
        with patch.object(conn.cur, "execute", side_effect=psycopg2.OperationalError()), \
                patch.object(self.main, "get_connection", return_value=conn):
            status, _ = request(self.main.app, "GET", "/users",
                                token=self.auth.create_access_token(USER_ID))
        self.assertEqual(status, 503)
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_user_listing_closes_connection_when_cursor_creation_fails(self):
        import psycopg2
        conn = FakeConnection()
        with patch.object(conn, "cursor", side_effect=psycopg2.OperationalError()), \
                patch.object(self.main, "get_connection", return_value=conn):
            status, _ = request(self.main.app, "GET", "/users",
                                token=self.auth.create_access_token(USER_ID))
        self.assertEqual(status, 503)
        self.assertTrue(conn.closed)

    def test_openapi_exposes_auth_requirements(self):
        schema = self.main.app.openapi()
        for route, method in (("/products/{product_id}/curation", "post"),
                              ("/products/{survivor_id}/merge", "post"),
                              ("/users", "get")):
            self.assertTrue(schema["paths"][route][method].get("security"))
        self.assertNotIn("email", schema["components"]["schemas"]["User"]["properties"])

    def test_public_catalog_reads_remain_available(self):
        for path in ("/products/list", "/categories", "/stores"):
            with self.subTest(route=path):
                with patch.object(self.main, "get_connection", return_value=FakeConnection()):
                    status, body = request(self.main.app, "GET", path)
                self.assertEqual(status, 200)
                self.assertEqual(body, [])

    def test_public_catalog_discovery_is_available_without_a_token(self):
        """`GET /products` (G06) continua PUBLICO -- agora com pagina e filtros.

        O array cru de `Product` que esta rota devolvia antes vive em
        `/products/list` (asserção acima); aqui se prova que a descoberta
        filtrada nao passou a exigir JWT e que a pagina vazia ainda responde 200.
        """
        with patch.object(self.main, "get_connection", return_value=FakeConnection()):
            status, body = request(self.main.app, "GET", "/products")
        self.assertEqual(status, 200)
        self.assertEqual(body["products"], [])
        self.assertEqual(body["page"]["matched"], 0)
        self.assertFalse(body["page"]["has_more"])

    def test_invalid_admin_configuration_is_fatal(self):
        with self.assertRaises(RuntimeError):
            load_auth({"CATALOG_ADMIN_USER_IDS": "not-a-uuid"})


class LoginPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.auth = load_auth()
        self.main = load_app(self.auth)
        self.password = os.urandom(8).hex()

    def assert_private_error(self, status, body, expected=422):
        self.assertEqual(status, expected)
        self.assertFalse(self.password in json.dumps(body), "Sensitive login input was echoed")
        self.assertNotIn("input", json.dumps(body))

    def test_missing_email_does_not_echo_password(self):
        with patch.object(self.main, "get_connection") as connect:
            status, body = request(self.main.app, "POST", "/login", {"password": self.password})
            self.assert_private_error(status, body)
            connect.assert_not_called()

    def test_bad_email_type_does_not_echo_password(self):
        status, body = request(self.main.app, "POST", "/login",
                               {"email": [], "password": self.password})
        self.assert_private_error(status, body)

    def test_bad_password_type_does_not_echo_nested_input(self):
        status, body = request(self.main.app, "POST", "/login",
                               {"email": "synthetic@example.com", "password": {"nested": self.password}})
        self.assert_private_error(status, body)

    def test_malformed_json_does_not_echo_password(self):
        raw = ('{"password":' + json.dumps(self.password) + ',').encode()
        status, body = request(self.main.app, "POST", "/login", raw_body=raw)
        self.assert_private_error(status, body)

    def test_validation_redaction_survives_application_root_path(self):
        status, body = request(self.main.app, "POST", "/login",
                               {"password": self.password}, root_path="/api")
        self.assert_private_error(status, body)

    def test_model_representation_hides_password(self):
        data = self.main.LoginRequest(email="synthetic@example.com", password=self.password)
        self.assertFalse(self.password in repr(data), "Login model representation included password")

    def test_http_400_login_error_is_redacted(self):
        from fastapi import HTTPException
        conn = FakeConnection()
        with patch.object(conn.cur, "execute", side_effect=HTTPException(
            status_code=400, detail={"password": self.password, "message": self.password},
        )), patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "POST", "/login",
                                   {"email": "synthetic@example.com", "password": self.password})
        self.assert_private_error(status, body, expected=400)
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_empty_password_is_redacted_validation_error(self):
        with patch.object(self.main, "get_connection") as connect:
            status, body = request(self.main.app, "POST", "/login",
                                   {"email": "synthetic@example.com", "password": ""})
        self.assertEqual(status, 422)
        self.assertEqual(body, {"detail": "Dados de login invalidos"})
        connect.assert_not_called()

    def test_incorrect_credentials_return_generic_401(self):
        conn = FakeConnection()
        conn.cur.fetchone = lambda: None
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "POST", "/login",
                                   {"email": "synthetic@example.com", "password": self.password})
        self.assertEqual(status, 401)
        self.assertFalse(self.password in json.dumps(body))
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_http_422_login_exception_is_redacted(self):
        from fastapi import HTTPException
        conn = FakeConnection()
        with patch.object(conn.cur, "execute", side_effect=HTTPException(
            status_code=422, detail={"password": self.password},
        )), patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "POST", "/login",
                                   {"email": "synthetic@example.com", "password": self.password})
        self.assert_private_error(status, body)

    def test_actual_parent_mount_keeps_login_redaction(self):
        from fastapi import FastAPI
        parent = FastAPI()
        parent.mount("/api", self.main.app)
        status, body = request(parent, "POST", "/api/login", {"password": self.password})
        self.assert_private_error(status, body)

    def test_nonlogin_validation_response_keeps_standard_structure(self):
        auth = load_auth({"CATALOG_ADMIN_USER_IDS": USER_ID})
        main = load_app(auth)
        status, body = request(main.app, "POST", "/products/" + PRODUCT_ID + "/curation", {},
                               token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 422)
        assert isinstance(body, dict)
        self.assertIsInstance(body["detail"], list)

    def test_nonlogin_validation_detail_keeps_its_message(self):
        auth = load_auth({"CATALOG_ADMIN_USER_IDS": USER_ID})
        main = load_app(auth)
        # `store_ids` é validado antes de qualquer conexão: o recorte pedido é
        # UUID e o detalhe do 422 continua sendo a mensagem, não o texto opaco
        # que o login usa para não vazar credencial.
        status, body = request(main.app, "GET",
                               "/products/" + PRODUCT_ID + "/prices?store_ids=nao-e-uuid",
                               token=auth.create_access_token(USER_ID))
        self.assertEqual(status, 422)
        assert isinstance(body, dict)
        self.assertIn("UUIDs", body["detail"])

    def test_valid_login_issues_only_the_access_token(self):
        conn = FakeConnection()
        # O login faz UMA consulta: `app.login_authenticate` (db/028), que
        # confere a senha dentro do banco e devolve o user_id sem o hash.
        conn.cur.fetchone = lambda: {
            "status": "ok",
            "user_id": USER_ID,
            "email": "synthetic@example.com",
            "retry_after_seconds": 0,
        }
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "POST", "/login",
                                   {"email": "synthetic@example.com", "password": self.password})
        self.assertEqual(status, 200)
        self.assertIn("app.login_authenticate", conn.cur.calls[0][0])
        # e-mail, senha e pepper vao como parametros; a origem vem do request
        self.assertEqual(conn.cur.calls[0][1][:3],
                         ("synthetic@example.com", self.password, self.auth.PEPPER))
        assert isinstance(body, dict)
        self.assertEqual(self.auth.verify_access_token(body["access_token"]), USER_ID)
        # P8=A (2026-12-17): o login não emite refresh token; o corpo é
        # exatamente access_token + token_type.
        self.assertEqual(set(body), {"access_token", "token_type"})
        self.assertNotIn("refresh_token", body)
        self.assertEqual(body["token_type"], "bearer")
        self.assertFalse(self.password in json.dumps(body))
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_denied_login_is_401_and_the_hash_never_crosses_the_api(self):
        conn = FakeConnection()
        conn.cur.fetchone = lambda: {
            "status": "denied",
            "user_id": None,
            "email": None,
            "retry_after_seconds": 0,
        }
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "POST", "/login",
                                   {"email": "nao-existe@example.com", "password": "qualquer"})
        self.assertEqual(status, 401)
        self.assertEqual(body, {"detail": "Email ou senha incorretos"})
        self.assertTrue(conn.closed and conn.cur.closed)

    def test_throttled_login_is_429_with_retry_after(self):
        conn = FakeConnection()
        conn.cur.fetchone = lambda: {
            "status": "throttled",
            "user_id": None,
            "email": None,
            "retry_after_seconds": 420,
        }
        with patch.object(self.main, "get_connection", return_value=conn):
            status, body = request(self.main.app, "POST", "/login",
                                   {"email": "synthetic@example.com", "password": "errada"})
        self.assertEqual(status, 429)
        assert isinstance(body, dict)
        self.assertIn("Muitas tentativas", body["detail"])


class LoginSourceTests(unittest.TestCase):
    """Origem do limite de tentativas: X-Forwarded-For só vale do proxy local."""

    def setUp(self):
        self.main = load_app(load_auth())

    def _source(self, peer, forwarded=None):
        headers = {} if forwarded is None else {"x-forwarded-for": forwarded}
        request = types.SimpleNamespace(
            client=types.SimpleNamespace(host=peer), headers=headers
        )
        return self.main._login_source(request)

    def test_forwarded_header_is_ignored_from_a_non_loopback_peer(self):
        # Um cliente na LAN não pode escolher a própria origem e escapar do limite.
        self.assertEqual(self._source("192.168.68.50", "203.0.113.7"), "192.168.68.50")

    def test_forwarded_header_from_the_local_proxy_wins(self):
        self.assertEqual(self._source("127.0.0.1", "203.0.113.7"), "203.0.113.7")

    def test_invalid_or_multivalued_headers_do_not_choose_the_bucket(self):
        for value in ("not-an-ip", "203.0.113.7, 10.0.0.1", "203.0.113.9:42", "2001:db8::1%arbitrary"):
            with self.subTest(value=value):
                self.assertEqual(self._source("127.0.0.1", value), "127.0.0.1")

    def test_ipv6_and_mapped_ipv4_are_canonicalized(self):
        self.assertEqual(self._source("::1", "2001:0db8:0:0::1"), "2001:db8::1")
        self.assertEqual(self._source("::ffff:198.51.100.21"), "198.51.100.21")

    def test_loopback_without_forwarded_header_keeps_the_peer(self):
        self.assertEqual(self._source("127.0.0.1"), "127.0.0.1")

    def test_missing_client_falls_back_to_unknown(self):
        request = types.SimpleNamespace(client=None, headers={})
        self.assertEqual(self.main._login_source(request), "unknown")


class TokenValidationTests(unittest.TestCase):
    def test_signature_from_different_key_is_rejected(self):
        from fastapi import HTTPException
        auth = load_auth()
        other = load_auth({"JWT_SECRET_KEY": os.urandom(32).hex()})
        with self.assertRaises(HTTPException) as raised:
            auth.verify_access_token(other.create_access_token(USER_ID))
        self.assertEqual(raised.exception.status_code, 401)

    def test_unconfigured_signing_algorithm_is_rejected(self):
        from fastapi import HTTPException
        import jwt
        auth = load_auth()
        payload = jwt.decode(auth.create_access_token(USER_ID), options={"verify_signature": False})
        token = jwt.encode(payload, auth.SECRET_KEY, algorithm="HS384")
        with self.assertRaises(HTTPException) as raised:
            auth.verify_access_token(token)
        self.assertEqual(raised.exception.status_code, 401)

    def test_invalid_claim_types_are_rejected(self):
        from fastapi import HTTPException
        import jwt
        auth = load_auth()
        for claim, value in (("sub", []), ("exp", None), ("exp", "not-a-timestamp")):
            with self.subTest(claim=claim, invalid_type=type(value).__name__):
                payload = jwt.decode(auth.create_access_token(USER_ID), options={"verify_signature": False})
                payload[claim] = value
                token = jwt.encode(payload, auth.SECRET_KEY, algorithm=auth.ALGORITHM)
                with self.assertRaises(HTTPException) as raised:
                    auth.verify_access_token(token)
                self.assertEqual(raised.exception.status_code, 401)

    def test_refresh_token_surface_is_gone(self):
        """P8=A (2026-12-17): sem emissão no login, refresh é superfície morta.

        Volta só com `/refresh` e revogação, junto de uma sessão longa de
        verdade -- e aí este teste reprova de propósito, no mesmo commit.
        """
        auth = load_auth()
        for nome in ("create_refresh_token", "verify_refresh_token",
                     "REFRESH_TOKEN_EXPIRE_DAYS"):
            with self.subTest(nome=nome):
                self.assertFalse(hasattr(auth, nome))

    def test_access_token_requires_expiration_and_subject(self):
        from fastapi import HTTPException
        import jwt
        auth = load_auth()
        for claim in ("exp", "sub"):
            with self.subTest(missing=claim):
                payload = jwt.decode(auth.create_access_token(USER_ID),
                                     options={"verify_signature": False})
                payload.pop(claim)
                token = jwt.encode(payload, auth.SECRET_KEY, algorithm=auth.ALGORITHM)
                try:
                    auth.verify_access_token(token)
                except HTTPException as exc:
                    self.assertEqual(exc.status_code, 401)
                except KeyError:
                    self.fail("Missing claim caused an internal exception instead of 401")
                else:
                    self.fail("Required token claim was not enforced")

    def test_non_uuid_subject_is_rejected(self):
        from fastapi import HTTPException
        auth = load_auth()
        with self.assertRaises(HTTPException) as raised:
            auth.verify_access_token(auth.create_access_token("not-a-user-uuid"))
        self.assertEqual(raised.exception.status_code, 401)

    def test_expired_or_wrong_token_type_is_rejected(self):
        from fastapi import HTTPException
        import jwt
        auth = load_auth()
        expired = jwt.encode({"sub": USER_ID, "exp": 1, "type": "access"},
                             auth.SECRET_KEY, algorithm=auth.ALGORITHM)
        # Tipo errado: token bem assinado, dentro do prazo, mas que não é de
        # acesso. Forjado à mão -- a API não emite refresh desde P8=A.
        futuro = int(time.time()) + 600
        wrong_type = jwt.encode({"sub": USER_ID, "exp": futuro, "type": "refresh"},
                                auth.SECRET_KEY, algorithm=auth.ALGORITHM)
        untyped = jwt.encode({"sub": USER_ID, "exp": futuro},
                             auth.SECRET_KEY, algorithm=auth.ALGORITHM)
        for nome, token in (("expired", expired), ("type=refresh", wrong_type),
                            ("sem type", untyped)):
            with self.subTest(token=nome):
                with self.assertRaises(HTTPException) as raised:
                    auth.verify_access_token(token)
                self.assertEqual(raised.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()

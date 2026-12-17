#!/usr/bin/env python3
"""P10(b): expiração do access token em 30 minutos e limite conhecido.

Cobre os três comportamentos que a decisão exige, com código real deste repo:

  * o `exp` do access token emitido por `api/auth.py` é de 30 minutos;
  * token vencido recebe **401** e a sessão do BFF deve ser encerrada (cookie
    opaco removido, novo login pedido);
  * **403** e **503** não são sessão expirada e não apagam identidade.

O shell Django/BFF não está neste repositório (aterrissagem não autorizada nesta
rodada); a parte do BFF é a regra pura de `services/session_expiry.py`, e é ela
que este teste exercita junto com as respostas HTTP reais da API.

Sem banco: `get_connection` é substituído pelo stub de `test_api_security`.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import jwt  # noqa: E402

from services import session_expiry  # noqa: E402


def _harness():
    """Carrega o stub ASGI/database de test_api_security por caminho."""
    path = Path(__file__).parent / "test_api_security.py"
    spec = importlib.util.spec_from_file_location("hs_test_api_harness", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


harness = _harness()
USER_ID = harness.USER_ID
OTHER_ID = harness.OTHER_ID
PRODUCT_ID = harness.PRODUCT_ID


def request_with_headers(app, method, path, body=None, token=None):
    """Como `harness.request`, mas devolve os cabeçalhos da resposta."""
    harness_messages = []
    payload = json.dumps(body).encode() if body is not None else b""
    headers = [(b"content-type", b"application/json")]
    if token is not None:
        headers.append((b"authorization", ("Bearer " + token).encode()))
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "scheme": "http", "path": path,
        "raw_path": path.encode(), "query_string": b"", "root_path": "",
        "headers": headers, "client": ("127.0.0.1", 12345), "server": ("testserver", 80),
    }

    async def invoke():
        import asyncio

        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": payload, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            harness_messages.append(message)

        await app(scope, receive, send)

    import asyncio

    asyncio.run(invoke())
    start = next(m for m in harness_messages if m["type"] == "http.response.start")
    raw = b"".join(m.get("body", b"") for m in harness_messages if m["type"] == "http.response.body")
    return start["status"], dict(start.get("headers", [])), json.loads(raw) if raw else None


def expired_access_token(auth, user_id=USER_ID):
    """Access token sintético com `exp` no passado — o que o relógio faria."""
    expired = int((datetime.now(timezone.utc) - timedelta(seconds=1)).timestamp())
    return jwt.encode({"sub": user_id, "exp": expired, "type": "access"},
                      auth.SECRET_KEY, algorithm=auth.ALGORITHM)


class AccessTokenTtlTests(unittest.TestCase):
    """Critério 1: `exp` de 30 minutos, e o teste falha se o valor divergir."""

    def setUp(self):
        self.auth = harness.load_auth()

    def test_access_token_exp_is_thirty_minutes(self):
        before = datetime.now(timezone.utc)
        claims = jwt.decode(self.auth.create_access_token(USER_ID), options={"verify_signature": False})
        after = datetime.now(timezone.utc)

        self.assertEqual(claims["type"], "access")
        self.assertEqual(self.auth.ACCESS_TOKEN_EXPIRE_MINUTES, 30)
        self.assertEqual(self.auth.ACCESS_TOKEN_TTL, timedelta(minutes=30))

        # Medido no token emitido, não só na constante: 1800 s entre os limites
        # do relógio durante a emissão (o `exp` é serializado em segundos
        # inteiros, daí a tolerância de 1 s).
        exp = datetime.fromtimestamp(claims["exp"], tz=timezone.utc)
        self.assertGreaterEqual(exp, before + timedelta(minutes=30) - timedelta(seconds=1))
        self.assertLessEqual(exp, after + timedelta(minutes=30))

    def test_no_long_lived_token_outlives_the_access_ttl(self):
        """P8=A (2026-12-17): sem refresh token, o teto da sessão é o access.

        Antes este teste provava que o refresh (30 dias) não era encurtado pelo
        TTL de acesso. Sem emissão de refresh, o que se prova é o inverso: a API
        não tem mais nenhum token de vida longa, então o único `exp` que existe
        é o de 30 minutos -- não há credencial que estenda a sessão.
        """
        self.assertFalse(hasattr(self.auth, "create_refresh_token"))
        self.assertFalse(hasattr(self.auth, "REFRESH_TOKEN_EXPIRE_DAYS"))
        claims = jwt.decode(self.auth.create_access_token(USER_ID), options={"verify_signature": False})
        exp = datetime.fromtimestamp(claims["exp"], tz=timezone.utc)
        self.assertLessEqual(exp, datetime.now(timezone.utc) + timedelta(minutes=30))

    def test_session_ceiling_matches_api_access_token_ttl(self):
        """O teto do BFF (§4.4) não pode ficar mais frouxo que o token."""
        self.assertEqual(
            session_expiry.ACCESS_TOKEN_MAX_MINUTES,
            self.auth.ACCESS_TOKEN_EXPIRE_MINUTES,
            "teto da sessão do BFF divergiu do exp do access token (P10(b))",
        )


class ExpiredSessionTests(unittest.TestCase):
    """Critério 2 e 4: token vencido encerra a sessão; token válido não."""

    def setUp(self):
        self.auth = harness.load_auth({"CATALOG_ADMIN_USER_IDS": USER_ID})
        self.main = harness.load_app(self.auth)

    def test_expired_token_gets_401_and_asks_for_new_login(self):
        with patch.object(self.main, "get_connection", return_value=harness.FakeConnection()) as connect:
            status, headers, body = request_with_headers(
                self.main.app, "GET", "/users", token=expired_access_token(self.auth))
        # 401 distinto de 403 (sem permissão) e de 503 (banco fora).
        self.assertEqual(status, 401)
        self.assertEqual(body, {"detail": "Token invalido ou expirado"})
        self.assertIn(b"www-authenticate", headers)
        connect.assert_not_called()

        decision = session_expiry.decide(status)
        self.assertEqual(decision.action, session_expiry.REAUTHENTICATE)
        self.assertTrue(decision.clear_session)
        self.assertEqual(decision.redirect_to, "/auth/login/")
        self.assertIsNotNone(decision.notice)
        self.assertFalse(decision.retry)

        cookie = session_expiry.cleared_session_cookie_header()
        self.assertTrue(cookie.startswith("__Host-hs_session=;"))
        for attribute in ("Max-Age=0", "Path=/", "Secure", "HttpOnly", "SameSite=Lax"):
            self.assertIn(attribute, cookie)
        self.assertNotIn("Domain", cookie, "cookie __Host- não pode levar Domain")

    def test_valid_token_keeps_the_session(self):
        token = self.auth.create_access_token(USER_ID)
        with patch.object(self.main, "get_connection", return_value=harness.FakeConnection()):
            status, _, body = request_with_headers(self.main.app, "GET", "/users", token=token)

        self.assertEqual(status, 200)
        self.assertEqual(body, [{"id": USER_ID}])
        decision = session_expiry.decide(status)
        self.assertEqual(decision.action, session_expiry.OK)
        self.assertFalse(decision.clear_session)
        self.assertIsNone(decision.redirect_to)

    def test_permission_denied_keeps_the_session(self):
        token = self.auth.create_access_token(OTHER_ID)
        with patch.object(self.main, "get_connection", return_value=harness.FakeConnection()) as connect:
            status, _, _ = request_with_headers(
                self.main.app, "POST", "/products/" + PRODUCT_ID + "/curation",
                {"nome": "synthetic"}, token=token)

        self.assertEqual(status, 403)
        connect.assert_not_called()
        decision = session_expiry.decide(status)
        self.assertEqual(decision.action, session_expiry.FORBIDDEN)
        self.assertFalse(decision.clear_session)

    def test_database_unavailable_is_503_and_does_not_expire_the_session(self):
        import psycopg2

        conn = harness.FakeConnection()
        with patch.object(conn.cur, "execute", side_effect=psycopg2.OperationalError()), \
                patch.object(self.main, "get_connection", return_value=conn):
            status, _, _ = request_with_headers(
                self.main.app, "GET", "/users", token=self.auth.create_access_token(USER_ID))

        self.assertEqual(status, 503)
        decision = session_expiry.decide(status)
        self.assertEqual(decision.action, session_expiry.UNAVAILABLE)
        self.assertFalse(decision.clear_session, "503 não pode parecer sessão expirada")
        self.assertTrue(decision.retry)

    def test_statuses_are_not_collapsed_into_session_expiry(self):
        statuses = {401: session_expiry.REAUTHENTICATE, 403: session_expiry.FORBIDDEN,
                    503: session_expiry.UNAVAILABLE, 200: session_expiry.OK}
        decisions = {code: session_expiry.decide(code) for code in statuses}
        self.assertEqual({code: d.action for code, d in decisions.items()}, statuses)
        self.assertEqual([code for code, d in decisions.items() if d.clear_session], [401])


class SessionDeadlineTests(unittest.TestCase):
    """§4.4: sessão nunca vive além do token nem além do teto de 30 min."""

    def setUp(self):
        self.issued = datetime(2026, 10, 29, 12, 0, tzinfo=timezone.utc)

    def test_token_expiring_sooner_limits_the_session(self):
        token_exp = self.issued + timedelta(minutes=5)
        deadline = session_expiry.session_deadline(token_exp.timestamp(), self.issued)
        self.assertEqual(deadline, token_exp)

    def test_token_expiring_later_is_capped_at_thirty_minutes(self):
        token_exp = self.issued + timedelta(hours=2)
        deadline = session_expiry.session_deadline(token_exp.timestamp(), self.issued)
        self.assertEqual(deadline, self.issued + timedelta(minutes=30))

    def test_missing_or_invalid_exp_fails_closed(self):
        invalid: tuple[object, ...] = (None, "2026-10-29T13:00:00Z", True)
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    session_expiry.session_deadline(value, self.issued)  # type: ignore[arg-type]

    def test_already_expired_token_cannot_create_a_session(self):
        with self.assertRaises(ValueError):
            session_expiry.session_deadline((self.issued - timedelta(seconds=1)).timestamp(), self.issued)

    def test_expiry_is_imposed_on_read(self):
        deadline = self.issued + timedelta(minutes=30)
        self.assertFalse(session_expiry.is_session_expired(deadline, self.issued + timedelta(minutes=29, seconds=59)))
        self.assertTrue(session_expiry.is_session_expired(deadline, deadline))
        self.assertTrue(session_expiry.is_session_expired(deadline, deadline + timedelta(seconds=1)))


class DecisionEdgeCasesTests(unittest.TestCase):
    """Os demais status que a tabela do §6 nomeia: 4xx de entrada e 404."""

    def test_client_error_and_not_found_keep_the_session(self):
        for code, action in ((400, session_expiry.INVALID_INPUT),
                             (422, session_expiry.INVALID_INPUT),
                             (404, session_expiry.NOT_FOUND)):
            with self.subTest(code=code):
                decision = session_expiry.decide(code)
                self.assertEqual(decision.action, action)
                self.assertFalse(decision.clear_session)
                self.assertFalse(decision.retry)

    def test_status_that_is_not_an_http_code_is_refused(self):
        for value in ("200", True, 2.0, None, 0, 99, 302):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    session_expiry.decide(value)  # type: ignore[arg-type]

    def test_naive_datetimes_are_refused_on_the_deadline_and_on_the_read(self):
        naive = datetime(2026, 10, 29, 12, 0)
        aware = datetime(2026, 10, 29, 12, 0, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            session_expiry.session_deadline(aware.timestamp(), naive)
        with self.assertRaises(ValueError):
            session_expiry.is_session_expired(naive, aware)
        with self.assertRaises(ValueError):
            session_expiry.is_session_expired(aware, naive)


if __name__ == "__main__":
    unittest.main()

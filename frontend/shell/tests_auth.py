"""Testes do login/sessão do BFF (db/025 + contrato P10 §§3–6), sem banco e sem rede.

O que cada bloco prova:

* o formulário é SSR, com CSRF, e não devolve token nenhum ao navegador;
* POST sem CSRF é 403 antes de qualquer chamada à API;
* login válido cria a sessão no depósito com o token **cifrado**, chave opaca
  aleatória, titular confirmado por `GET /users` e teto de 30 minutos;
* falha de credencial é genérica, não cria sessão e destrói a anterior;
* 429 e indisponibilidade têm estados distintos;
* logout é POST, destrói a linha e remove o cookie;
* sem sessão (produção), tela pessoal vai para o login com `next` relativo;
* sessão desconhecida/vencida remove o cookie;
* 401 da API encerra a sessão e pede novo login; 403/503 não;
* `_request` usa o token da sessão e, no preview sem sessão, o token de ambiente.
"""
import io
import json
import urllib.error
import uuid
from datetime import datetime, timedelta, timezone
from email.message import Message
from unittest import mock

from cryptography.fernet import Fernet
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client, auth_views, session_context, session_store, token_envelope
from .session_middleware import BffSessionMiddleware, safe_next_path

ACCESS = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.assinatura-de-teste"
USER_ID = str(uuid.UUID("aaaaaaaa-1111-4111-8111-111111111111"))
KEY = Fernet.generate_key().decode()
SESSION_SETTINGS = dict(
    SESSION_ENABLED=True,
    SESSION_STORE_DSN="host=127.0.0.1 port=5432 dbname=teste user=hs_session",
    SESSION_ENCRYPTION_KEY=KEY,
)


def jwt_with_exp(seconds_from_now: int = 1800) -> str:
    """JWT só com `exp` legível: o BFF não valida assinatura, a API valida."""
    import base64

    exp = int(datetime.now(timezone.utc).timestamp()) + seconds_from_now
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJIUzI1NiJ9.{payload}.assinatura"


class FakeResponse:
    def __init__(self, payload, status=200):
        self._raw = json.dumps(payload).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(status: int, detail: str = "erro", headers: dict | None = None):
    message = Message()
    for name, value in (headers or {}).items():
        message[name] = value
    return urllib.error.HTTPError(
        "http://api", status, "erro", message, io.BytesIO(json.dumps({"detail": detail}).encode())
    )


def csrf_token(response) -> str:
    return response.cookies["csrftoken"].value


class LoginFormTests(SimpleTestCase):
    def test_get_renders_form_with_csrf_and_no_store(self):
        response = self.client.get(reverse("shell:login"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('name="csrfmiddlewaretoken"', content)
        self.assertIn('name="password"', content)
        self.assertIn("csrftoken", response.cookies)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertNotIn("eyJ", content)

    def test_post_without_csrf_is_rejected(self):
        client = Client(enforce_csrf_checks=True)
        response = client.post(reverse("shell:login"), {"email": "a@b.c", "password": "x"})
        self.assertEqual(response.status_code, 403)


@override_settings(**SESSION_SETTINGS)
class LoginSessionTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.form = self.client.get(reverse("shell:login"))
        self.token = csrf_token(self.form)

    def post(self, **data):
        payload = {"email": "jonas@example.com", "password": "segredo", "csrfmiddlewaretoken": self.token}
        payload.update(data)
        return self.client.post(reverse("shell:login"), payload)

    def test_valid_login_creates_opaque_session_and_303(self):
        with mock.patch.object(api_client, "login", return_value={"access_token": jwt_with_exp(), "refresh_token": "r", "token_type": "bearer"}) as login, \
             mock.patch.object(api_client, "whoami", return_value=USER_ID), \
             mock.patch.object(session_store, "create") as create:
            response = self.post(next="/review/")

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response["Location"], "/review/")
        self.assertEqual(response["Cache-Control"], "no-store")
        login.assert_called_once_with(email="jonas@example.com", password="segredo", client_ip="127.0.0.1")
        create.assert_called_once()
        key, user_id, ciphertext, deadline = create.call_args.args
        self.assertEqual(user_id, USER_ID)
        self.assertGreaterEqual(len(key), 32)
        self.assertRegex(key, r"^[A-Za-z0-9_-]+$")
        # O que vai ao depósito é envelope, não o JWT.
        self.assertNotIn(ACCESS.encode(), ciphertext)
        self.assertNotEqual(ciphertext, ACCESS.encode())
        self.assertEqual(token_envelope.open_envelope(ciphertext).split(".")[2], jwt_with_exp().split(".")[2])
        self.assertLessEqual(deadline - datetime.now(timezone.utc), timedelta(minutes=30))

    def test_cookie_is_host_prefixed_secure_httponly_and_session_scoped(self):
        with mock.patch.object(api_client, "login", return_value={"access_token": jwt_with_exp()}), \
             mock.patch.object(api_client, "whoami", return_value=USER_ID), \
             mock.patch.object(session_store, "create"):
            response = self.post()

        cookie = response.cookies["__Host-hs_session"]
        self.assertTrue(cookie["secure"])
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["path"], "/")
        self.assertIn(cookie["samesite"], ("Lax", "lax"))
        self.assertFalse(cookie["domain"])
        self.assertIn(cookie["max-age"], ("", None))

    def test_access_token_never_reaches_the_browser(self):
        with mock.patch.object(api_client, "login", return_value={"access_token": jwt_with_exp()}), \
             mock.patch.object(api_client, "whoami", return_value=USER_ID), \
             mock.patch.object(session_store, "create"):
            response = self.post()

        body = response.content.decode()
        self.assertNotIn("eyJ", body)
        self.assertNotIn(ACCESS, body)
        for cookie in response.cookies.values():
            # O valor da sessão é aleatório: procurar a string "eyJ" solta dava
            # falso positivo quando o base64 caía nela por acaso. O que a tela
            # não pode receber é o TOKEN, e o cookie não pode ser um JWT.
            self.assertNotIn(ACCESS, cookie.value)
            self.assertNotEqual(cookie.value.count("."), 2, "cookie com formato de JWT")

    def test_failed_login_is_generic_and_leaves_no_session(self):
        previous = "chave-anterior-de-teste-0123456789abcdef"
        self.client.cookies["__Host-hs_session"] = previous
        with mock.patch.object(api_client, "login", side_effect=api_client.ApiUnauthorized("401")), \
             mock.patch.object(session_store, "resolve", return_value=None), \
             mock.patch.object(session_store, "destroy") as destroy, \
             mock.patch.object(session_store, "create") as create:
            response = self.post()

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("E-mail ou senha incorretos.", content)
        self.assertNotIn("segredo", content)          # a senha não volta ao HTML
        # A sessão anterior é descartada e o cookie sai vazio: conta que falha
        # não devolve os dados de quem estava aberto.
        destroy.assert_any_call(previous)
        self.assertEqual(response.cookies["__Host-hs_session"].value, "")
        create.assert_not_called()

    def test_throttled_login_reports_retry_after(self):
        with mock.patch.object(api_client, "login", side_effect=api_client.ApiThrottled("429", retry_after=42)), \
             mock.patch.object(session_store, "create") as create:
            response = self.post()

        self.assertEqual(response.status_code, 429)
        self.assertIn("42s", response.content.decode())
        create.assert_not_called()

    def test_unavailable_api_is_503_without_session(self):
        with mock.patch.object(api_client, "login", side_effect=api_client.ApiUnavailable("fora")), \
             mock.patch.object(session_store, "create") as create:
            response = self.post()

        self.assertEqual(response.status_code, 503)
        create.assert_not_called()

    def test_csrf_token_rotates_after_attempt(self):
        before = self.token
        with mock.patch.object(api_client, "login", side_effect=api_client.ApiUnauthorized("401")):
            response = self.post()
        self.assertIn("csrftoken", response.cookies)
        self.assertNotEqual(response.cookies["csrftoken"].value, before)


@override_settings(**SESSION_SETTINGS)
class LogoutTests(SimpleTestCase):
    def test_logout_post_destroys_and_clears_cookie(self):
        client = Client(enforce_csrf_checks=True)
        form = client.get(reverse("shell:login"))
        key = "chave-de-sessao-0123456789abcdef0123"
        client.cookies["__Host-hs_session"] = key
        stored = session_store.StoredSession(
            user_id=USER_ID,
            ciphertext=token_envelope.seal(ACCESS),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        with mock.patch.object(session_store, "resolve", return_value=stored), \
             mock.patch.object(session_store, "destroy") as destroy:
            response = client.post(reverse("shell:logout"), {"csrfmiddlewaretoken": csrf_token(form)})

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response["Location"], "/auth/login/")
        destroy.assert_called_once_with(key)
        cookie = response.cookies["__Host-hs_session"]
        self.assertEqual(cookie.value, "")
        self.assertEqual(cookie["max-age"], 0)

    def test_logout_get_is_405(self):
        self.assertEqual(self.client.get(reverse("shell:logout")).status_code, 405)


@override_settings(**SESSION_SETTINGS)
class PersonalPageGateTests(SimpleTestCase):
    def test_page_without_session_redirects_to_login_with_next(self):
        response = self.client.get(reverse("shell:review"))
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response["Location"], "/auth/login/?next=/review/")

    def test_unknown_session_cookie_is_cleared(self):
        self.client.cookies["__Host-hs_session"] = "chave-que-nao-existe-0123456789abcdef"
        with mock.patch.object(session_store, "resolve", return_value=None):
            response = self.client.get(reverse("shell:dashboard"))
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.cookies["__Host-hs_session"].value, "")

    def test_store_unavailable_is_503_and_keeps_cookie(self):
        # Indisponibilidade do depósito NÃO é sessão expirada: responde 503
        # ("tente de novo") e preserva o cookie, para o usuário continuar a
        # mesma sessão quando o banco voltar (contrato §6/§7; ADR-0007).
        self.client.cookies["__Host-hs_session"] = "chave-viva-0123456789abcdef0123456789"
        with mock.patch.object(
            session_store,
            "resolve",
            side_effect=session_store.SessionStoreError("deposito fora"),
        ):
            response = self.client.get(reverse("shell:review"))
        self.assertEqual(response.status_code, 503)
        # Cookie intacto: a resposta 503 não apaga o portador da sessão.
        self.assertNotIn("__Host-hs_session", response.cookies)

    def test_valid_session_reaches_the_page_with_token_bound(self):
        sealed = token_envelope.seal(ACCESS)
        stored = session_store.StoredSession(
            user_id=USER_ID,
            ciphertext=sealed,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        self.client.cookies["__Host-hs_session"] = "chave-viva-0123456789abcdef0123456789"
        with mock.patch.object(session_store, "resolve", return_value=stored):
            response = self.client.get(reverse("shell:dashboard"))

        self.assertEqual(response.status_code, 200)
        # A Tela 1 é servida em duas partes (esqueleto + blocos): a resposta é
        # de fluxo, então o corpo se lê pelo `streaming_content`.
        corpo = (
            b"".join(response.streaming_content).decode()
            if response.streaming
            else response.content.decode()
        )
        self.assertIn("Sair", corpo)
        # O contexto é limpo ao fim? Não: ele vive só no processamento; o
        # próximo `clear()` do middleware é quem garante o isolamento.
        session_context.clear()

    def test_login_post_keeps_the_new_cookie_with_an_expired_old_key(self):
        """Q1: a chave velha no POST de login não pode apagar o cookie novo."""
        from django.conf import settings as dj_settings
        from django.http import HttpResponse

        def view(request):
            response = HttpResponse("ok", status=303)
            response.set_cookie(dj_settings.SESSION_COOKIE_NAME, "chave-nova-0123456789abcdef",
                                secure=True, httponly=True, samesite="Lax")
            return response

        middleware = BffSessionMiddleware(view)
        request = mock.Mock()
        request.COOKIES = {dj_settings.SESSION_COOKIE_NAME: "chave-velha-0123456789abcdef"}
        request.path = "/auth/login/"
        request.path_info = "/auth/login/"
        request.method = "POST"
        request.get_full_path.return_value = "/auth/login/"
        with mock.patch.object(session_store, "resolve", return_value=None), \
             mock.patch.object(session_store, "destroy") as destroy:
            response = middleware(request)

        self.assertEqual(response.cookies[dj_settings.SESSION_COOKIE_NAME].value,
                         "chave-nova-0123456789abcdef")
        destroy.assert_called_once_with("chave-velha-0123456789abcdef")
        session_context.clear()

    def test_streaming_reauth_ends_the_session_in_the_store(self):
        """Q2: 401 na renderização progressiva encerra a sessão sem cabeçalho."""
        from . import session_middleware as middleware_module
        session_context.bind(session_context.BffSession(
            key="chave-progressiva-0123456789abcdef", user_id=USER_ID, token=ACCESS,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5)))
        with mock.patch.object(session_store, "destroy") as destroy:
            middleware_module.terminate_streaming_session()
        destroy.assert_called_once_with("chave-progressiva-0123456789abcdef")
        session_context.clear()

    def test_reauth_from_api_ends_session_and_redirects(self):
        def view(request):
            session_context.request_reauth()
            return mock.Mock(status_code=200)

        middleware = BffSessionMiddleware(view)
        request = mock.Mock()
        request.COOKIES = {"__Host-hs_session": "chave-viva-0123456789abcdef0123456789"}
        request.path = "/review/"
        request.method = "GET"
        request.get_full_path.return_value = "/review/"
        with mock.patch.object(session_store, "resolve", return_value=session_store.StoredSession(
                user_id=USER_ID, ciphertext=token_envelope.seal(ACCESS),
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))), \
             mock.patch.object(session_store, "destroy") as destroy:
            response = middleware(request)

        self.assertEqual(response.status_code, 303)
        self.assertEqual(response["Location"], "/auth/login/?next=/review/")
        destroy.assert_called_once()
        session_context.clear()


class SafeNextTests(SimpleTestCase):
    def test_only_relative_paths_are_accepted(self):
        self.assertEqual(safe_next_path("/review/?x=1"), "/review/?x=1")
        for bad in ("https://evil.example/", "//evil.example/", "/\\evil", "review/", "", None):
            self.assertEqual(safe_next_path(bad), "/")
        self.assertEqual(safe_next_path("/auth/login/?next=/x"), "/")


class EnvelopeTests(SimpleTestCase):
    @override_settings(SESSION_ENCRYPTION_KEY=KEY)
    def test_roundtrip(self):
        self.assertEqual(token_envelope.open_envelope(token_envelope.seal(ACCESS)), ACCESS)

    @override_settings(SESSION_ENCRYPTION_KEY="")
    def test_missing_key_fails_closed(self):
        with self.assertRaises(token_envelope.EnvelopeError):
            token_envelope.seal(ACCESS)

    @override_settings(SESSION_ENCRYPTION_KEY=Fernet.generate_key().decode())
    def test_wrong_key_does_not_open(self):
        sealed = token_envelope.seal(ACCESS)
        with override_settings(SESSION_ENCRYPTION_KEY=Fernet.generate_key().decode()):
            with self.assertRaises(token_envelope.EnvelopeError):
                token_envelope.open_envelope(sealed)


class DeadlineTests(SimpleTestCase):
    def test_ceiling_is_30_minutes_even_with_long_token(self):
        now = datetime.now(timezone.utc)
        far = (now + timedelta(days=1)).timestamp()
        deadline = auth_views._deadline(far, now)
        self.assertLessEqual(deadline - now, timedelta(minutes=30))

    def test_short_token_wins_and_expired_token_fails_closed(self):
        now = datetime.now(timezone.utc)
        short = (now + timedelta(minutes=4)).timestamp()
        self.assertLess(auth_views._deadline(short, now) - now, timedelta(minutes=5))
        with self.assertRaises(ValueError):
            auth_views._deadline((now - timedelta(seconds=1)).timestamp(), now)
        with self.assertRaises(ValueError):
            auth_views._deadline(None, now)


class ApiTokenSelectionTests(SimpleTestCase):
    def setUp(self):
        session_context.clear()

    def tearDown(self):
        session_context.clear()

    def _capture_authorization(self):
        calls = []

        def fake_urlopen(request, timeout=None):
            calls.append(request.get_header("Authorization"))
            return FakeResponse({"page": [], "products": []})

        return calls, mock.patch.object(api_client.urllib.request, "urlopen", fake_urlopen)

    def test_session_token_wins_over_static_token(self):
        calls, patcher = self._capture_authorization()
        session_context.bind(session_context.BffSession(
            key="k", user_id=USER_ID, token=ACCESS,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        ))
        with patcher, override_settings(API_TOKEN="token-estatico"):
            api_client.list_catalog()
        self.assertEqual(calls, [f"Bearer {ACCESS}"])

    @override_settings(DEBUG=True, API_TOKEN="token-estatico")
    def test_preview_without_session_uses_static_token(self):
        calls, patcher = self._capture_authorization()
        with patcher:
            api_client.list_catalog()
        self.assertEqual(calls, ["Bearer token-estatico"])

    @override_settings(DEBUG=False, API_TOKEN="token-estatico")
    def test_production_without_session_sends_no_credential(self):
        calls, patcher = self._capture_authorization()
        with patcher:
            api_client.list_catalog()
        self.assertEqual(calls, [None])

    def test_401_on_session_call_requests_reauth(self):
        session_context.bind(session_context.BffSession(
            key="k", user_id=USER_ID, token=ACCESS,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        ))

        def failing(request, timeout=None):
            raise http_error(401)

        with mock.patch.object(api_client.urllib.request, "urlopen", failing):
            with self.assertRaises(api_client.ApiUnauthorized):
                api_client.list_catalog()
        self.assertTrue(session_context.reauth_requested())

    def test_403_does_not_end_the_session(self):
        session_context.bind(session_context.BffSession(
            key="k", user_id=USER_ID, token=ACCESS,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        ))

        def failing(request, timeout=None):
            raise http_error(403)

        with mock.patch.object(api_client.urllib.request, "urlopen", failing):
            with self.assertRaises(api_client.ApiForbidden):
                api_client.list_catalog()
        self.assertFalse(session_context.reauth_requested())

    def test_login_sends_no_bearer_and_returns_tokens(self):
        seen = []

        def fake_urlopen(request, timeout=None):
            seen.append(request.get_header("Authorization"))
            return FakeResponse({"access_token": ACCESS, "refresh_token": "r", "token_type": "bearer"})

        with mock.patch.object(api_client.urllib.request, "urlopen", fake_urlopen):
            tokens = api_client.login(email="a@b.c", password="p")
        self.assertEqual(tokens["access_token"], ACCESS)
        self.assertEqual(seen, [None])

"""Testes do cadastro e da confirmação de e-mail (db/031), sem banco e sem rede.

O que cada bloco prova:

* a tela de cadastro é SSR, com CSRF, e não devolve token nem sessão;
* POST sem CSRF é 403 **antes** de qualquer chamada à API;
* senha curta e confirmação diferente são barradas na tela, sem chamar a API;
* a resposta de sucesso é genérica (não revela se o e-mail já tinha conta);
* 429 e indisponibilidade têm estados distintos;
* o link do e-mail troca o token na API e mostra o resultado certo em cada
  caso (confirmado, expirado, inválido, indisponível);
* reenvio é POST e responde a mesma mensagem, exista ou não a conta;
* login de conta não confirmada mostra a instrução de reenviar, não "senha
  incorreta".
"""
import uuid
from unittest import mock

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client, auth_views

TOKEN = "A" * 43
EMAIL = "cadastro@example.invalid"
PASSWORD = "senha-de-cadastro-123"
INVITE = "convite-de-teste-123"


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"])
class RegistrationViewTests(SimpleTestCase):
    def setUp(self):
        self.client = Client()

    # ── formulário ─────────────────────────────────────────────────────────
    def test_get_renders_the_form_with_csrf_and_no_store(self):
        response = self.client.get(reverse("shell:register"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", str(response.headers.get("Cache-Control")))
        body = response.content.decode()
        self.assertIn('name="password"', body)
        self.assertIn('name="password_confirm"', body)
        self.assertIn("csrfmiddlewaretoken", body)
        self.assertNotIn(TOKEN, body)

    def test_post_without_csrf_is_403_and_does_not_call_the_api(self):
        enforcing = Client(enforce_csrf_checks=True)
        with mock.patch.object(api_client, "register") as register:
            response = enforcing.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": PASSWORD,
                 "password_confirm": PASSWORD, "invite": INVITE},
            )
        self.assertEqual(response.status_code, 403)
        register.assert_not_called()

    def test_short_password_is_rejected_without_calling_the_api(self):
        with mock.patch.object(api_client, "register") as register:
            response = self.client.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": "curta",
                 "password_confirm": "curta"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("12 caracteres", response.content.decode())
        register.assert_not_called()

    def test_mismatched_confirmation_is_rejected_without_calling_the_api(self):
        with mock.patch.object(api_client, "register") as register:
            response = self.client.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": PASSWORD,
                 "password_confirm": PASSWORD + "x", "invite": INVITE},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("não conferem", response.content.decode())
        register.assert_not_called()

    def test_success_shows_a_generic_message(self):
        with mock.patch.object(api_client, "register", return_value={"status": "pending_verification"}) as register:
            response = self.client.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": PASSWORD,
                 "password_confirm": PASSWORD, "invite": INVITE},
            )
        register.assert_called_once_with(
            name="Fulano", email=EMAIL, password=PASSWORD, invite=INVITE, client_ip="127.0.0.1"
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(auth_views.GENERIC_REGISTER_SENT, body)
        self.assertNotIn(PASSWORD, body)

    def test_missing_invite_is_barred_before_the_api(self):
        with mock.patch.object(api_client, "register") as register:
            response = self.client.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": PASSWORD,
                 "password_confirm": PASSWORD},
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("código do convite", response.content.decode())
        register.assert_not_called()

    def test_refused_invite_shows_the_server_message(self):
        error = api_client.ApiForbidden(
            "403", detail="O cadastro é por convite. Peça um link a quem administra."
        )
        with mock.patch.object(api_client, "register", side_effect=error):
            response = self.client.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": PASSWORD,
                 "password_confirm": PASSWORD, "invite": INVITE},
            )
        self.assertEqual(response.status_code, 403)
        self.assertIn("por convite", response.content.decode())

    def test_throttled_registration_is_429_with_hint(self):
        error = api_client.ApiThrottled("429", retry_after=120)
        with mock.patch.object(api_client, "register", side_effect=error):
            response = self.client.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": PASSWORD,
                 "password_confirm": PASSWORD, "invite": INVITE},
            )
        self.assertEqual(response.status_code, 429)
        self.assertIn("120", response.content.decode())

    def test_unavailable_api_is_503(self):
        with mock.patch.object(api_client, "register", side_effect=api_client.ApiUnavailable("fora")):
            response = self.client.post(
                reverse("shell:register"),
                {"name": "Fulano", "email": EMAIL, "password": PASSWORD,
                 "password_confirm": PASSWORD, "invite": INVITE},
            )
        self.assertEqual(response.status_code, 503)

    # ── link de confirmação ────────────────────────────────────────────────
    def test_verification_link_confirms_the_account(self):
        with mock.patch.object(api_client, "verify_email", return_value={"status": "verified"}) as verify:
            response = self.client.get(reverse("shell:verify_email", args=[TOKEN]))
        verify.assert_called_once_with(token=TOKEN)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Conta confirmada", response.content.decode())

    def test_expired_link_offers_a_new_one(self):
        with mock.patch.object(api_client, "verify_email", side_effect=api_client.ApiExpiredLink("410")):
            response = self.client.get(reverse("shell:verify_email", args=[TOKEN]))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("expirou", body)
        self.assertIn(reverse("shell:resend_verification"), body)

    def test_invalid_link_is_reported_as_invalid(self):
        with mock.patch.object(api_client, "verify_email", side_effect=api_client.ApiInvalidRequest("400")):
            response = self.client.get(reverse("shell:verify_email", args=[TOKEN]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("não é válido", response.content.decode())

    def test_verification_with_api_down_is_503(self):
        with mock.patch.object(api_client, "verify_email", side_effect=api_client.ApiUnavailable("fora")):
            response = self.client.get(reverse("shell:verify_email", args=[TOKEN]))
        self.assertEqual(response.status_code, 503)

    # ── reenvio ────────────────────────────────────────────────────────────
    def test_resend_get_prefills_the_email_from_the_query(self):
        response = self.client.get(reverse("shell:resend_verification"), {"email": EMAIL})
        self.assertEqual(response.status_code, 200)
        self.assertIn(EMAIL, response.content.decode())

    def test_resend_posts_and_answers_generically(self):
        with mock.patch.object(api_client, "resend_verification", return_value={"status": "pending_verification"}) as resend:
            response = self.client.post(reverse("shell:resend_verification"), {"email": EMAIL})
        resend.assert_called_once_with(email=EMAIL, client_ip="127.0.0.1")
        self.assertEqual(response.status_code, 200)
        self.assertIn(auth_views.GENERIC_REGISTER_SENT, response.content.decode())

    def test_resend_without_email_does_not_call_the_api(self):
        with mock.patch.object(api_client, "resend_verification") as resend:
            response = self.client.post(reverse("shell:resend_verification"), {"email": ""})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Informe o e-mail", response.content.decode())
        resend.assert_not_called()

    # ── login de conta não confirmada ──────────────────────────────────────
    def test_login_of_unverified_account_explains_what_is_missing(self):
        with override_settings(SESSION_ENABLED=True, SESSION_MAX_MINUTES=30):
            with mock.patch.object(api_client, "login", side_effect=api_client.ApiEmailUnverified("403")):
                response = self.client.post(
                    reverse("shell:login"), {"email": EMAIL, "password": PASSWORD}
                )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("ainda não foi confirmado", body)
        self.assertIn("Reenviar confirmação", body)


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"])
class PublicRegistrationPathsTests(SimpleTestCase):
    """Cadastro e confirmação não podem exigir sessão (o usuário ainda não tem)."""

    def test_public_paths_are_not_redirected_to_login(self):
        from shell.session_middleware import _PUBLIC_PREFIXES

        for path in ("/auth/register/", "/auth/register/resend/", "/auth/verify/x/"):
            with self.subTest(path=path):
                self.assertTrue(path.startswith(_PUBLIC_PREFIXES))

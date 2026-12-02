"""P3: origem validada do navegador atravessa o BFF sem header forjado."""
from unittest import mock
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client
from .tests_auth import FakeResponse


@override_settings(SESSION_ENABLED=True, ALLOWED_HOSTS=["testserver"])
class OriginForwardingTests(SimpleTestCase):
    def test_browser_origins_do_not_collapse_to_bff_address(self):
        client = Client()
        for ip in ("198.51.100.21", "198.51.100.22"):
            with self.subTest(ip=ip):
                with mock.patch.object(api_client, "login", side_effect=api_client.ApiUnauthorized("401")) as login:
                    response = client.post(reverse("shell:login"),
                                           {"email": "test@example.invalid", "password": "synthetic"},
                                           REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR=ip)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(login.call_args.kwargs.get("client_ip"), ip)

    def test_untrusted_peer_cannot_choose_another_source(self):
        with mock.patch.object(api_client, "login", side_effect=api_client.ApiUnauthorized("401")) as login:
            Client().post(reverse("shell:login"), {"email": "test@example.invalid", "password": "synthetic"},
                          REMOTE_ADDR="198.51.100.23", HTTP_X_FORWARDED_FOR="203.0.113.9")
        self.assertEqual(login.call_args.kwargs.get("client_ip"), "198.51.100.23")

    def test_invalid_or_multivalued_forwarding_is_not_relayed(self):
        for header in ("not-an-ip", "198.51.100.21, 203.0.113.4", "203.0.113.9:42"):
            with self.subTest(header=header):
                with mock.patch.object(api_client, "login", side_effect=api_client.ApiUnauthorized("401")) as login:
                    Client().post(reverse("shell:login"), {"email": "test@example.invalid", "password": "synthetic"},
                                  REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR=header)
                self.assertEqual(login.call_args.kwargs.get("client_ip"), "127.0.0.1")

    def test_ipv6_is_normalized(self):
        with mock.patch.object(api_client, "login", side_effect=api_client.ApiUnauthorized("401")) as login:
            Client().post(reverse("shell:login"), {"email": "test@example.invalid", "password": "synthetic"},
                          REMOTE_ADDR="::1", HTTP_X_FORWARDED_FOR="2001:0db8:0:0::1")
        self.assertEqual(login.call_args.kwargs.get("client_ip"), "2001:db8::1")

    def test_registration_and_resend_use_the_same_trusted_boundary(self):
        client = Client()
        ip = "198.51.100.24"
        with mock.patch.object(api_client, "register", return_value={}) as register:
            response = client.post(reverse("shell:register"),
                                   {"name": "Synthetic", "email": "test@example.invalid",
                                    "password": "synthetic-long-password", "password_confirm": "synthetic-long-password",
                                    "invite": "synthetic"}, REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR=ip)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(register.call_args.kwargs.get("client_ip"), ip)
        with mock.patch.object(api_client, "resend_verification", return_value={}) as resend:
            client.post(reverse("shell:resend_verification"), {"email": "test@example.invalid"},
                        REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR=ip)
        self.assertEqual(resend.call_args.kwargs.get("client_ip"), ip)


@override_settings(API_BASE_URL="http://127.0.0.1:8000", API_TOKEN="", DEBUG=False)
class OriginTransportTests(SimpleTestCase):
    def test_client_ip_is_server_generated_header_not_login_payload_or_bearer(self):
        with mock.patch.object(api_client.urllib.request, "urlopen", return_value=FakeResponse({})) as send:
            api_client.login(email="test@example.invalid", password="synthetic", client_ip="198.51.100.21")
        request = send.call_args.args[0]
        headers = {k.lower(): v for k, v in request.header_items()}
        self.assertEqual(headers.get("x-forwarded-for"), "198.51.100.21")
        self.assertNotIn("authorization", headers)
        self.assertNotIn(b"client_ip", request.data)

    def test_client_does_not_forward_unvalidated_ip(self):
        with mock.patch.object(api_client.urllib.request, "urlopen", return_value=FakeResponse({})) as send:
            api_client.login(email="test@example.invalid", password="synthetic", client_ip="not-an-ip")
        headers = {k.lower(): v for k, v in send.call_args.args[0].header_items()}
        self.assertNotIn("x-forwarded-for", headers)

#!/usr/bin/env python3
"""Envio de e-mail (services/mailer.py) — testes sem rede.

O que se protege aqui é a **conexão**, não o provedor: o defeito medido em
2026-11-29 foi o IPv6 desta rede derrubar o handshake do Gmail no meio, e o
`SMTPServerDisconnected` resultante não dizia qual etapa caiu.

Por isso:

* a conexão prefere IPv4;
* o nome do host volta a ser o SNI depois do `connect` (senão o certificado do
  Gmail não cobre o endereço IP);
* `starttls` acontece antes do login, e a conexão é fechada se a etapa falhar;
* nenhum backend levanta para o chamador — falha de e-mail vira `False` + log.
"""
from __future__ import annotations

import os
import socket
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from services import mailer

DESTINO = "destinatario@example.invalid"


class ConnectSmtpTests(unittest.TestCase):
    def test_prefers_ipv4_and_restores_the_hostname_for_sni(self):
        fake_server = mock.MagicMock()
        with mock.patch("services.mailer._first_ipv4", return_value="64.233.186.108"), \
             mock.patch("services.mailer.smtplib.SMTP", return_value=fake_server) as factory:
            server = mailer._connect_smtp("smtp.gmail.com", 587, mode="starttls")

        self.assertIs(server, fake_server)
        factory.assert_called_once_with(timeout=20)
        fake_server.connect.assert_called_once_with("64.233.186.108", 587)
        # O SNI tem de ser o nome, não o IP: o certificado cobre o nome.
        self.assertEqual(fake_server._host, "smtp.gmail.com")
        fake_server.starttls.assert_called_once()
        self.assertEqual(fake_server.ehlo.call_count, 2)

    def test_ssl_mode_uses_smtp_ssl_with_the_hostname(self):
        with mock.patch("services.mailer.smtplib.SMTP_SSL") as factory:
            mailer._connect_smtp("smtp.gmail.com", 465, mode="ssl")
        factory.assert_called_once()
        args, kwargs = factory.call_args
        self.assertEqual(args[:2], ("smtp.gmail.com", 465))
        self.assertIn("context", kwargs)

    def test_connection_is_closed_when_starttls_fails(self):
        fake_server = mock.MagicMock()
        fake_server.starttls.side_effect = OSError("caiu")
        with mock.patch("services.mailer._first_ipv4", return_value="64.233.186.108"), \
             mock.patch("services.mailer.smtplib.SMTP", return_value=fake_server):
            with self.assertRaises(OSError):
                mailer._connect_smtp("smtp.gmail.com", 587, mode="starttls")
        fake_server.close.assert_called_once()


class DeliveryNeverRaisesTests(unittest.TestCase):
    def _message(self) -> EmailMessage:
        message = EmailMessage()
        message["From"] = "home_shopper <no-reply@localhost>"
        message["To"] = "destinatario@example.invalid"
        message["Subject"] = "teste"
        message.set_content("corpo")
        return message

    def test_smtp_failure_returns_false_and_logs_without_leaking(self):
        with mock.patch.dict(
            "os.environ",
            {"MAIL_BACKEND": "smtp", "SMTP_HOST": "smtp.gmail.com", "SMTP_PORT": "587",
             "SMTP_USER": "remetente@example.invalid", "SMTP_PASSWORD": "senha-sintetica"},
            clear=False,
        ), mock.patch(
            "services.mailer._connect_smtp", side_effect=OSError("sem rota")
        ), self.assertLogs("services.mailer", level="ERROR") as logs:
            delivered = mailer._send(self._message())

        self.assertFalse(delivered)
        joined = "\n".join(logs.output)
        self.assertIn("falha ao enviar e-mail", joined)
        self.assertNotIn("senha-sintetica", joined)
        self.assertNotIn("remetente@example.invalid", joined)


class FirstIpv4Tests(unittest.TestCase):
    """O IPv4 preferido: resposta com endereço, falha de DNS e lista vazia."""

    def test_returns_the_first_ipv4_from_getaddrinfo(self):
        resposta = [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                     ("64.233.186.108", 0))]
        with mock.patch("services.mailer.socket.getaddrinfo", return_value=resposta) as resolver:
            self.assertEqual(mailer._first_ipv4("smtp.gmail.com"), "64.233.186.108")
        resolver.assert_called_once_with("smtp.gmail.com", None, socket.AF_INET, socket.SOCK_STREAM)

    def test_resolution_failure_or_empty_answer_is_none(self):
        with mock.patch("services.mailer.socket.getaddrinfo", side_effect=OSError("sem DNS")):
            self.assertIsNone(mailer._first_ipv4("smtp.gmail.com"))
        with mock.patch("services.mailer.socket.getaddrinfo", return_value=[]):
            self.assertIsNone(mailer._first_ipv4("smtp.gmail.com"))


class SmtpDeliveryTests(unittest.TestCase):
    """`_deliver_smtp`: host ausente recusa, usuário faz login, sem usuário não."""

    def _message(self) -> EmailMessage:
        message = EmailMessage()
        message["From"] = "home_shopper <no-reply@localhost>"
        message["To"] = "destinatario@example.invalid"
        message["Subject"] = "teste"
        message.set_content("corpo")
        return message

    def test_missing_host_fails_before_any_connection(self):
        with mock.patch.dict(os.environ, {"SMTP_HOST": ""}, clear=False), \
                mock.patch("services.mailer.smtplib.SMTP") as factory:
            with self.assertRaisesRegex(RuntimeError, "SMTP_HOST"):
                mailer._deliver_smtp(self._message())
        factory.assert_not_called()

    def test_user_logs_in_before_sending(self):
        server = mock.MagicMock()
        entregue = server.__enter__.return_value
        with mock.patch.dict(os.environ, {
            "SMTP_HOST": "smtp.example.invalid", "SMTP_PORT": "587",
            "SMTP_USER": "remetente@example.invalid", "SMTP_PASSWORD": "senha-sintetica",
            "SMTP_TLS": "starttls",
        }, clear=False), mock.patch("services.mailer._connect_smtp", return_value=server) as conectar:
            mailer._deliver_smtp(self._message())
        conectar.assert_called_once_with("smtp.example.invalid", 587, mode="starttls")
        server.__enter__.assert_called_once()
        entregue.login.assert_called_once_with("remetente@example.invalid", "senha-sintetica")
        entregue.send_message.assert_called_once()
        server.__exit__.assert_called_once()

    def test_without_user_no_login_is_attempted(self):
        server = mock.MagicMock()
        entregue = server.__enter__.return_value
        with mock.patch.dict(os.environ, {
            "SMTP_HOST": "smtp.example.invalid", "SMTP_PORT": "465", "SMTP_TLS": "ssl",
        }, clear=False), mock.patch("services.mailer._connect_smtp", return_value=server):
            os.environ.pop("SMTP_USER", None)
            mailer._deliver_smtp(self._message())
        entregue.login.assert_not_called()
        entregue.send_message.assert_called_once()

    def test_close_failure_does_not_mask_the_connect_failure(self):
        fake_server = mock.MagicMock()
        fake_server.starttls.side_effect = OSError("caiu no handshake")
        fake_server.close.side_effect = OSError("close também falhou")
        with mock.patch("services.mailer._first_ipv4", return_value="64.233.186.108"), \
                mock.patch("services.mailer.smtplib.SMTP", return_value=fake_server):
            with self.assertRaisesRegex(OSError, "caiu no handshake"):
                mailer._connect_smtp("smtp.gmail.com", 587, mode="starttls")
        fake_server.close.assert_called_once()


class AccountEmailBodiesTests(unittest.TestCase):
    """Os dois e-mails de conta: corpo, link, nome vazio e o retorno do `_send`."""

    def _enviar(self, funcao, **kwargs):
        from email import message_from_bytes
        from email.policy import default as default_policy

        with tempfile.TemporaryDirectory() as pasta:
            with mock.patch.dict(os.environ, {
                "MAIL_BACKEND": "file", "MAIL_DIR": pasta,
                "PUBLIC_APP_URL": "https://exemplo.invalid/hs/",
            }, clear=False):
                entregue = funcao(**kwargs)
            arquivos = list(Path(pasta).glob("*.eml"))
            self.assertEqual(len(arquivos), 1)
            mensagem = message_from_bytes(arquivos[0].read_bytes(), policy=default_policy)
            return entregue, mensagem, mensagem.get_content()

    def test_verification_email_carries_link_and_falls_back_to_ola(self):
        token = "c" * 40
        entregue, mensagem, texto = self._enviar(
            mailer.send_verification_email, to_email=DESTINO, name="  ", token=token)
        self.assertTrue(entregue)
        self.assertIn(f"https://exemplo.invalid/hs/auth/verify/{token}/", texto)
        self.assertIn("Olá, olá.", texto)
        self.assertIn("Confirme seu e-mail", mensagem["Subject"])
        self.assertEqual(mensagem["To"], DESTINO)

    def test_account_exists_email_greets_the_name(self):
        entregue, mensagem, texto = self._enviar(
            mailer.send_account_exists_email, to_email=DESTINO, name="Ana")
        self.assertTrue(entregue)
        self.assertIn("Olá, Ana.", texto)
        self.assertIn("já está cadastrado", texto)
        self.assertIn("Tentativa de cadastro", mensagem["Subject"])
        self.assertEqual(mensagem["To"], DESTINO)


if __name__ == "__main__":
    unittest.main()

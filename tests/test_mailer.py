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

import unittest
from email.message import EmailMessage
from unittest import mock

from services import mailer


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


if __name__ == "__main__":
    unittest.main()

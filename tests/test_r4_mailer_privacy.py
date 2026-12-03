"""R4: o e-mail de confirmação não pode vazar token para o log.

O próprio docstring de `services/mailer.py` promete: o token só existe no corpo,
nunca no log, e o backend padrão é `file`. O código fazia o contrário — default
`console` e `logger.info` com o corpo inteiro, token incluído. Um `MAIL_BACKEND`
desconhecido caía nesse mesmo caminho, e `SMTP_TLS` desconhecido virava conexão
sem TLS.
"""
import logging
import os
import tempfile
import unittest
from unittest import mock

from services import mailer

TOKEN = "b" * 64
DESTINO = "pessoa@example.invalid"


def mensagem():
    return mailer._build(DESTINO, "Confirme seu e-mail",
                         f"Abra o link: {mailer.verification_link(TOKEN)}")


class ConsolePrivacyTests(unittest.TestCase):
    def test_console_backend_does_not_log_body_or_destination(self):
        with mock.patch.dict(os.environ, {"MAIL_BACKEND": "console"}):
            with self.assertLogs(mailer.logger, level="INFO") as capturado:
                self.assertTrue(mailer._send(mensagem()))
        texto = "\n".join(capturado.output)
        self.assertNotIn(TOKEN, texto)
        self.assertNotIn(DESTINO, texto)


class DefaultBackendTests(unittest.TestCase):
    def test_default_backend_writes_a_file_instead_of_logging(self):
        with tempfile.TemporaryDirectory() as pasta:
            ambiente = {"MAIL_DIR": pasta}
            limpo = {k: v for k, v in os.environ.items() if k not in {"MAIL_BACKEND", "MAIL_DIR"}}
            with mock.patch.dict(os.environ, {**limpo, **ambiente}, clear=True):
                with self.assertNoLogs(mailer.logger, level="DEBUG"):
                    self.assertTrue(mailer._send(mensagem()))
            arquivos = list(os.scandir(pasta))
            self.assertEqual(len(arquivos), 1)


class UnknownConfigurationTests(unittest.TestCase):
    def test_unknown_backend_is_refused_and_does_not_log_the_body(self):
        with mock.patch.dict(os.environ, {"MAIL_BACKEND": "smtp2"}):
            with self.assertLogs(mailer.logger, level="ERROR") as capturado:
                self.assertFalse(mailer._send(mensagem()))
        texto = "\n".join(capturado.output)
        self.assertNotIn(TOKEN, texto)
        self.assertIn("MAIL_BACKEND", texto)

    def test_unknown_tls_mode_is_refused_instead_of_connecting_in_clear(self):
        with mock.patch.dict(os.environ, {"SMTP_HOST": "smtp.example.invalid",
                                          "SMTP_TLS": "talvez"}):
            with self.assertRaises(RuntimeError):
                mailer._deliver_smtp(mensagem())


class KnownTlsModesTests(unittest.TestCase):
    def test_supported_modes_are_accepted_by_the_validator(self):
        for modo in ("starttls", "ssl", "none"):
            self.assertEqual(mailer._normalize_tls_mode(modo), modo)

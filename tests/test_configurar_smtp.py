#!/usr/bin/env python3
"""`scripts/configurar_smtp.py` — o que ele não pode estragar.

Dois riscos concretos num script que reescreve o `.env` e fala com o Gmail:

* perder configuração existente ao gravar — aqui se prova que as outras chaves
  ficam intactas e que o arquivo continua em 0600;
* traduzir mal a recusa do Gmail — o caso real medido em 2026-11-29 foi senha
  de app digitada errada, e a mensagem tem de dizer isso, não
  "SMTPServerDisconnected".
"""
from __future__ import annotations

import smtplib
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import configurar_smtp as cfg  # noqa: E402


class WriteEnvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.id().replace(".", "_") + ".env")
        self.tmp.write_text(
            "DB_HOST=127.0.0.1\nMAIL_BACKEND=file\nDB_NAME=home_shopper\n",
            encoding="utf-8",
        )
        self.addCleanup(self.tmp.unlink, missing_ok=True)
        patcher = mock.patch.object(cfg, "ENV_PATH", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_replaces_existing_keys_and_keeps_the_rest(self):
        cfg._write_env(
            cfg._read_env(),
            {"MAIL_BACKEND": "smtp", "SMTP_HOST": "smtp.gmail.com",
             "SMTP_PORT": "587", "SMTP_TLS": "starttls",
             "SMTP_USER": "remetente@example.invalid",
             "SMTP_PASSWORD": "senha-sintetica", "MAIL_FROM": "x"},
        )
        content = self.tmp.read_text(encoding="utf-8")
        self.assertIn("MAIL_BACKEND=smtp", content)
        self.assertIn("DB_HOST=127.0.0.1", content, "chave de banco não pode se perder")
        self.assertIn("DB_NAME=home_shopper", content)
        self.assertEqual(content.count("MAIL_BACKEND="), 1, "não pode duplicar a chave")
        self.assertIn("SMTP_HOST=smtp.gmail.com", content)

    def test_file_stays_private(self):
        cfg._write_env(cfg._read_env(), {"MAIL_BACKEND": "smtp"})
        mode = stat.S_IMODE(self.tmp.stat().st_mode)
        self.assertEqual(mode, 0o600, "credencial em arquivo legível por outros usuários")


class SendTestErrorTests(unittest.TestCase):
    def test_wrong_app_password_is_explained(self):
        server = mock.MagicMock()
        server.login.side_effect = smtplib.SMTPAuthenticationError(
            535, b"5.7.8 Username and Password not accepted"
        )
        with mock.patch.object(cfg, "_connect_smtp", return_value=server):
            with self.assertRaises(RuntimeError) as ctx:
                cfg._send_test(host="smtp.gmail.com", port=587, mode="starttls",
                               user="remetente@example.invalid", password="errada",
                               sender="x", recipient="y")
        message = str(ctx.exception)
        self.assertIn("login recusado", message)
        self.assertIn("senha", message.lower())
        server.quit.assert_called_once()

    def test_network_failure_is_named_as_connection(self):
        with mock.patch.object(cfg, "_connect_smtp", side_effect=OSError("sem rota")):
            with self.assertRaises(RuntimeError) as ctx:
                cfg._send_test(host="smtp.gmail.com", port=587, mode="starttls",
                               user="remetente@example.invalid", password="x",
                               sender="x", recipient="y")
        self.assertIn("conexão/TLS", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

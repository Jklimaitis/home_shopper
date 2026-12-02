"""P4: link antigo não pode dizer "conta já confirmada" quando ela não está.

`app.verify_email` devolvia `already` para qualquer token já consumido, sem
olhar `users.email_verified_at`. Como o reenvio invalida o token anterior
marcando `used_at`, clicar no link velho anunciava confirmação concluída para
uma conta ainda não verificada — rótulo errado, com o login seguindo bloqueado.
"""
import os
import unittest
import uuid

import psycopg2

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test"


class VerifyEmailSemanticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        cls.conn = psycopg2.connect(cls.dsn)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            cls.conn.close()
            raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")
        cls.conn.rollback()

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        cls.conn.close()

    def setUp(self):
        self.conn.rollback()
        self.users = []

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                if self.users:
                    cur.execute("DELETE FROM email_verification WHERE user_id = ANY(%s::uuid[])",
                                (self.users,))
                    cur.execute("DELETE FROM users WHERE id = ANY(%s::uuid[])", (self.users,))

    def _user(self, verified: bool) -> str:
        user_id = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users (id, email, name, email_verified_at) "
                    "VALUES (%s, %s, 'Titular Sintetico', %s)",
                    (user_id, f"p4v-{uuid.uuid4().hex}@example.invalid",
                     "2026-12-01T00:00:00+00:00" if verified else None),
                )
        self.users.append(user_id)
        return user_id

    def _token(self, user_id: str, *, used: bool, expired: bool = False) -> str:
        fingerprint = uuid.uuid4().hex * 2  # 64 caracteres hexadecimais
        with self.conn:
            with self.conn.cursor() as cur:
                # `ck_email_verification_expiry` exige expiração depois da
                # criação; o caso expirado recua as duas marcas.
                cur.execute(
                    "INSERT INTO email_verification "
                    "(user_id, token_fingerprint, created_at, expires_at, used_at) "
                    "VALUES (%s, %s, "
                    "CASE WHEN %s THEN now() - interval '2 hours' ELSE now() END, "
                    "CASE WHEN %s THEN now() - interval '1 hour' ELSE now() + interval '1 day' END, "
                    "CASE WHEN %s THEN now() ELSE NULL END)",
                    (user_id, fingerprint, expired, expired, used),
                )
        return fingerprint

    def _verify(self, fingerprint: str):
        with self.conn.cursor() as cur:
            cur.execute("SELECT status, user_id FROM app.verify_email(%s)", (fingerprint,))
            status, user_id = cur.fetchone()
        self.conn.rollback()
        return status, None if user_id is None else str(user_id)

    def test_used_token_of_unverified_account_is_not_reported_as_confirmed(self):
        user_id = self._user(verified=False)
        fingerprint = self._token(user_id, used=True)
        status, returned = self._verify(fingerprint)
        self.assertEqual(status, "invalid")
        self.assertIsNone(returned)

    def test_used_token_of_verified_account_still_reports_already(self):
        user_id = self._user(verified=True)
        fingerprint = self._token(user_id, used=True)
        status, returned = self._verify(fingerprint)
        self.assertEqual(status, "already")
        self.assertEqual(returned, user_id)

    def test_fresh_token_verifies_the_account(self):
        user_id = self._user(verified=False)
        fingerprint = self._token(user_id, used=False)
        status, returned = self._verify(fingerprint)
        self.assertEqual(status, "verified")
        self.assertEqual(returned, user_id)

    def test_expired_token_keeps_its_own_status(self):
        user_id = self._user(verified=False)
        fingerprint = self._token(user_id, used=False, expired=True)
        status, returned = self._verify(fingerprint)
        self.assertEqual(status, "expired")
        self.assertEqual(returned, user_id)

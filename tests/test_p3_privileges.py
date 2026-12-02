"""P3: menor privilégio medido no cluster descartável, não em produção."""
import os
import unittest

import psycopg2


class P3PrivilegeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get("HS_INGEST_TEST_DSN")
        if not dsn:
            raise unittest.SkipTest("HS_INGEST_TEST_DSN descartável obrigatório")
        cls.conn = psycopg2.connect(dsn)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            assert cur.fetchone()[0].startswith("hs_ingest_test_")
        cls.conn.rollback()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def tearDown(self):
        self.conn.rollback()

    def test_application_cannot_issue_or_revoke_invites(self):
        with self.conn.cursor() as cur:
            for signature in ("app.create_registration_invite(text,text,text,interval)",
                              "app.revoke_registration_invite(text)"):
                with self.subTest(signature=signature):
                    cur.execute("SELECT has_function_privilege('hs_app', %s, 'EXECUTE')", (signature,))
                    self.assertFalse(cur.fetchone()[0])
                    cur.execute("SELECT has_function_privilege(current_user, %s, 'EXECUTE')", (signature,))
                    self.assertTrue(cur.fetchone()[0])

    def test_unused_mutations_are_not_granted(self):
        with self.conn.cursor() as cur:
            for table, privileges in (("users", ("INSERT", "UPDATE", "DELETE")),
                                      ("user_credentials", ("INSERT", "UPDATE", "DELETE")),
                                      ("retention_policy", ("INSERT", "UPDATE", "DELETE")),
                                      ("audit_log", ("UPDATE", "DELETE"))):
                for privilege in privileges:
                    with self.subTest(table=table, privilege=privilege):
                        cur.execute("SELECT has_table_privilege('hs_app', %s, %s)", (table, privilege))
                        self.assertFalse(cur.fetchone()[0])

    def test_login_registration_and_personal_review_keep_required_privileges(self):
        with self.conn.cursor() as cur:
            for signature in ("app.login_authenticate(text,text,text,text)",
                              "app.register_user(text,text,text,text,text,text,text)",
                              "app.verify_email(text)", "app.resend_verification(text,text,text)"):
                cur.execute("SELECT has_function_privilege('hs_app', %s, 'EXECUTE')", (signature,))
                self.assertTrue(cur.fetchone()[0], signature)
            for table, privilege in (("users", "SELECT"), ("staging_lines", "UPDATE"),
                                     ("catalog_write_requests", "INSERT"), ("audit_log", "INSERT")):
                cur.execute("SELECT has_table_privilege('hs_app', %s, %s)", (table, privilege))
                self.assertTrue(cur.fetchone()[0], (table, privilege))

    def test_database_itself_refuses_unneeded_user_update(self):
        try:
            with self.conn.cursor() as cur:
                cur.execute("SET LOCAL ROLE hs_app")
                with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                    cur.execute("UPDATE users SET name = name WHERE FALSE")
        finally:
            self.conn.rollback()

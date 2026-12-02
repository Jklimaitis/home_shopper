"""P3: limites 5/20 são atômicos no PostgreSQL descartável."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import threading
import unittest
import uuid

import psycopg2


class LoginAtomicityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get("HS_INGEST_TEST_DSN")
        if not cls.dsn:
            raise unittest.SkipTest("HS_INGEST_TEST_DSN descartável obrigatório")
        cls.conn = psycopg2.connect(cls.dsn)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            assert cur.fetchone()[0].startswith("hs_ingest_test_")
        cls.conn.rollback()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.prefix = "p3-race-" + uuid.uuid4().hex
        self.email = self.prefix + "@example.invalid"
        self.fingerprint = hashlib.sha256(self.email.encode()).hexdigest()

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM login_attempt WHERE source LIKE %s", (self.prefix + "%",))

    def seed_failures(self, count, *, source=None, fingerprint=None):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO login_attempt (principal_fingerprint, source, succeeded) "
                            "SELECT %s, %s, FALSE FROM generate_series(1, %s)",
                            (fingerprint or self.fingerprint, source or self.prefix, count))

    def race(self, *, different_principals=False):
        barrier = threading.Barrier(4)
        def attempt(index):
            conn = psycopg2.connect(self.dsn)
            try:
                with conn:
                    with conn.cursor() as cur:
                        cur.execute("SET LOCAL statement_timeout = '8s'")
                        barrier.wait(timeout=5)
                        email = f"{index}-{self.email}" if different_principals else self.email
                        cur.execute("SELECT status FROM app.login_authenticate(%s,%s,%s,%s)",
                                    (email, "synthetic-invalid", "synthetic-pepper", self.prefix))
                        return cur.fetchone()[0]
            finally:
                conn.close()
        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(attempt, range(4)))

    def test_parallel_fifth_failure_does_not_exceed_account_budget(self):
        self.seed_failures(4)
        results = self.race()
        self.assertEqual(results.count("denied"), 1, results)
        self.assertEqual(results.count("throttled"), 3, results)
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM login_attempt WHERE principal_fingerprint=%s AND NOT succeeded",
                        (self.fingerprint,))
            self.assertEqual(cur.fetchone()[0], 5)

    def test_parallel_twentieth_failure_does_not_exceed_origin_budget(self):
        self.seed_failures(19)
        results = self.race(different_principals=True)
        self.assertEqual(results.count("denied"), 1, results)
        self.assertEqual(results.count("throttled"), 3, results)
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM login_attempt WHERE source=%s AND NOT succeeded", (self.prefix,))
            self.assertEqual(cur.fetchone()[0], 20)

    def test_another_account_and_origin_keep_their_own_budget(self):
        self.seed_failures(5)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("SELECT status FROM app.login_authenticate(%s,%s,%s,%s)",
                            ("other-" + self.email, "synthetic-invalid", "synthetic-pepper", self.prefix + "-other"))
                self.assertEqual(cur.fetchone()[0], "denied")

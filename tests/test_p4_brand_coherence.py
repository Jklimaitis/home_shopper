"""P4: marca, status e origem andam juntos em toda escrita nova.

A constraint antiga aceitava `brand` preenchida com `brand_status` e
`brand_origem` nulos, então um produto entrava no catálogo com marca e sem
procedência. O legado existente (catálogo anterior à `db/026`) é preservado por
`NOT VALID`: a regra morde escrita nova, o dado antigo espera curadoria.
"""
import os
import unittest
import uuid

import psycopg2

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test"


class BrandCoherenceTests(unittest.TestCase):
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
        cls.criados = []

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        with cls.conn:
            with cls.conn.cursor() as cur:
                if cls.criados:
                    cur.execute("DELETE FROM products WHERE id = ANY(%s::uuid[])", (cls.criados,))
        cls.conn.close()

    def _insert(self, brand, status, origem):
        novo = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (id, name, brand, brand_status, brand_origem) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (novo, f"PRODUTO P4 {novo[:8]}", brand, status, origem),
                )
        self.criados.append(novo)
        return novo

    def test_brand_without_status_or_origin_is_rejected(self):
        self.conn.rollback()
        with self.assertRaises(psycopg2.errors.CheckViolation):
            self._insert("MARCA SEM PROCEDENCIA", None, None)
        self.conn.rollback()

    def test_sem_marca_cannot_carry_a_brand(self):
        self.conn.rollback()
        with self.assertRaises(psycopg2.errors.CheckViolation):
            self._insert("MARCA CONTRADITORIA", "sem_marca", None)
        self.conn.rollback()

    def test_com_marca_requires_brand_and_origin(self):
        self.conn.rollback()
        with self.assertRaises(psycopg2.errors.CheckViolation):
            self._insert(None, "com_marca", "informado")
        self.conn.rollback()

    def test_coherent_rows_are_accepted(self):
        self.conn.rollback()
        self.assertIsNotNone(self._insert("MARCA OK", "com_marca", "informado"))
        self.assertIsNotNone(self._insert(None, "sem_marca", None))
        self.assertIsNotNone(self._insert(None, "pendente", None))

"""P4: marca sem procedência é visível, não proibida.

A revisão sugeria exigir `brand_status`/`brand_origem` sempre que houver `brand`.
Medido antes de decidir: `brand_origem` sem `brand_status` já é impossível (0
linhas) e o estado realmente existente é marca sem procedência nenhuma, em 28
produtos do catálogo anterior à `db/026`. Proibir tornaria o legado
inescrevível e obrigaria a inventar origem; a lacuna fica visível na view para
a curadoria.
"""
import os
import unittest
import uuid

import psycopg2

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test"


class BrandUndeclaredViewTests(unittest.TestCase):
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

    def _na_view(self, product_id):
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM v_products_brand_undeclared WHERE id = %s",
                        (product_id,))
            total = cur.fetchone()[0]
        self.conn.rollback()
        return total

    def test_brand_without_provenance_appears_in_the_view(self):
        self.conn.rollback()
        legado = self._insert("MARCA SEM PROCEDENCIA", None, None)
        self.assertEqual(self._na_view(legado), 1)

    def test_declared_brand_is_not_listed(self):
        self.conn.rollback()
        declarada = self._insert("MARCA DECLARADA", "com_marca", "informado")
        self.assertEqual(self._na_view(declarada), 0)

    def test_product_without_brand_is_not_listed(self):
        self.conn.rollback()
        sem_marca = self._insert(None, "sem_marca", None)
        self.assertEqual(self._na_view(sem_marca), 0)

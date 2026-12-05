"""Matcher contra o PostgreSQL descartável do gate.

Os 19 testes de `test_matcher.py` usam dublê e provam a decisão; este prova o
**SQL**: nome canônico normalizado pela função do banco, apresentação na mesma
unidade de venda e o filtro de medida. É a classe de defeito que o dublê esconde
— divergência entre a consulta escrita e o schema real.
"""
import os
import unittest
import uuid

import psycopg2
import psycopg2.extras

from services.matcher import match_staging_line

DSN_ENV = "HS_INGEST_TEST_DSN"


class MatcherIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get(DSN_ENV)
        if not dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        cls.conn = psycopg2.connect(dsn, cursor_factory=psycopg2.extras.RealDictCursor)
        cls.criados: list[str] = []

    @classmethod
    def tearDownClass(cls):
        with cls.conn.cursor() as cur:
            for product_id in cls.criados:
                cur.execute("DELETE FROM presentations WHERE product_id = %s", (product_id,))
                cur.execute("DELETE FROM products WHERE id = %s", (product_id,))
        cls.conn.commit()
        cls.conn.close()

    def _produto(self, nome: str, quantidade, unidade, sale_unit="UN"):
        product_id = str(uuid.uuid4())
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO products (id, name, base_unit, category_id) VALUES (%s, %s, %s, NULL)",
                (product_id, nome, unidade),
            )
            cur.execute(
                "INSERT INTO presentations (product_id, factor_base, content_kind, "
                "content_quantity, content_unit, sale_unit_recognized) "
                "VALUES (%s, 1, 'FIXED', %s, %s, %s)",
                (product_id, quantidade, unidade, sale_unit),
            )
        self.conn.commit()
        self.criados.append(product_id)
        return product_id

    def test_exact_canonical_name_is_proposed_by_the_real_query(self):
        product_id = self._produto("BISCOITO SINTETICO 200 G", 200, "G")
        resultado = match_staging_line(self.conn, "BISCOITO SINTETICO 200G", sale_unit="UN")
        self.assertEqual(resultado.match_source, "DESCRIPTION")
        self.assertEqual(resultado.note.get("reason"), "exact_name")
        self.assertEqual(resultado.product_id, product_id)

    def test_measure_that_contradicts_the_coupon_is_filtered(self):
        """A frase aprendida aponta 500 g; o cupom imprime 200 g. Não propõe."""
        product_id = self._produto("BISC SINT PESADO", 500, "G")
        with self.conn.cursor() as cur:
            cur.execute("SELECT id FROM presentations WHERE product_id = %s", (product_id,))
            presentation_id = cur.fetchone()["id"]
            cur.execute(
                "INSERT INTO presentation_sources "
                "(presentation_id, store_id, sale_unit, description_raw, description_search) "
                "VALUES (%s, NULL, 'UN', 'BISC SINT PESADO 200G', 'bisc sint pesado 200g')",
                (presentation_id,),
            )
        self.conn.commit()

        resultado = match_staging_line(self.conn, "BISC SINT PESADO 200G", sale_unit="UN")
        self.assertEqual(resultado.match_source, "NONE")
        self.assertEqual(resultado.note.get("reason"), "measure_conflict")

    def test_name_in_another_sale_unit_is_not_proposed(self):
        self._produto("PAO SINTETICO FORMA", 500, "G", sale_unit="KG")
        resultado = match_staging_line(self.conn, "PAO SINTETICO FORMA", sale_unit="UN")
        self.assertEqual(resultado.match_source, "NONE")


if __name__ == "__main__":
    unittest.main()

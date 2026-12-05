"""Paridade entre `normalize_name` do Python e `app.normalize_name` do banco.

Duas implementações da MESMA regra divergem em silêncio se ninguém as confrontar.
Roda no banco descartável do gate (`HS_INGEST_TEST_DSN`); sem DSN, a classe é
pulada — e o gate reprova qualquer pulo, então essa cobertura não desaparece.
"""
import os
import unittest

import psycopg2

from services.catalog_curation import normalize_name

DSN_ENV = "HS_INGEST_TEST_DSN"

CASOS = [
    "",
    "   ",
    "  LEITE  Integral 1L  ",
    "CAROCO200G PCT",
    "BROCOLIS NINJA PU UN",
    "COBERTURA   GAROTO 500G",
    "ARROZ 5 KG",
    "1,5L DE AGUA",
    "PEITO DE FRANGO KG",
    "sab prot 85g macad",
    "QJ MUSS AURORA FR KG",
    "cafe 500g torrado",
]


class NormalizeNameParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dsn = os.environ.get(DSN_ENV)
        if not dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        cls.conn = psycopg2.connect(dsn)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.cur = self.conn.cursor()
        self.addCleanup(self.cur.close)

    def test_sql_and_python_normalise_the_same_way(self):
        for texto in CASOS:
            with self.subTest(texto=texto):
                self.cur.execute("SELECT app.normalize_name(%s) AS n", (texto,))
                no_banco = self.cur.fetchone()[0]
                self.assertEqual(no_banco, normalize_name(texto))

    def test_the_function_is_idempotent_on_every_stored_name(self):
        """Aplicar duas vezes não muda nada — é o que o índice de expressão exige.

        Nem todo nome do banco de teste nasceu da curadoria (o gate semeia fixtures),
        então a propriedade verificável é a idempotência, não a igualdade com o nome.
        """
        self.cur.execute(
            "SELECT count(*) FROM products "
            "WHERE app.normalize_name(app.normalize_name(name)) IS DISTINCT FROM app.normalize_name(name)"
        )
        self.assertEqual(self.cur.fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()

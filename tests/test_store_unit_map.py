"""Mapa de unidade opaca por CNPJ (db/041) no matcher — banco descartável.

Prova:
* o seed da migração (Carrefour/Atacadão) existe no banco limpo;
* rótulo opaco mapeado casa unidade reconhecida na camada 2 (mapeamento da
  loja) e na camada 3a (nome canônico idêntico);
* o mapa é por CNPJ: a mesma etiqueta sem mapeamento na outra loja não casa;
* rótulo opaco ainda não mapeado continua opaco (não vira unidade por acidente).
"""
from __future__ import annotations

import os
import unittest
import uuid
from decimal import Decimal

import psycopg2

from services.matcher import match_staging_line, normalize_text

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"


class StoreUnitMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        cls.conn = psycopg2.connect(cls.dsn)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            row = cur.fetchone()
            assert row is not None
            if not row[0].startswith(DB_PREFIX):
                cls.conn.close()
                raise RuntimeError(f"Refusing writes outside {DB_PREFIX}*")
        cls.conn.rollback()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.store_a, self.store_b = str(uuid.uuid4()), str(uuid.uuid4())
        self.prod, self.pres = str(uuid.uuid4()), str(uuid.uuid4())
        self.cnpj_a = f"{uuid.uuid4().int % 10**14:014d}"
        self.cnpj_b = f"{uuid.uuid4().int % 10**14:014d}"
        self.category = str(uuid.uuid4())
        self.prod_exact = str(uuid.uuid4())
        self.pres_exact = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stores(id,name,cnpj) VALUES(%s,'MAPA A',%s),(%s,'MAPA B',%s)",
                    (self.store_a, self.cnpj_a, self.store_b, self.cnpj_b),
                )
                cur.execute(
                    "INSERT INTO categories(id,name) VALUES(%s,%s)",
                    (self.category, f"Mapa cat {self.category[-8:]}"),
                )
                cur.execute(
                    "INSERT INTO products(id,name,category_id,base_unit) VALUES(%s,%s,%s,'UN'),"
                    "(%s,%s,%s,'UN')",
                    (self.prod, "PRODUTO MAPEADO", self.category,
                     self.prod_exact, "PRODUTO MAPA EXATO", self.category),
                )
                cur.execute(
                    "INSERT INTO presentations(id,product_id,factor_base,sale_unit_recognized) "
                    "VALUES(%s,%s,1,'UN'),(%s,%s,1,'UN')",
                    (self.pres, self.prod, self.pres_exact, self.prod_exact),
                )
                cur.execute(
                    "INSERT INTO presentation_sources(presentation_id,store_id,sale_unit,"
                    " description_raw,description_search,reviewed) "
                    "VALUES(%s,%s,'UN','PRODUTO MAPEADO',%s,TRUE),(%s,%s,'UN','PRODUTO MAPEADO',%s,TRUE)",
                    (self.pres, self.store_a, normalize_text("PRODUTO MAPEADO"),
                     self.pres, self.store_b, normalize_text("PRODUTO MAPEADO")),
                )
                cur.execute(
                    "INSERT INTO presentation_sources(presentation_id,store_id,sale_unit,"
                    " description_raw,description_search,reviewed) "
                    "VALUES(%s,%s,'UND9','PRODUTO OPAÇO',%s,TRUE)",
                    (self.pres, self.store_a, normalize_text("PRODUTO OPAÇO")),
                )
                cur.execute(
                    "INSERT INTO store_unit_map(store_cnpj,printed_unit,recognized_unit) "
                    "VALUES(%s,'UND9','UN')",
                    (self.cnpj_a,),
                )

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM store_unit_map WHERE store_cnpj IN (%s,%s)",
                            (self.cnpj_a, self.cnpj_b))
                cur.execute("DELETE FROM presentation_sources WHERE store_id IN (%s,%s)",
                            (self.store_a, self.store_b))
                cur.execute("DELETE FROM presentations WHERE product_id IN (%s,%s)",
                            (self.prod, self.prod_exact))
                cur.execute("DELETE FROM products WHERE id IN (%s,%s)",
                            (self.prod, self.prod_exact))
                cur.execute("DELETE FROM stores WHERE id IN (%s,%s)",
                            (self.store_a, self.store_b))
                cur.execute("DELETE FROM categories WHERE id=%s", (self.category,))

    def test_migration_seed_carries_known_emitters(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT printed_unit, recognized_unit::text FROM store_unit_map "
                "WHERE store_cnpj='45543915005060' ORDER BY 1"
            )
            self.assertEqual(cur.fetchall(), [("KG9", "KG"), ("UN9", "UN")])
            cur.execute(
                "SELECT recognized_unit::text FROM store_unit_map "
                "WHERE store_cnpj='75315333022692' AND printed_unit='UND9'"
            )
            self.assertEqual(cur.fetchone(), ("UN",))

    def test_mapped_opaque_unit_matches_learned_description(self):
        result = match_staging_line(
            self.conn, raw_description="PRODUTO MAPEADO", store_id=self.store_a,
            sale_unit="UND9", barcode=None,
        )
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(str(result.presentation_id), self.pres)
        self.assertEqual(result.note, {"reason": "description", "confidence": 0.9})

    def test_same_label_without_mapping_in_other_store_stays_opaque(self):
        result = match_staging_line(
            self.conn, raw_description="PRODUTO MAPEADO", store_id=self.store_b,
            sale_unit="UND9", barcode=None,
        )
        self.assertEqual(result.match_source, "NONE")
        self.assertIsNone(result.presentation_id)

    def test_learned_mapping_with_raw_opaque_label_matches_normalized_line(self):
        result = match_staging_line(
            self.conn, raw_description="PRODUTO OPAÇO", store_id=self.store_a,
            sale_unit="UN", barcode=None,
        )
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(str(result.presentation_id), self.pres)

    def test_exact_name_layer_uses_mapped_unit(self):
        result = match_staging_line(
            self.conn, raw_description="PRODUTO MAPA EXATO", store_id=self.store_a,
            sale_unit="UND9", barcode=None,
        )
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(result.note, {"reason": "exact_name", "confidence": 0.8})

    def test_unmapped_opaque_label_does_not_match_exact_name_layer(self):
        result = match_staging_line(
            self.conn, raw_description="PRODUTO MAPA EXATO", store_id=self.store_a,
            sale_unit="BDJ8", barcode=None,
        )
        self.assertEqual(result.match_source, "NONE")


if __name__ == "__main__":
    unittest.main()

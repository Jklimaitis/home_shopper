"""Confirmação determinística na ingestão e no lote de sugestões (regra 2026-12-15).

Banco descartável apenas; dados sintéticos. O que se prova:

* `auto_confirm_reason` aceita só GTIN declarado (`barcode_declared`) e
  descrição com mapeamento da loja (`description`, 0.9) — nunca o código da
  loja que passou no GS1 nem o nome canônico idêntico (`exact_name`, 0.8);
* `insert_staging_lines` confirma sozinho esses dois casos e mantém os demais
  em PENDING;
* linha que a validação de medida recusa (conflito explícito ou aviso de
  truncamento) NÃO é confirmada automaticamente: fica PENDING com a proposta;
* `confirm_pending_proposals` confirma em lote só linhas pendentes com vínculo
  proposto, mantém as demais e isola a linha recusada pela validação.
"""
from __future__ import annotations

import json
import os
import unittest
import uuid
from decimal import Decimal
from unittest.mock import patch

import psycopg2

from scripts.ingest_receipt import insert_staging_lines, insert_staging_receipt, parse_note
from services.consolidation import (
    auto_confirm_reason,
    confirm_pending_proposals,
)

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"


def _ean13(body12: str) -> str:
    """Completa 12 dígitos com o dígito verificador EAN-13."""
    digits = [int(c) for c in body12]
    total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits))
    check = (10 - (total % 10)) % 10
    return body12 + str(check)


class AutoConfirmPolicyTests(unittest.TestCase):
    def test_declared_gtin_is_eligible(self):
        note = json.dumps({"reason": "barcode_declared", "confidence": 1.0, "source_field": "gtin"})
        self.assertTrue(auto_confirm_reason("BARCODE", note))

    def test_store_code_barcode_candidate_is_not_eligible(self):
        note = json.dumps({
            "reason": "gtin_candidate_from_store_code",
            "source_field": "store_code",
            "validation": "gs1_mod10",
        })
        self.assertIsNone(auto_confirm_reason("BARCODE", note))

    def test_learned_description_is_eligible_and_exact_name_is_not(self):
        learned = json.dumps({"reason": "description", "confidence": 0.9})
        self.assertTrue(auto_confirm_reason("DESCRIPTION", learned))
        exact = json.dumps({"reason": "exact_name", "confidence": 0.8})
        self.assertIsNone(auto_confirm_reason("DESCRIPTION", exact))
        self.assertIsNone(auto_confirm_reason("DESCRIPTION", json.dumps({"reason": "ambiguous_name"})))

    def test_invalid_or_missing_note_is_not_eligible(self):
        self.assertIsNone(auto_confirm_reason(None, None))
        self.assertIsNone(auto_confirm_reason("BARCODE", "not json"))
        self.assertIsNone(auto_confirm_reason("NONE", json.dumps({"reason": "no_match"})))

    def test_note_that_is_not_a_json_object_is_not_eligible(self):
        self.assertIsNone(auto_confirm_reason("BARCODE", json.dumps(["gtin"])))

    def test_barcode_rule_requires_the_gtin_as_source_field(self):
        note = json.dumps({"reason": "barcode_declared", "source_field": "store_code"})
        self.assertIsNone(auto_confirm_reason("BARCODE", note))

    def test_learned_description_requires_confidence_nine_tenths(self):
        note = json.dumps({"reason": "description", "confidence": 0.8})
        self.assertIsNone(auto_confirm_reason("DESCRIPTION", note))

    def test_unknown_source_with_a_registered_rule_falls_through_to_none(self):
        from services import consolidation

        with patch.dict(consolidation.AUTO_CONFIRM_RULES,
                        {("OTHER", "motivo"): "rótulo"}):
            note = json.dumps({"reason": "motivo"})
            self.assertIsNone(auto_confirm_reason("OTHER", note))


class AutoConfirmIntegrationTests(unittest.TestCase):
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
        self.ids = {name: str(uuid.uuid4()) for name in (
            "user", "store", "category", "prod_gtin", "prod_desc", "prod_exact",
            "prod_conflict", "prod_warn",
            "pres_gtin", "pres_desc", "pres_exact", "pres_conflict", "pres_warn",
        )}
        self.cnpj = f"{uuid.uuid4().int % 10**14:014d}"
        self.gtin = _ean13("789" + f"{uuid.uuid4().int % 10**9:09d}")
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users(id,name,email) VALUES(%s,'Auto test',%s)",
                    (self.ids["user"], self.ids["user"] + "@example.invalid"),
                )
                cur.execute(
                    "INSERT INTO stores(id,name,cnpj) VALUES(%s,'AUTO STORE',%s)",
                    (self.ids["store"], self.cnpj),
                )
                cur.execute(
                    "INSERT INTO categories(id,name) VALUES(%s,%s)",
                    (self.ids["category"], f"Auto cat {self.ids['category'][-8:]}"),
                )
                cur.execute(
                    "INSERT INTO products(id,name,category_id,base_unit) VALUES(%s,'PRODUTO GTIN',%s,'UN')",
                    (self.ids["prod_gtin"], self.ids["category"]),
                )
                cur.execute(
                    "INSERT INTO products(id,name,category_id,base_unit) VALUES(%s,'PRODUTO APRENDIDO',%s,'UN')",
                    (self.ids["prod_desc"], self.ids["category"]),
                )
                cur.execute(
                    "INSERT INTO products(id,name,category_id,base_unit) VALUES(%s,'PRODUTO NOME EXATO',%s,'UN')",
                    (self.ids["prod_exact"], self.ids["category"]),
                )
                cur.execute(
                    "INSERT INTO products(id,name,category_id,base_unit) VALUES(%s,'PRODUTO CONFLITO',%s,'G')",
                    (self.ids["prod_conflict"], self.ids["category"]),
                )
                cur.execute(
                    "INSERT INTO products(id,name,category_id,base_unit) VALUES(%s,'PRODUTO AVISO',%s,'G')",
                    (self.ids["prod_warn"], self.ids["category"]),
                )
                cur.execute(
                    "INSERT INTO presentations(id,product_id,factor_base,sale_unit_recognized) VALUES(%s,%s,1,'UN')",
                    (self.ids["pres_gtin"], self.ids["prod_gtin"]),
                )
                cur.execute(
                    "INSERT INTO presentations(id,product_id,factor_base,sale_unit_recognized) VALUES(%s,%s,1,'UN')",
                    (self.ids["pres_desc"], self.ids["prod_desc"]),
                )
                cur.execute(
                    "INSERT INTO presentations(id,product_id,factor_base,sale_unit_recognized) VALUES(%s,%s,1,'UN')",
                    (self.ids["pres_exact"], self.ids["prod_exact"]),
                )
                cur.execute(
                    "INSERT INTO presentations(id,product_id,factor_base,sale_unit_recognized,"
                    " content_kind,content_quantity,content_unit,multipack_quantity) "
                    "VALUES(%s,%s,500,'UN','FIXED',500,'G',3)",
                    (self.ids["pres_conflict"], self.ids["prod_conflict"]),
                )
                cur.execute(
                    "INSERT INTO presentations(id,product_id,factor_base,sale_unit_recognized,"
                    " content_kind,content_quantity,content_unit,multipack_quantity) "
                    "VALUES(%s,%s,480,'UN','FIXED',480,'G',30)",
                    (self.ids["pres_warn"], self.ids["prod_warn"]),
                )
                cur.execute(
                    "INSERT INTO presentation_identifiers(presentation_id,gtin,reviewed) VALUES(%s,%s,TRUE)",
                    (self.ids["pres_gtin"], self.gtin),
                )
                cur.execute(
                    "INSERT INTO presentation_sources(presentation_id,store_id,sale_unit,"
                    " description_raw,description_search,reviewed) VALUES(%s,%s,'UN',%s,%s,TRUE)",
                    (self.ids["pres_desc"], self.ids["store"], "PRODUTO APRENDIDO", "produto aprendido"),
                )
                cur.execute(
                    "INSERT INTO presentation_sources(presentation_id,store_id,sale_unit,"
                    " description_raw,description_search,reviewed) VALUES(%s,%s,'UN',%s,%s,TRUE)",
                    (self.ids["pres_conflict"], self.ids["store"], "ITEM C/2 500G", "item c/2 500g"),
                )
                cur.execute(
                    "INSERT INTO presentation_sources(presentation_id,store_id,sale_unit,"
                    " description_raw,description_search,reviewed) VALUES(%s,%s,'UN',%s,%s,TRUE)",
                    (self.ids["pres_warn"], self.ids["store"], "CHOC GAR BAT LEITE C/3", "choc gar bat leite c/3"),
                )
        self.receipts: list[str] = []

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                for rid in self.receipts:
                    cur.execute("DELETE FROM staging_lines WHERE receipt_id=%s", (rid,))
                    cur.execute("DELETE FROM staging_receipts WHERE id=%s", (rid,))
                cur.execute("DELETE FROM presentation_sources WHERE store_id=%s", (self.ids["store"],))
                cur.execute("DELETE FROM presentations WHERE product_id = ANY(%s::uuid[])",
                            ([self.ids[k] for k in self.ids if k.startswith("prod_")],))
                cur.execute("DELETE FROM products WHERE category_id=%s", (self.ids["category"],))
                cur.execute("DELETE FROM stores WHERE id=%s", (self.ids["store"],))
                cur.execute("DELETE FROM categories WHERE id=%s", (self.ids["category"],))
                cur.execute("DELETE FROM users WHERE id=%s", (self.ids["user"],))

    def _ingest(self, items: list[dict]) -> tuple[str, dict]:
        note = parse_note({
            "header": {
                "store_cnpj": self.cnpj,
                "store_name": "AUTO STORE",
                "source_ref": f"auto-{uuid.uuid4().hex}",
                "issued_at": "2026-12-15",
                "total_gross": "100.00",
                "discount_total": "0",
                "amount_paid": "100.00",
            },
            "items": items,
        })
        with self.conn:
            rid = insert_staging_receipt(self.conn, note, self.ids["user"], "IMPORT")
            stats = insert_staging_lines(self.conn, rid, note["items"])
        self.receipts.append(str(rid))
        return str(rid), stats

    def _rows(self, receipt_id: str):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT line_no, sale_unit, review_state, reviewed, match_source, match_note "
                "FROM staging_lines WHERE receipt_id=%s ORDER BY line_no",
                (receipt_id,),
            )
            return cur.fetchall()

    def _item(self, line_no: int, description: str, *, unit="UN", price="10.00",
              qty="1", code=None, gtin=None) -> dict:
        item = {
            "line_no": line_no,
            "description_raw": description,
            "store_code": code,
            "sale_unit": unit,
            "quantity": qty,
            "unit_price": price,
            "line_total": price if qty == "1" else "0",
            "discount_line": "0",
        }
        if gtin is not None:
            item["gtin"] = gtin
        return item

    def test_declared_gtin_is_confirmed_on_ingest(self):
        rid, stats = self._ingest([
            self._item(1, "PRODUTO GTIN", gtin=self.gtin),
        ])
        row = self._rows(rid)[0]
        self.assertEqual(row[2:5], ("CONFIRMED", True, "BARCODE"))
        self.assertIn("confirmado automaticamente (GTIN declarado)", row[5])
        self.assertEqual(stats["AUTO_CONFIRMED"], 1)

    def test_store_code_barcode_candidate_stays_pending(self):
        rid, stats = self._ingest([
            self._item(1, "PRODUTO GTIN", code=self.gtin),
        ])
        row = self._rows(rid)[0]
        self.assertEqual(row[4], "BARCODE")
        self.assertEqual(row[2:4], ("PENDING", False))
        self.assertEqual(stats["AUTO_CONFIRMED"], 0)

    def test_learned_description_is_confirmed_and_exact_name_stays_pending(self):
        rid, stats = self._ingest([
            self._item(1, "PRODUTO APRENDIDO"),
            self._item(2, "PRODUTO NOME EXATO"),
        ])
        learned, exact = self._rows(rid)
        self.assertEqual(learned[4], "DESCRIPTION")
        self.assertEqual(learned[2:4], ("CONFIRMED", True))
        self.assertIn("descricao aprendida da loja", learned[5])
        self.assertEqual(exact[4], "DESCRIPTION")
        self.assertEqual(json.loads(exact[5])["reason"], "exact_name")
        self.assertEqual(exact[2:4], ("PENDING", False))
        self.assertEqual(stats["AUTO_CONFIRMED"], 1)

    def test_measure_conflict_line_stays_pending(self):
        rid, stats = self._ingest([
            self._item(1, "ITEM C/2 500G"),
        ])
        row = self._rows(rid)[0]
        self.assertEqual(row[4], "DESCRIPTION")
        self.assertEqual(row[2:4], ("PENDING", False))
        self.assertEqual(stats["AUTO_CONFIRMED"], 0)

    def test_truncated_count_warning_line_stays_pending(self):
        length = len("CHOC GAR BAT LEITE C/3")
        self.assertGreaterEqual(length, 12)
        rid, stats = self._ingest([
            self._item(1, "CHOC GAR BAT LEITE C/3"),
            self._item(2, "CHOC GAR BAT LEITE C/3"),
        ])
        rows = self._rows(rid)
        self.assertEqual([r[2] for r in rows], ["PENDING", "PENDING"])
        self.assertEqual(stats["AUTO_CONFIRMED"], 0)

    def test_bulk_confirm_confirms_only_proposed_and_skips_conflict(self):
        # Três linhas pendentes: uma proposta válida, uma com conflito de medida
        # e uma sem proposta. O lote confirma só a primeira e informa o resto.
        receipt2 = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_receipts(id,user_id,source,source_ref,store_id,status,"
                    " issued_at,total_gross,discount_total,amount_paid) "
                    "VALUES(%s,%s,'IMPORT',%s,%s,'IN_REVIEW','2026-12-15',30,0,30)",
                    (receipt2, self.ids["user"], f"bulk-{uuid.uuid4().hex}",
                     self.ids["store"]),
                )
        self.receipts.append(receipt2)

        def add_line(line_no, desc, pres, prod, match_note):
            lid = str(uuid.uuid4())
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO staging_lines(id,receipt_id,line_no,description_raw,"
                        " sale_unit,quantity,unit_price,discount_line,line_total,"
                        " product_id,presentation_id,match_source,match_note,"
                        " reviewed,review_state,discarded) "
                        "VALUES(%s,%s,%s,%s,'UN',1,10,0,10,%s,%s,'DESCRIPTION',%s,FALSE,'PENDING',FALSE)",
                        (lid, receipt2, line_no, desc, prod, pres, json.dumps(match_note)),
                    )
            return lid

        add_line(1, "PRODUTO APRENDIDO", self.ids["pres_desc"],
                 self.ids["prod_desc"], {"reason": "description", "confidence": 0.9})
        add_line(2, "ITEM C/2 500G", self.ids["pres_conflict"],
                 self.ids["prod_conflict"], {"reason": "description", "confidence": 0.9})
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_lines(id,receipt_id,line_no,description_raw,"
                    " sale_unit,quantity,unit_price,discount_line,line_total,"
                    " match_source,match_note,reviewed,review_state,discarded) "
                    "VALUES(%s,%s,3,'SEM PROPOSTA','UN',1,10,0,10,'NONE',%s,FALSE,'PENDING',FALSE)",
                    (str(uuid.uuid4()), receipt2, json.dumps({"reason": "no_match"})),
                )
        with self.conn:
            result = confirm_pending_proposals(
                self.conn, receipt2, actor_user_id=self.ids["user"]
            )
        self.assertEqual(result["confirmed_lines"], 1)
        self.assertEqual(result["conflict_lines"], 1)
        self.assertEqual(result["remaining_pending_lines"], 2)
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT id, review_state, reviewed, match_note FROM staging_lines "
                "WHERE receipt_id=%s ORDER BY line_no", (receipt2,)
            )
            rows = cur.fetchall()
        self.assertEqual(rows[0][1:3], ("CONFIRMED", True))
        self.assertIn("confirmado em lote", rows[0][3])
        self.assertEqual(rows[1][1:3], ("PENDING", False))
        self.assertEqual(rows[2][1:3], ("PENDING", False))

if __name__ == "__main__":
    unittest.main()

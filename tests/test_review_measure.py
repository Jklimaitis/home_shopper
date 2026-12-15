"""P2: medida explícita incompatível não decide nem ensina o matcher.

Só usa o PostgreSQL descartável do gate. Nenhum acesso ao .env privado.
"""
import unittest
import os
from unittest.mock import patch
from decimal import Decimal

from services.presentation import validate_receipt_measure, truncation_width
from test_api_catalog_options import load_app, Recorder, request, PROD_A, PRES_A

from test_consolidation import ConsolidationTestBase
from services.consolidation import apply_review_decision


class ReviewMeasureTests(ConsolidationTestBase):
    PRODUCT = "33333333-3333-3333-3333-333333333333"
    PRESENTATION = "55555555-5555-5555-5555-555555555555"  # 5000 G

    def setUp(self):
        super().setUp()
        admin = patch.dict(os.environ, {"CATALOG_ADMIN_USER_IDS": self.user})
        admin.start()
        self.addCleanup(admin.stop)

    def test_vigor_style_400g_cannot_point_to_200g(self):
        import uuid
        receipt = self.make_receipt()
        line = self.make_line(receipt, 1, description="REQUEIJAO SINTETICO 400G")
        presentation = str(uuid.uuid4())
        try:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO presentations (id, product_id, factor_base, content_kind, "
                    "content_quantity, content_unit, sale_unit_recognized) "
                    "VALUES (%s, %s, 200, 'FIXED', 200, 'G', 'UN')",
                    (presentation, self.PRODUCT),
                )
            with self.assertRaisesRegex(ValueError, "400 G.*200 G"):
                apply_review_decision(self.conn, line, "CONFIRMED", product_id=self.PRODUCT,
                                      presentation_id=presentation, actor_user_id=self.user)
            self.assertEqual(self.fetch_line(line)[0], "PENDING")
        finally:
            self.conn.rollback()

    def test_equivalent_size_can_be_confirmed_and_learned(self):
        import uuid
        phrase = f"ARROZ SINTETICO {uuid.uuid4().hex} 5KG"
        receipt = self.make_receipt()
        line = self.make_line(receipt, 1, description=phrase)
        try:
            result = apply_review_decision(
                self.conn, line, "CONFIRMED", product_id=self.PRODUCT,
                presentation_id=self.PRESENTATION, actor_user_id=self.user,
            )
            self.assertEqual(result["review_state"], "CONFIRMED")
            self.assertTrue(result["description_learned"])
            with self.conn.cursor() as cur:
                cur.execute("SELECT presentation_id FROM presentation_sources WHERE description_raw=%s",
                            (phrase,))
                self.assertEqual(str(cur.fetchone()[0]), self.PRESENTATION)
        finally:
            self.conn.rollback()

    def test_wrong_size_is_refused_before_deciding_or_learning(self):
        receipt = self.make_receipt()
        line = self.make_line(receipt, 1, description="ARROZ SINTETICO 1KG")
        before = self.fetch_line(line)
        with self.conn:
            with self.assertRaisesRegex(ValueError, "medida.*1000 G.*5000 G"):
                apply_review_decision(
                    self.conn, line, "CONFIRMED", product_id=self.PRODUCT,
                    presentation_id=self.PRESENTATION, actor_user_id=self.user,
                )
        # A recusa ocorre ANTES de escrever, mesmo quando o chamador captura
        # ValueError e confirma sua transação (como o script de curadoria).
        self.assertEqual(self.fetch_line(line), before)
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM presentation_sources "
                        "WHERE description_raw = 'ARROZ SINTETICO 1KG'")
            self.assertEqual(cur.fetchone()[0], 0)


class MeasureParsingTests(unittest.TestCase):
    def validate(self, description, **kwargs):
        params = dict(content_kind="FIXED", content_quantity=Decimal("500"),
                      content_unit="G")
        params.update(kwargs)
        return validate_receipt_measure(description, **params)

    def test_unit_multipack_does_not_flatten_packages_and_individual_content(self):
        with self.assertRaisesRegex(ValueError, "multipack"):
            self.validate("GUARDANAPO 2X100UN", content_quantity=100, content_unit="UN")
        self.validate("GUARDANAPO 2X100UN", content_quantity=100, content_unit="UN",
                      multipack_quantity=2)
        self.validate("GUARDANAPO C/2 100UN", content_quantity=100, content_unit="UN",
                      multipack_quantity=2)

    def test_matching_multipack_keeps_individual_measure(self):
        self.validate("KIT 2X500G", multipack_quantity=2)
        self.validate("KIT 2 × 0,5KG", multipack_quantity=2)
        self.validate("PAPEL C/3", content_quantity=1, content_unit="UN", multipack_quantity=3)

    def test_content_dimension_must_match(self):
        with self.assertRaisesRegex(ValueError, "500 ML.*500 G"):
            self.validate("PRODUTO 500ML")

    def test_explicit_multipack_cannot_point_to_single_package(self):
        with self.assertRaisesRegex(ValueError, "multipack"):
            self.validate("KIT SINTETICO 2X500G")

    def test_explicit_count_cannot_point_to_other_count(self):
        with self.assertRaisesRegex(ValueError, "multipack"):
            self.validate("PAPEL SINTETICO C/2", content_quantity=1,
                          content_unit="UN", multipack_quantity=3)

    def test_additive_kits_do_not_collapse_equal_measures(self):
        for phrase, pack in (("KIT 500G + 500G", None), ("KIT 2X500G + 500G", 2),
                             ("KIT 500G E 500G", 2)):
            with self.subTest(phrase=phrase):
                with self.assertRaisesRegex(ValueError, "kit"):
                    self.validate(phrase, multipack_quantity=pack)

    def test_multiple_different_measures_require_review_not_a_guess(self):
        with self.assertRaisesRegex(ValueError, "medidas diferentes"):
            self.validate("KIT SINTETICO 500G + 200G")

    def test_equivalent_units_and_decimal_comma(self):
        for description in ("ARROZ 0,5KG", "ARROZ 0.5 KG", "ARROZ 500GR.", "ARROZ 500 g"):
            with self.subTest(description=description):
                self.validate(description)
        self.validate("LEITE 1,5L", content_quantity=1500, content_unit="ML")

    def test_capacity_does_not_hide_explicit_pack_count(self):
        with self.assertRaisesRegex(ValueError, "multipack"):
            self.validate("POTE 2X530ML", content_quantity=1, content_unit="UN")
        self.validate("POTE 2X530ML", content_quantity=1, content_unit="UN", multipack_quantity=2)
        self.validate("POTE 530ML", content_quantity=1, content_unit="UN")

    def test_capacity_is_not_content_or_pack_count(self):
        self.validate("POTE SINTETICO 530ML", content_quantity=1, content_unit="UN")
        self.validate("SACO 100LT C/13", content_quantity=1, content_unit="UN",
                      multipack_quantity=13)

    def test_count_cut_by_the_printed_column_is_a_warning_not_a_conflict(self):
        """O cupom do Pirueta corta a descrição em 24 caracteres: `C/30` vira `C/3`.

        Nota real de 2026-12-04, linha 20: `CHOC GAR BATON LEITE C/3`, produto de
        30 unidades (480 g / 16 g). Sem essa evidência, a mesma frase é uma
        contagem completa e a recusa é a resposta certa.
        """
        cortada = "CHOC GAR BATON LEITE C/3"
        self.assertEqual(len(cortada), 24)  # a largura medida na nota
        avisos = self.validate(cortada, content_quantity=30, content_unit="UN",
                               description_width=24)
        self.assertEqual(len(avisos), 1)
        self.assertIn("pode estar cortado", avisos[0])

    def test_same_phrase_without_the_column_evidence_still_refuses(self):
        with self.assertRaisesRegex(ValueError, "multipack"):
            self.validate("CHOC GAR BATON LEITE C/3", content_quantity=30, content_unit="UN")

    def test_count_before_the_column_end_is_not_a_cut(self):
        with self.assertRaisesRegex(ValueError, "multipack"):
            self.validate("PAPEL C/2 SINTETICO", content_quantity=1, content_unit="UN",
                          multipack_quantity=3, description_width=24)

    def test_variable_weight_or_missing_measure_stays_reviewable(self):
        self.validate("BIFE KG", content_kind="VARIABLE", content_quantity=None)
        self.validate("ARROZ SINTETICO")

    def test_unit_suffix_is_not_partially_read(self):
        self.validate("FORMULA 500GOLD")
        self.validate("ALIMENTO 500LIGHT")


class PresentationLabelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = load_app(Recorder())

    def test_suggestion_shows_individual_content_pack_and_total(self):
        label = self.api._staging_presentation_label({
            "content_quantity": Decimal("500"), "content_unit": "G",
            "multipack_quantity": 2, "sale_unit_recognized": "UN",
        })
        self.assertEqual(label, "2 × 500 G (total 1000 G) · venda: UN")

    def test_suggestion_uses_recognized_unit_not_receipt_alias(self):
        label = self.api._staging_presentation_label({
            "content_kind": "VARIABLE", "content_quantity": None,
            "content_unit": None, "sale_unit_recognized": "KG", "sale_unit": "PC",
        })
        self.assertEqual(label, "vendido por peso (kg)")

    def test_catalog_search_has_same_multipack_label_as_suggestion(self):
        row = {"product_id": PROD_A, "product_name": "PAPEL SINTETICO", "brand": None,
               "base_unit": "UN", "presentation_id": PRES_A, "total_matched": 1,
               "content_quantity": 1, "content_unit": "UN", "factor_base": 13,
               "multipack_quantity": 13, "sale_unit_recognized": "UN", "content_kind": "FIXED"}
        api = load_app(Recorder([row]))
        status, body = request(api, "/catalog/options", query_string=b"q=papel")
        self.assertEqual(status, 200)
        self.assertEqual(body["options"][0]["presentation_label"],
                         "13 × 1 UN (total 13 UN) · venda: UN")
        self.assertEqual(body["options"][0]["presentation_label"],
                         api._staging_presentation_label(row))


class TruncationWidthTests(unittest.TestCase):
    def test_width_needs_repetition_and_a_plausible_column(self):
        self.assertEqual(truncation_width([24] * 17 + [20, 18, 24, 24]), 24)
        self.assertIsNone(truncation_width([24]))            # linha única no máximo
        self.assertIsNone(truncation_width([24, 20, 19]))    # o máximo não se repete
        self.assertIsNone(truncation_width([]))
        self.assertIsNone(truncation_width([11, 11]))        # curto demais para coluna
        self.assertEqual(truncation_width([42, 42, 30]), 42)


class PresentationBranchesTests(unittest.TestCase):
    """Os ramos de `validate_receipt_measure` que nenhum teste executava."""

    def validate(self, description, **kwargs):
        params = dict(content_kind="FIXED", content_quantity=Decimal("500"),
                      content_unit="G")
        params.update(kwargs)
        return validate_receipt_measure(description, **params)

    def test_declared_measures_accepts_pack_prefix_and_kg(self):
        from services.presentation import declared_measures

        self.assertEqual(declared_measures("2X500G"), [(Decimal("500"), "G")])
        self.assertEqual(declared_measures("ARROZ 5KG"), [(Decimal("5000"), "G")])

    def test_unit_count_must_match_the_multipack(self):
        with self.assertRaisesRegex(ValueError, "multipack"):
            self.validate("3UN 500G", content_quantity=500, content_unit="G",
                          multipack_quantity=2)

    def test_unit_count_equal_to_the_multipack_is_not_a_rival_measure(self):
        self.assertEqual(
            self.validate("2UN 500G", content_quantity=500, content_unit="G",
                          multipack_quantity=2),
            [],
        )

    def test_bare_unit_count_declares_total_pieces(self):
        # 6UN = 3 por pacote x 2 pacotes: conta as peças totais, não recusa.
        self.assertEqual(
            self.validate("CAIXA 6UN", content_quantity=3, content_unit="UN",
                          multipack_quantity=2),
            [],
        )

    def test_two_different_measures_without_kit_or_plus_are_refused(self):
        with self.assertRaisesRegex(ValueError, "medidas diferentes"):
            self.validate("ARROZ 500G 400G", content_quantity=500, content_unit="G")


if __name__ == "__main__":
    unittest.main()

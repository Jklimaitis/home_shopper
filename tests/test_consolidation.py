#!/usr/bin/env python3
"""Regression proofs for `services/consolidation.py` -- the staging -> trusted
consolidation slice. Integration requires a disposable test DB.

HS_CONSOLIDATION_TEST_DSN must point to a database named
hs_consolidation_test_*. The database must have had `db/*.sql` applied in
order (same chain as CI). Without the DSN the integration tests skip; the
unit tests never load a private .env.

Run:

    HS_CONSOLIDATION_TEST_DSN=postgresql://user:pass@host:5432/hs_consolidation_test_x \
        python -m unittest discover -s tests -p 'test_consolidation.py'

The synthetic fixture builds the smallest vertical slice that proves the
whole flow: a user, a store, a category, two products with presentations
(sale unit recognised + conversion factor), one receipt whose declared
amount matches the sum of its lines, and lines in every review state.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DSN_ENV = "HS_CONSOLIDATION_TEST_DSN"
DB_PREFIX = "hs_consolidation_test_"

# ----------------------------------------------------------------------------
# Synthetic catalogue (built once per class; no test mutates it)
# ----------------------------------------------------------------------------


def _norm_email(user_uuid) -> str:
    return f"consolidation-{uuid.UUID(str(user_uuid)).hex}@example.invalid"


class ConsolidationTestBase(unittest.TestCase):
    """Connection guard + synthetic catalogue shared by the slice tests."""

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
        cls._seed_catalogue()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    @classmethod
    def _seed_catalogue(cls):
        """One store, one category, two products with real conversion factors.

        p1: rice 5 kg, base G, sold by the pack (PC) -> factor 5000.
        p2: UHT milk 1 L, base ML, sold by the unit (UN) -> factor 1000.
        A third presentation (p1 sold by the KG, by weight) is created WITHOUT
        a recognised sale unit to prove eligibility refuses it.
        """
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES ('11111111-1111-1111-1111-111111111111',
                            'Synthetic Market', '12345678000199', '3550308')
                    ON CONFLICT (cnpj) DO NOTHING
                    """
                )
                cur.execute(
                    """
                    INSERT INTO categories (id, name)
                    VALUES ('22222222-2222-2222-2222-222222222222', 'Synthetic')
                    ON CONFLICT (lower(btrim(name))) DO NOTHING
                    """
                )
                cur.execute(
                    """
                    INSERT INTO products (id, name, category_id, base_unit)
                    VALUES ('33333333-3333-3333-3333-333333333333',
                            'ARROZ BRANCO TIPO 1 5KG',
                            '22222222-2222-2222-2222-222222222222', 'G'),
                           ('44444444-4444-4444-4444-444444444444',
                            'LEITE UHT INTEGRAL 1L',
                            '22222222-2222-2222-2222-222222222222', 'ML')
                    ON CONFLICT (name, brand) DO NOTHING
                    """
                )
                cur.execute(
                    """
                    INSERT INTO presentations
                        (id, product_id, factor_base, sale_unit_recognized,
                         content_kind, content_quantity, content_unit,
                         container_type, multipack_quantity)
                    VALUES
                      ('55555555-5555-5555-5555-555555555555',
                       '33333333-3333-3333-3333-333333333333',
                       5000, 'PC', 'FIXED', 5000, 'G', 'pc', NULL),
                      ('66666666-6666-6666-6666-666666666666',
                       '44444444-4444-4444-4444-444444444444',
                       1000, 'UN', 'FIXED', 1000, 'ML', 'un', NULL),
                      ('77777777-7777-7777-7777-777777777777',
                       '33333333-3333-3333-3333-333333333333',
                       1000, NULL, 'VARIABLE', NULL, NULL, NULL, NULL)
                    ON CONFLICT (product_id, sale_unit_recognized, content_kind,
                                 content_quantity, content_unit, container_type,
                                 multipack_quantity) DO NOTHING
                    """
                )

    # -- per-test isolation -------------------------------------------------

    def setUp(self):
        self.user = str(uuid.uuid4())
        self.other_user = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (id, name, email)
                    VALUES (%s, 'Slice A', %s), (%s, 'Slice B', %s)
                    """,
                    (self.user, _norm_email(self.user),
                     self.other_user, _norm_email(self.other_user)),
                )

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                # Cascades resolve receipts -> staging lines and
                # purchase notes -> line_items.
                cur.execute(
                    "DELETE FROM users WHERE id IN (%s, %s)",
                    (self.user, self.other_user),
                )

    # -- fixture builders ----------------------------------------------------

    def make_receipt(
        self,
        *,
        user_id=None,
        issued_at="2026-10-01",
        store_id="11111111-1111-1111-1111-111111111111",
        total_gross=Decimal("150.00"),
        amount_paid=Decimal("150.00"),
        source_ref=None,
        status="IN_REVIEW",
    ) -> str:
        receipt_id = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO staging_receipts
                        (id, user_id, source, source_ref, store_id, status,
                         issued_at, total_gross, discount_total, amount_paid)
                    VALUES (%s, %s, 'IMPORT', %s, %s, %s, %s, %s, 0, %s)
                    """,
                    (receipt_id, user_id or self.user,
                     source_ref or f"synthetic-{uuid.uuid4().hex}",
                     store_id, status, issued_at, total_gross, amount_paid),
                )
        return receipt_id

    def make_line(
        self,
        receipt_id: str,
        line_no: int,
        *,
        description="ARROZ BRANCO TIPO 1 5KG",
        sale_unit="PC",
        quantity=Decimal("1"),
        unit_price=Decimal("20.00"),
        line_total=None,
        product_id=None,
        presentation_id=None,
        match_source="NONE",
        match_note=None,
        reviewed=False,
        review_state=None,
        discarded=False,
    ) -> str:
        if line_total is None:
            line_total = (quantity * unit_price).quantize(Decimal("0.01"))
        if isinstance(match_note, (dict, list)):
            match_note = json.dumps(match_note, ensure_ascii=False)
        if review_state is None:
            # db/008 coherence: reviewed mirrors a decision state.
            review_state = (
                "CONFIRMED" if reviewed else "PENDING"
            )
        line_id = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO staging_lines
                        (id, receipt_id, line_no, description_raw, sale_unit,
                         quantity, unit_price, discount_line, line_total,
                         product_id, presentation_id, match_source, match_note,
                         reviewed, review_state, discarded)
                    VALUES (%s, %s, %s, %s, %s,
                             %s, %s, 0, %s,
                             %s, %s, %s, %s,
                             %s, %s, %s)
                    """,
                    (line_id, receipt_id, line_no, description, sale_unit,
                     quantity, unit_price, line_total, product_id,
                     presentation_id, match_source, match_note, reviewed,
                     review_state, discarded),
                )
        return line_id

    # -- helpers --------------------------------------------------------------

    def fetch_line(self, line_id: str):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT review_state, reviewed, product_id, presentation_id,
                       match_source, match_note
                FROM staging_lines WHERE id = %s
                """,
                (line_id,),
            )
            return cur.fetchone()

    def fetch_receipt(self, receipt_id: str):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, total_computed, divergence_cents
                FROM staging_receipts WHERE id = %s
                """,
                (receipt_id,),
            )
            return cur.fetchone()


class TestApplyReviewDecision(ConsolidationTestBase):
    """Piece 1 -- the review path: a line leaves PENDING for CONFIRMED /
    NO_MATCH with the provenance of the decision registered."""

    def _receipt_with_pending_line(self):
        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        return rid, lid

    def test_confirm_pending_line_moves_it_to_confirmed_with_provenance(self):
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        result = apply_review_decision(
            self.conn, lid, "CONFIRMED",
            product_id="33333333-3333-3333-3333-333333333333",
            presentation_id="55555555-5555-5555-5555-555555555555",
            actor_user_id=self.user,
        )
        self.assertEqual(result["review_state"], "CONFIRMED")
        row = self.fetch_line(lid)
        self.assertEqual(row[0], "CONFIRMED")
        self.assertTrue(row[1])                      # reviewed = TRUE
        # provenance: a line that had no link gets MANUAL
        self.assertEqual(row[4], "MANUAL")
        self.assertIn("confirmado em revisao humana", row[5])

    def test_confirm_keeps_the_provenance_of_a_matcher_proposal(self):
        from services.consolidation import apply_review_decision

        rid = self.make_receipt()
        lid = self.make_line(
            rid, 1, description="LEITE UHT INTEGRAL 1L",
            product_id="44444444-4444-4444-4444-444444444444",
            presentation_id="66666666-6666-6666-6666-666666666666",
            match_source="DESCRIPTION",
            match_note={"reason": "description", "confidence": 0.9},
        )
        apply_review_decision(
            self.conn, lid, "CONFIRMED",
            product_id="44444444-4444-4444-4444-444444444444",
            presentation_id="66666666-6666-6666-6666-666666666666",
            actor_user_id=self.user,
        )
        row = self.fetch_line(lid)
        self.assertEqual(row[4], "DESCRIPTION")      # provenance preserved
        self.assertIn("confirmado", row[5])          # decision registered

    def test_no_match_clears_the_link_and_registers_the_reason(self):
        from services.consolidation import apply_review_decision

        rid = self.make_receipt()
        lid = self.make_line(rid, 1, product_id=None, presentation_id=None)
        result = apply_review_decision(
            self.conn, lid, "NO_MATCH",
            match_note="produto sem equivalente no catalogo",
            actor_user_id=self.user,
        )
        self.assertEqual(result["review_state"], "NO_MATCH")
        row = self.fetch_line(lid)
        self.assertEqual(row[0], "NO_MATCH")
        self.assertIsNone(row[2])                   # product cleared
        self.assertIsNone(row[3])                   # presentation cleared
        self.assertIn("sem equivalente", row[5])     # reason registered

    def test_no_match_requires_a_reason(self):
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        with self.assertRaises(ValueError):
            apply_review_decision(self.conn, lid, "NO_MATCH")

    def test_confirm_requires_the_full_link(self):
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        with self.assertRaises(ValueError):
            apply_review_decision(self.conn, lid, "CONFIRMED")

    def test_unknown_decision_is_refused(self):
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        with self.assertRaises(ValueError):
            apply_review_decision(self.conn, lid, "MAYBE")

    def test_deciding_an_already_decided_line_is_refused(self):
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        apply_review_decision(
            self.conn, lid, "NO_MATCH", match_note="sem equivalente"
        )
        with self.assertRaises(ValueError):
            apply_review_decision(self.conn, lid, "NO_MATCH", match_note="de novo")


class TestLineEligibility(ConsolidationTestBase):
    """Piece 2 -- eligibility: identity + presentation + unit + conversion +
    coherent values + approval (ADR-0002, Uma linha elegivel precisa...)."""

    P1 = "33333333-3333-3333-3333-333333333333"
    PRES1 = "55555555-5555-5555-5555-555555555555"
    P2 = "44444444-4444-4444-4444-444444444444"
    PRES2 = "66666666-6666-6666-6666-666666666666"
    PRES_NO_UNIT = "77777777-7777-7777-7777-777777777777"

    def _confirmed_line(self, rid, line_no=1, **overrides):
        params = dict(
            product_id=self.P1, presentation_id=self.PRES1, reviewed=True,
        )
        params.update(overrides)
        return self.make_line(rid, line_no, **params)

    def test_confirmed_line_with_valid_presentation_is_eligible(self):
        from services.consolidation import line_eligibility

        rid = self.make_receipt()
        lid = self._confirmed_line(rid)
        eligible, reason = line_eligibility(self.conn, lid)
        self.assertTrue(eligible)
        self.assertIsNone(reason)

    def test_pending_line_is_not_eligible(self):
        from services.consolidation import line_eligibility

        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        eligible, reason = line_eligibility(self.conn, lid)
        self.assertFalse(eligible)
        self.assertIn("PENDING", reason)

    def test_no_match_line_is_not_eligible(self):
        from services.consolidation import line_eligibility

        rid = self.make_receipt()
        lid = self.make_line(rid, 1, match_note="sem equivalente")
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE staging_lines SET review_state='NO_MATCH', reviewed=TRUE WHERE id=%s",
                    (lid,),
                )
        eligible, reason = line_eligibility(self.conn, lid)
        self.assertFalse(eligible)
        self.assertIn("NO_MATCH", reason)

    def test_presentation_without_recognised_sale_unit_is_not_eligible(self):
        from services.consolidation import line_eligibility

        rid = self.make_receipt()
        lid = self._confirmed_line(rid, presentation_id=self.PRES_NO_UNIT)
        eligible, reason = line_eligibility(self.conn, lid)
        self.assertFalse(eligible)
        self.assertIn("unidade", reason)

    def test_zero_quantity_is_not_eligible(self):
        from services.consolidation import line_eligibility

        rid = self.make_receipt()
        lid = self._confirmed_line(rid, quantity=Decimal("0"))
        eligible, reason = line_eligibility(self.conn, lid)
        self.assertFalse(eligible)
        self.assertIn("quantidade", reason)


class TestConsolidateReceipt(ConsolidationTestBase):
    """Pieces 3, 5 and 6 -- the approved batch is written transactionally;
    whole-note blockers; the partial note stays incomplete; the total paid
    is registered once; a note without a declared date never consolidates."""

    P1 = "33333333-3333-3333-3333-333333333333"
    PRES1 = "55555555-5555-5555-5555-555555555555"
    P2 = "44444444-4444-4444-4444-444444444444"
    PRES2 = "66666666-6666-6666-6666-666666666666"

    def _confirm(self, lid, *, product_id=None, presentation_id=None):
        from services.consolidation import apply_review_decision

        return apply_review_decision(
            self.conn, lid, "CONFIRMED",
            product_id=product_id or self.P1,
            presentation_id=presentation_id or self.PRES1,
            actor_user_id=self.user,
        )

    def _full_receipt(self):
        """Rice (20.00) + milk (30.00), both confirmed, declared total 50.00."""
        rid = self.make_receipt(total_gross=Decimal("50.00"),
                               amount_paid=Decimal("50.00"))
        l1 = self.make_line(rid, 1, description="ARROZ BRANCO TIPO 1 5KG",
                            quantity=Decimal("1"), unit_price=Decimal("20.00"),
                            line_total=Decimal("20.00"))
        l2 = self.make_line(rid, 2, description="LEITE UHT INTEGRAL 1L",
                            sale_unit="UN", quantity=Decimal("2"),
                            unit_price=Decimal("15.00"),
                            line_total=Decimal("30.00"))
        self._confirm(l1)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE staging_lines SET product_id=%s, presentation_id=%s, "
                    "match_source='DESCRIPTION' WHERE id=%s",
                    (self.P2, self.PRES2, l2),
                )
        from services.consolidation import apply_review_decision
        apply_review_decision(
            self.conn, l2, "CONFIRMED",
            product_id=self.P2, presentation_id=self.PRES2,
            actor_user_id=self.user,
        )
        return rid, l1, l2

    # -- piece 3: the approved batch is written transactionally ---------------

    def test_approved_batch_writes_one_note_and_its_lines(self):
        from services.consolidation import consolidate_receipt

        rid, _, _ = self._full_receipt()
        result = consolidate_receipt(self.conn, rid, actor_user_id=self.user)

        self.assertEqual(result["consolidated_lines"], 2)
        self.assertTrue(result["complete"])
        note_id = result["purchase_note_id"]
        self.assertIsNotNone(note_id)

        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT user_id, store_id, purchase_date, amount_paid
                  FROM purchase_notes WHERE id = %s
                """,
                (note_id,),
            )
            user_id, store_id, pdate, paid = cur.fetchone()
            self.assertEqual(str(user_id), self.user)
            self.assertEqual(str(store_id), "11111111-1111-1111-1111-111111111111")
            self.assertEqual(str(pdate), "2026-10-01")   # declared, not today
            self.assertEqual(paid, Decimal("50.00"))

            cur.execute(
                """
                SELECT count(*) FROM line_items WHERE note_id = %s
                """,
                (note_id,),
            )
            self.assertEqual(cur.fetchone()[0], 2)

            # base_price is the trigger's own: unit_price / factor_base
            cur.execute(
                """
                SELECT li.line_no, li.base_price, p.factor_base
                  FROM line_items li
                  JOIN presentations p ON p.id = li.presentation_id
                 WHERE li.note_id = %s ORDER BY li.line_no
                """,
                (note_id,),
            )
            rows = cur.fetchall()
            self.assertEqual(rows[0][1], round(Decimal("20.00") / 5000, 8))
            self.assertEqual(rows[1][1], round(Decimal("15.00") / 1000, 8))

        status = self.fetch_receipt(rid)[0]
        self.assertEqual(status, "DONE")

    def test_access_key_is_copied_from_a_44_digit_source_ref(self):
        from services.consolidation import consolidate_receipt

        # Chave sintetica de 44 digitos: para a regra so o COMPRIMENTO importa,
        # e o guard bloqueia qualquer sequencia de 44 digitos nao zerada (uma
        # chave carrega dado do consumidor). 44 zeros e a forma anonima que o
        # projeto ja usa em fixtures/nfce_exemplo.json.
        key = "0" * 44
        rid = self.make_receipt(source_ref=key, total_gross=Decimal("20.00"),
                               amount_paid=Decimal("20.00"))
        lid = self.make_line(rid, 1)
        self._confirm(lid)
        result = consolidate_receipt(self.conn, rid)
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT access_key FROM purchase_notes WHERE id = %s",
                (result["purchase_note_id"],),
            )
            self.assertEqual(cur.fetchone()[0], key)

    def test_failure_rolls_the_whole_lot_back(self):
        from unittest.mock import patch

        from services import consolidation as cons

        rid, l1, _ = self._full_receipt()
        calls = {"n": 0}
        real = cons.line_eligibility

        def exploding_eligibility(conn, line_id):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("simulated late failure")
            return real(conn, line_id)

        with patch.object(cons, "line_eligibility", exploding_eligibility):
            with self.assertRaises(Exception):
                cons.consolidate_receipt(self.conn, rid)

        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM purchase_notes WHERE staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 0)
            cur.execute(
                "SELECT count(*) FROM line_items li "
                "JOIN purchase_notes n ON n.id = li.note_id "
                "WHERE n.staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 0)
        self.assertEqual(self.fetch_receipt(rid)[0], "IN_REVIEW")

    # -- piece 6: a note without the declared date never consolidates --------

    def test_note_without_declared_date_does_not_consolidate(self):
        from services.consolidation import consolidate_receipt, get_receipt_progress

        rid = self.make_receipt(issued_at=None)
        lid = self.make_line(rid, 1)
        self._confirm(lid)
        result = consolidate_receipt(self.conn, rid, actor_user_id=self.user)

        self.assertIsNone(result["purchase_note_id"])
        self.assertEqual(result["consolidated_lines"], 0)
        self.assertIn("data", " ".join(result["blockers"]))

        progress = get_receipt_progress(self.conn, rid)
        self.assertTrue(progress["incomplete"])
        self.assertFalse(progress["has_note"])
        self.assertEqual(progress["status"], "IN_REVIEW")

        # it still shows up in the review queue the screen reads
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM v_review_queue WHERE staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 1)

    # -- decision 2: whole-note blockers ---------------------------------------

    def test_note_without_store_is_blocked(self):
        from services.consolidation import consolidate_receipt

        rid = self.make_receipt(store_id=None)
        lid = self.make_line(rid, 1)
        self._confirm(lid)
        result = consolidate_receipt(self.conn, rid)
        self.assertIsNone(result["purchase_note_id"])
        self.assertIn("estabelecimento", " ".join(result["blockers"]))

    def test_note_with_unexplained_total_divergence_is_blocked(self):
        from services.consolidation import consolidate_receipt

        rid = self.make_receipt(total_gross=Decimal("999.00"),
                               amount_paid=Decimal("999.00"))
        lid = self.make_line(rid, 1, line_total=Decimal("20.00"))
        self._confirm(lid)
        result = consolidate_receipt(self.conn, rid)
        self.assertIsNone(result["purchase_note_id"])
        self.assertIn("diverg", " ".join(result["blockers"]))

    def test_divergence_inside_rounding_tolerance_is_not_a_blocker(self):
        from services.consolidation import consolidate_receipt

        # 20.001 rounds the stored line_total to 20.00; the declared total
        # carries the extra mill -- inside the tolerance, the note is sound.
        rid = self.make_receipt(total_gross=Decimal("20.01"),
                               amount_paid=Decimal("20.01"))
        lid = self.make_line(rid, 1, unit_price=Decimal("20.001"),
                            line_total=Decimal("20.00"))
        self._confirm(lid)
        result = consolidate_receipt(self.conn, rid)
        self.assertIsNotNone(result["purchase_note_id"])
        self.assertEqual(result["blockers"], [])

    # -- piece 4: idempotency proven by mutation, not by reading --------------

    def test_reexecution_does_not_duplicate_note_or_lines(self):
        from services.consolidation import consolidate_receipt

        rid, _, _ = self._full_receipt()
        first = consolidate_receipt(self.conn, rid, actor_user_id=self.user)
        second = consolidate_receipt(self.conn, rid, actor_user_id=self.user)

        # the same note answers both executions: the receipt's unique link
        # (user_id, source, source_ref_norm -- decision 4) is inherited by
        # the note through staging_receipt_id, so a retry reuses the note
        # instead of forking a second one.
        self.assertEqual(first["purchase_note_id"], second["purchase_note_id"])
        self.assertEqual(second["consolidated_lines"], 2)

        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM purchase_notes WHERE staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 1)
            cur.execute(
                "SELECT count(*) FROM line_items li "
                "JOIN purchase_notes n ON n.id = li.note_id "
                "WHERE n.staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 2)

        # the receipt is DONE once, not twice: the second execution must
        # not move a status the first already settled.
        self.assertEqual(self.fetch_receipt(rid)[0], "DONE")

    def test_reexecution_after_new_confirmation_adds_only_the_new_line(self):
        from services.consolidation import consolidate_receipt

        rid = self.make_receipt(total_gross=Decimal("50.00"),
                               amount_paid=Decimal("50.00"))
        l1 = self.make_line(rid, 1, quantity=Decimal("1"),
                            unit_price=Decimal("20.00"),
                            line_total=Decimal("20.00"))
        l2 = self.make_line(rid, 2, description="LEITE UHT INTEGRAL 1L",
                            sale_unit="UN", quantity=Decimal("2"),
                            unit_price=Decimal("15.00"),
                            line_total=Decimal("30.00"))
        self._confirm(l1)

        first = consolidate_receipt(self.conn, rid, actor_user_id=self.user)
        self.assertEqual(first["consolidated_lines"], 1)
        self.assertFalse(first["complete"])

        # the human confirms the second line and the job runs again: the
        # note is reused, only the new line lands, nothing is duplicated.
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE staging_lines SET product_id=%s, presentation_id=%s, "
                    "match_source='DESCRIPTION' WHERE id=%s",
                    (self.P2, self.PRES2, l2),
                )
        from services.consolidation import apply_review_decision
        apply_review_decision(
            self.conn, l2, "CONFIRMED",
            product_id=self.P2, presentation_id=self.PRES2,
            actor_user_id=self.user,
        )

        second = consolidate_receipt(self.conn, rid, actor_user_id=self.user)
        self.assertEqual(first["purchase_note_id"], second["purchase_note_id"])
        self.assertEqual(second["consolidated_lines"], 2)
        self.assertTrue(second["complete"])

        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM purchase_notes WHERE staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 1)
            cur.execute(
                "SELECT count(*) FROM line_items li "
                "JOIN purchase_notes n ON n.id = li.note_id "
                "WHERE n.staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 2)

    # -- piece 5: partial consolidation, total paid once, incomplete -----------

    def test_partial_batch_consolidates_only_confirmed_and_keeps_pending(self):
        from services.consolidation import consolidate_receipt, get_receipt_progress

        rid = self.make_receipt(total_gross=Decimal("150.00"),
                               amount_paid=Decimal("150.00"))
        l1 = self.make_line(rid, 1, quantity=Decimal("1"),
                            unit_price=Decimal("20.00"),
                            line_total=Decimal("20.00"))
        l2 = self.make_line(rid, 2, description="LEITE UHT INTEGRAL 1L",
                            sale_unit="UN", quantity=Decimal("2"),
                            unit_price=Decimal("15.00"),
                            line_total=Decimal("30.00"))
        l3 = self.make_line(rid, 3, description="ITEM MISTERIOSO",
                            quantity=Decimal("1"), unit_price=Decimal("99.00"),
                            line_total=Decimal("99.00"))
        l4 = self.make_line(rid, 4, description="OUTRO ITEM",
                            quantity=Decimal("1"), unit_price=Decimal("1.00"),
                            line_total=Decimal("1.00"))
        self._confirm(l1)
        result = consolidate_receipt(self.conn, rid, actor_user_id=self.user)

        self.assertEqual(result["consolidated_lines"], 1)
        self.assertFalse(result["complete"])
        self.assertEqual(result["pending_lines"], 3)

        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM purchase_notes WHERE staging_receipt_id = %s",
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], 1)
            cur.execute(
                "SELECT amount_paid FROM purchase_notes WHERE staging_receipt_id = %s",
                (rid,),
            )
            # registered once, NOT apportioned to the single consolidated line
            self.assertEqual(cur.fetchone()[0], Decimal("150.00"))
            cur.execute(
                """
                SELECT review_state FROM staging_lines
                 WHERE receipt_id = %s AND line_no = 3
                """,
                (rid,),
            )
            self.assertEqual(cur.fetchone()[0], "PENDING")

        progress = get_receipt_progress(self.conn, rid)
        self.assertTrue(progress["incomplete"])
        self.assertTrue(progress["has_note"])
        self.assertEqual(progress["status"], "IN_REVIEW")


class TestConsolidationConcurrency(ConsolidationTestBase):
    """ITEM 3b -- prova de concorrência real: duas conexões, a segunda
    esperando bloqueio real em pg_stat_activity (não tempo fixo).

    A primeira conexão insere a nota e segura o lock do índice. A segunda
    chama consolidate_receipt, que deve bloquear no ON CONFLICT até a
    primeira commitar. Sem o ON CONFLICT (ou sem o índice), a segunda
    não bloqueia e bifurca a nota.
    """

    P1 = "33333333-3333-3333-3333-333333333333"
    PRES1 = "55555555-5555-5555-5555-555555555555"
    P2 = "44444444-4444-4444-4444-444444444444"
    PRES2 = "66666666-6666-6666-6666-666666666666"

    def _wait_for_lock(self, conn, timeout=5.0):
        """Poll pg_stat_activity até conn estar esperando bloqueio real.

        NÃO filtre por `state = 'active'`: um backend esperando o desfecho de
        outra transação (wait_event `transactionid`) é reportado como
        `idle` — medido em 2026-10-13. Filtrar por 'active' faz a espera real
        passar despercebida e o teste falhar sem que nada esteja errado.
        """
        import time
        pid = conn.get_backend_pid()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT wait_event_type, wait_event
                      FROM pg_stat_activity
                     WHERE pid = %s AND wait_event_type = 'Lock'
                    """,
                    (pid,),
                )
                row = cur.fetchone()
                if row:
                    return row
            time.sleep(0.05)
        return None

    def test_concurrent_consolidation_does_not_fork_note(self):
        import threading
        from services.consolidation import consolidate_receipt, apply_review_decision

        # Preparar: receipt com duas linhas confirmadas
        rid = self.make_receipt(
            total_gross=Decimal("50.00"), amount_paid=Decimal("50.00")
        )
        l1 = self.make_line(
            rid, 1, quantity=Decimal("1"), unit_price=Decimal("20.00"),
            line_total=Decimal("20.00"),
        )
        l2 = self.make_line(
            rid, 2, description="LEITE UHT INTEGRAL 1L", sale_unit="UN",
            quantity=Decimal("2"), unit_price=Decimal("15.00"),
            line_total=Decimal("30.00"),
        )
        apply_review_decision(
            self.conn, l1, "CONFIRMED",
            product_id=self.P1, presentation_id=self.PRES1,
            actor_user_id=self.user,
        )
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE staging_lines SET product_id=%s, presentation_id=%s, "
                    "match_source='DESCRIPTION' WHERE id=%s",
                    (self.P2, self.PRES2, l2),
                )
        apply_review_decision(
            self.conn, l2, "CONFIRMED",
            product_id=self.P2, presentation_id=self.PRES2,
            actor_user_id=self.user,
        )

        # A: inserir a nota manualmente e segurar o lock do índice
        # A conexão do teste pode ter trabalho não commitado: B lê as mesmas
        # tabelas e ficaria preso NELE em vez de no índice sob teste -- e o
        # teste mediria a coisa errada. Nada pendente aqui.
        self.conn.commit()
        conn_a = psycopg2.connect(self.dsn)
        conn_a.autocommit = False
        with conn_a.cursor() as cur:
            cur.execute(
                """
                INSERT INTO purchase_notes
                    (user_id, store_id, staging_receipt_id, access_key,
                     purchase_date, amount_paid)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (self.user, "11111111-1111-1111-1111-111111111111",
                 rid, None, "2026-10-01", Decimal("50.00")),
            )

        # B: consolidate_receipt em thread — deve bloquear no ON CONFLICT
        conn_b = psycopg2.connect(self.dsn)
        conn_b.autocommit = True
        result_b = {}

        def run_b():
            try:
                result_b["result"] = consolidate_receipt(
                    conn_b, rid, actor_user_id=self.user
                )
            except Exception as exc:
                result_b["error"] = exc

        thread_b = threading.Thread(target=run_b)
        thread_b.start()

        # Provar que B está esperando bloqueio real (não tempo fixo)
        lock_info = self._wait_for_lock(conn_b, timeout=5.0)
        self.assertIsNotNone(
            lock_info,
            "B não bloqueou esperando A — ON CONFLICT não serializou",
        )

        # A commita — B deve completar
        conn_a.commit()
        thread_b.join(timeout=5.0)
        self.assertFalse(thread_b.is_alive(), "B não completou após A commitar")
        self.assertNotIn("error", result_b, f"B falhou: {result_b.get('error')}")

        # Provar que só existe uma nota (não bifurcou)
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM purchase_notes WHERE staging_receipt_id = %s",
                (rid,),
            )
            count = cur.fetchone()[0]
        self.assertEqual(
            count, 1,
            f"Nota bifurcou: {count} notas para o mesmo receipt",
        )

        conn_a.close()
        conn_b.close()


class _FakeFetchedCursor:
    """Cursor falso de uma resposta só — o que cada ramo recusado precisa."""

    def __init__(self, row):
        self.row = row

    def execute(self, *args, **kwargs):
        pass

    def fetchone(self):
        return self.row

    def fetchall(self):
        return []

    def close(self):
        pass


class _FakeConn:
    def __init__(self, row):
        self.row = row

    def cursor(self, cursor_factory=None):
        return _FakeFetchedCursor(self.row)


class TestConsolidationErrorPaths(ConsolidationTestBase):
    """Os ramos de erro e os bloqueios que nenhum teste executava."""

    def test_unknown_line_is_refused_by_each_entry_point(self):
        from services.consolidation import apply_review_decision, line_eligibility, reopen_review_line

        unknown = str(uuid.uuid4())
        for chamada in (
            lambda: apply_review_decision(self.conn, unknown, "NO_MATCH", match_note="motivo"),
            lambda: reopen_review_line(self.conn, unknown),
            lambda: line_eligibility(self.conn, unknown),
        ):
            with self.subTest(chamada=chamada), self.assertRaisesRegex(
                    ValueError, "staging line .* not found"):
                chamada()
            self.conn.rollback()

    def test_unknown_receipt_is_refused_by_blockers_and_progress(self):
        from services.consolidation import get_receipt_progress, header_blockers

        unknown = str(uuid.uuid4())
        with self.assertRaisesRegex(ValueError, "staging receipt .* not found"):
            header_blockers(self.conn, unknown)
        with self.assertRaisesRegex(ValueError, "staging receipt .* not found"):
            get_receipt_progress(self.conn, unknown)

    def test_discarded_line_takes_no_decision(self):
        from services.consolidation import apply_review_decision

        rid = self.make_receipt()
        lid = self.make_line(rid, 1, discarded=True)
        with self.assertRaisesRegex(ValueError, "discarded"):
            apply_review_decision(self.conn, lid, "NO_MATCH", match_note="motivo")
        self.conn.rollback()
        self.assertEqual(self.fetch_line(lid)[0], "PENDING")

    def test_blocker_when_neither_amount_paid_nor_total_gross_is_known(self):
        from services.consolidation import consolidate_receipt, header_blockers

        rid = self.make_receipt(total_gross=None, amount_paid=None)
        self.assertIn(
            "total pago desconhecido (amount_paid e total_gross NULL)",
            header_blockers(self.conn, rid),
        )
        result = consolidate_receipt(self.conn, rid)
        self.assertFalse(result["written"])
        self.assertIn("total pago desconhecido", " ".join(result["blockers"]))

    def test_receipt_still_pending_moves_to_in_review_without_a_note(self):
        from services.consolidation import consolidate_receipt

        rid = self.make_receipt(status="PENDING", total_gross=Decimal("20.00"),
                                amount_paid=Decimal("20.00"))
        self.make_line(rid, 1)  # PENDING: nenhuma linha elegível
        result = consolidate_receipt(self.conn, rid)
        self.assertFalse(result["written"])
        self.assertEqual(result["status"], "IN_REVIEW")
        self.assertEqual(self.fetch_receipt(rid)[0], "IN_REVIEW")

    def test_paid_falls_back_to_total_gross_minus_discount(self):
        from services.consolidation import consolidate_receipt

        rid = self.make_receipt(total_gross=Decimal("20.00"), amount_paid=None)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE staging_receipts SET discount_total = 2.00 WHERE id = %s", (rid,))
        lid = self.make_line(rid, 1)
        from services.consolidation import apply_review_decision
        apply_review_decision(
            self.conn, lid, "CONFIRMED",
            product_id="33333333-3333-3333-3333-333333333333",
            presentation_id="55555555-5555-5555-5555-555555555555",
            actor_user_id=self.user,
        )
        result = consolidate_receipt(self.conn, rid)
        self.assertTrue(result["written"])
        with self.conn.cursor() as cur:
            cur.execute("SELECT amount_paid FROM purchase_notes WHERE id = %s",
                        (result["purchase_note_id"],))
            self.assertEqual(cur.fetchone()[0], Decimal("18.00"))

    def test_cut_count_warning_lands_in_the_match_note(self):
        from services.consolidation import apply_review_decision

        produto = str(uuid.uuid4())
        apresentacao = str(uuid.uuid4())
        descricao = "CHOC GAR BATON LEITE C/3"  # 24 caracteres, como no cupom do Pirueta
        self.assertEqual(len(descricao), 24)
        try:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO products (id, name, category_id, base_unit) "
                        "VALUES (%s, %s, '22222222-2222-2222-2222-222222222222', 'UN')",
                        (produto, f"CHOC SINTETICO {produto[:8]}"),
                    )
                    cur.execute(
                        "INSERT INTO presentations (id, product_id, factor_base, "
                        "  sale_unit_recognized, content_kind, content_quantity, content_unit) "
                        "VALUES (%s, %s, 30, 'UN', 'FIXED', 30, 'UN')",
                        (apresentacao, produto),
                    )
            rid = self.make_receipt()
            lid = self.make_line(rid, 1, description=descricao, sale_unit="UN")
            self.make_line(rid, 2, description=descricao, sale_unit="UN")
            result = apply_review_decision(
                self.conn, lid, "CONFIRMED",
                product_id=produto, presentation_id=apresentacao,
                actor_user_id=self.user,
            )
            self.assertIn("pode estar cortado", result["match_note"])
        finally:
            self.conn.rollback()
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM products WHERE id = %s", (produto,))

    def test_warning_on_a_json_note_is_recorded_as_its_own_key(self):
        from services.consolidation import apply_review_decision

        produto = str(uuid.uuid4())
        apresentacao = str(uuid.uuid4())
        descricao = "CHOC GAR BATON LEITE C/3"
        try:
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO products (id, name, category_id, base_unit) "
                        "VALUES (%s, %s, '22222222-2222-2222-2222-222222222222', 'UN')",
                        (produto, f"CHOC JSON {produto[:8]}"),
                    )
                    cur.execute(
                        "INSERT INTO presentations (id, product_id, factor_base, "
                        "  sale_unit_recognized, content_kind, content_quantity, content_unit) "
                        "VALUES (%s, %s, 30, 'UN', 'FIXED', 30, 'UN')",
                        (apresentacao, produto),
                    )
            rid = self.make_receipt()
            lid = self.make_line(
                rid, 1, description=descricao, sale_unit="UN",
                match_source="DESCRIPTION",
                match_note={"reason": "description", "confidence": 0.9},
            )
            self.make_line(rid, 2, description=descricao, sale_unit="UN")
            result = apply_review_decision(
                self.conn, lid, "CONFIRMED",
                product_id=produto, presentation_id=apresentacao,
                actor_user_id=self.user,
            )
            payload = json.loads(result["match_note"])
            self.assertIn("confirmation", payload)
            self.assertTrue(payload.get("confirmation_warnings"))
            self.assertEqual(self.user, payload.get("confirmation_actor"))
        finally:
            self.conn.rollback()
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("DELETE FROM products WHERE id = %s", (produto,))


class TestLineEligibilityReasons(unittest.TestCase):
    """Cada recusa de `line_eligibility`, na ordem do negócio.

    O banco tem constraints que impedem fator zero, preço negativo ou
    CONFIRMED sem vínculo — o cursor falso é o único jeito de exercitar a
    defesa que lê a linha.
    """

    NOMES = ("state", "quantity", "unit_price", "discount", "line_total",
             "product_id", "presentation_id", "factor", "sale_unit")
    BASE = ("CONFIRMED", Decimal("1"), Decimal("10"), Decimal("0"), Decimal("10"),
            "p-1", "pr-1", 1000, "UN")

    def _row(self, **over):
        dados = dict(zip(self.NOMES, self.BASE))
        dados.update(over)
        return tuple(dados[n] for n in self.NOMES)

    def test_positive_line_is_eligible(self):
        from services.consolidation import line_eligibility

        self.assertEqual(
            line_eligibility(_FakeConn(self._row()), "l-1"), (True, None))

    def test_each_refusal_names_its_reason(self):
        from services.consolidation import line_eligibility

        casos = [
            ({"product_id": None}, "vínculo incompleto"),
            ({"factor": None}, "apresentação não encontrada"),
            ({"factor": 0}, "fator de conversão não positivo"),
            ({"unit_price": Decimal("-1")}, "preço unitário negativo"),
            ({"discount": Decimal("-1")}, "desconto negativo"),
            ({"line_total": Decimal("-1")}, "total da linha negativo"),
        ]
        for over, esperado in casos:
            with self.subTest(esperado=esperado):
                ok, motivo = line_eligibility(_FakeConn(self._row(**over)), "l-1")
                self.assertFalse(ok)
                self.assertIn(esperado, motivo)


class TestAprendizadoDeDescricao(unittest.TestCase):
    """Aprender e esquecer descrição não gravam a partir de linha incompleta."""

    def test_aprender_refuses_every_incomplete_row(self):
        from services.consolidation import _aprender_descricao

        loja = "11111111-1111-1111-1111-111111111111"
        casos = [None, (None, "UN", loja), ("ARROZ", "UN", None), ("   ", "UN", loja),
                 ("ARROZ", "  ", loja), ("\u0301", "UN", loja)]
        for row in casos:
            with self.subTest(row=row):
                self.assertFalse(_aprender_descricao(_FakeFetchedCursor(row), "l-1", "p-1"))

    def test_esquecer_refuses_missing_or_incomplete_rows(self):
        from services.consolidation import _esquecer_descricao

        for row in (None, ("", "loja"), ("ARROZ", None)):
            with self.subTest(row=row):
                self.assertFalse(_esquecer_descricao(_FakeFetchedCursor(row), "l-1", "p-1"))


if __name__ == "__main__":
    unittest.main()

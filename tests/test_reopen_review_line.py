"""Desfazer a decisão de uma linha (`reopen_review_line`) — regras e rastro.

Por que existe: até 2026-11-30 a decisão era terminal ("não há rota de voltar
para pendente"). Jonas pediu a volta, com duas condições que a fazem honesta:

* **linha consolidada não reabre** — o preço já vive em `line_items`; reabrir
  criaria duas verdades para o mesmo item;
* **o pedido de catálogo aberto pelo "não é nenhum" é encerrado** — senão fica
  pedido de um item cuja decisão foi desfeita.

O que cada bloco prova:

* CONFIRMED volta para PENDING com o vínculo limpo, `reviewed=FALSE`, a
  procedência manual removida e o histórico na `match_note`;
* NO_MATCH volta para PENDING e a solicitação de catálogo termina em REJECTED,
  com `reviewed_by` e `decided_at` preenchidos;
* linha já pendente, descartada ou consolidada é recusada com `ValueError`;
* nada da nota (quantidade, preço, total) muda.

Banco descartável apenas (`HS_INGEST_TEST_DSN`); dados sintéticos.
"""
import json
import os
import unittest
import uuid
from decimal import Decimal

import psycopg2

from services.consolidation import (
    apply_review_decision,
    reopen_review_line,
)

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"

STORE_ID = "11111111-1111-4111-8111-111111111111"
CATEGORY_ID = "22222222-2222-4222-8222-222222222222"
PRODUCT_ID = "33333333-3333-4333-8333-333333333333"
PRESENTATION_ID = "44444444-4444-4444-8444-444444444444"


class ReopenReviewLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            conn.close()
            raise RuntimeError(f"Refusing writes outside {DB_PREFIX}*")
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stores (id, name, cnpj, ibge_code) "
                    "VALUES (%s, 'Synthetic Reopen', '12345678000199', '3550308') "
                    "ON CONFLICT (id) DO NOTHING",
                    (STORE_ID,),
                )
                cur.execute(
                    "INSERT INTO categories (id, name) VALUES (%s, 'Synthetic Reopen') "
                    "ON CONFLICT (id) DO NOTHING",
                    (CATEGORY_ID,),
                )
                cur.execute(
                    "INSERT INTO products (id, name, category_id, base_unit) "
                    "VALUES (%s, 'LEITE REOPEN 1L', %s, 'ML') "
                    "ON CONFLICT (id) DO NOTHING",
                    (PRODUCT_ID, CATEGORY_ID),
                )
                cur.execute(
                    "INSERT INTO presentations (id, product_id, factor_base, "
                    "  sale_unit_recognized, content_kind, content_quantity, "
                    "  content_unit, container_type) "
                    "VALUES (%s, %s, 1000, 'UN', 'FIXED', 1000, 'ML', 'un') "
                    "ON CONFLICT (id) DO NOTHING",
                    (PRESENTATION_ID, PRODUCT_ID),
                )
        conn.close()

    def setUp(self):
        self.conn = psycopg2.connect(self.dsn)
        self.user = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users (id, name, email) VALUES (%s, 'Reopen', %s)",
                    (self.user, self.user + "@example.invalid"),
                )
        self.receipt = self._receipt()
        self.line = self._line(self.receipt, 1)

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))
        self.conn.close()

    # ── fixtures ─────────────────────────────────────────────────────────────

    def _receipt(self, status="IN_REVIEW"):
        rid = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_receipts (id, user_id, source, source_ref, "
                    "  store_id, status, issued_at, total_gross, discount_total, amount_paid) "
                    "VALUES (%s, %s, 'IMPORT', %s, %s, %s, '2026-10-01', 15.00, 0, 15.00)",
                    (rid, self.user, f"synthetic-{uuid.uuid4().hex}", STORE_ID, status),
                )
        return rid

    def _line(self, receipt, line_no, **overrides):
        lid = overrides.pop("id", str(uuid.uuid4()))
        match_note = overrides.pop("match_note", None)
        if isinstance(match_note, (dict, list)):
            match_note = json.dumps(match_note, ensure_ascii=False)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_lines (id, receipt_id, line_no, description_raw, "
                    "  sale_unit, quantity, unit_price, discount_line, line_total, "
                    "  product_id, presentation_id, match_source, match_note, reviewed, "
                    "  review_state, discarded) "
                    "VALUES (%s, %s, %s, 'LEITE REOPEN 1L', 'UN', 1, 15.00, 0, 15.00, "
                    "        NULL, NULL, 'NONE', %s, FALSE, 'PENDING', FALSE)",
                    (lid, receipt, line_no, match_note),
                )
        return lid

    def _state(self, line):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT review_state, reviewed, product_id, presentation_id, "
                "       match_source, match_note, quantity, unit_price, line_total "
                "  FROM staging_lines WHERE id = %s",
                (line,),
            )
            return cur.fetchone()

    def _requests(self, line):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT status, reviewed_by, decided_at, review_note "
                "  FROM catalog_write_requests "
                " WHERE kind = 'PRODUCT' AND payload->>'staging_line_id' = %s",
                (str(line),),
            )
            return cur.fetchall()

    # ── CONFIRMED ────────────────────────────────────────────────────────────

    def test_a_confirmed_line_goes_back_to_pending_with_the_link_cleared(self):
        apply_review_decision(
            self.conn, self.line, "CONFIRMED",
            product_id=PRODUCT_ID, presentation_id=PRESENTATION_ID,
            actor_user_id=self.user,
        )
        self.conn.commit()
        result = reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.conn.commit()

        state = self._state(self.line)
        self.assertEqual(state[0], "PENDING")
        self.assertFalse(state[1])
        self.assertIsNone(state[2])
        self.assertIsNone(state[3])
        # Proveniência manual morre com o vínculo; a do matcher continuaria.
        self.assertEqual(state[4], "NONE")
        self.assertIn("desfeita na revisão", state[5])
        self.assertEqual(result["previous_state"], "CONFIRMED")
        # Nenhum valor da nota foi tocado.
        self.assertEqual(state[6:], (Decimal("1"), Decimal("15.00"), Decimal("15.00")))

    def test_after_the_reopen_the_line_takes_a_new_decision(self):
        apply_review_decision(
            self.conn, self.line, "CONFIRMED",
            product_id=PRODUCT_ID, presentation_id=PRESENTATION_ID,
            actor_user_id=self.user,
        )
        self.conn.commit()
        reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.conn.commit()
        apply_review_decision(self.conn, self.line, "SKIPPED", actor_user_id=self.user)
        self.conn.commit()
        self.assertEqual(self._state(self.line)[0], "SKIPPED")

    # ── NO_MATCH ─────────────────────────────────────────────────────────────

    def test_a_no_match_reopen_closes_the_catalogue_request(self):
        apply_review_decision(
            self.conn, self.line, "NO_MATCH", match_note="não existe no catálogo",
            actor_user_id=self.user,
        )
        self.conn.commit()
        abertos = self._requests(self.line)
        self.assertEqual(len(abertos), 1)
        self.assertEqual(abertos[0][0], "OPEN")

        result = reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.conn.commit()

        self.assertEqual(result["previous_state"], "NO_MATCH")
        self.assertTrue(result["catalog_requests_closed"])
        encerrado = self._requests(self.line)[0]
        self.assertEqual(encerrado[0], "REJECTED")
        self.assertEqual(str(encerrado[1]), self.user)
        self.assertIsNotNone(encerrado[2])
        self.assertIn("reaberta", encerrado[3])
        self.assertEqual(self._state(self.line)[0], "PENDING")

    # ── recusas ──────────────────────────────────────────────────────────────

    def test_a_pending_line_has_nothing_to_undo(self):
        with self.assertRaises(ValueError):
            reopen_review_line(self.conn, self.line, actor_user_id=self.user)

    def test_a_discarded_line_is_refused(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "UPDATE staging_lines SET discarded = TRUE WHERE id = %s",
                    (self.line,),
                )
        with self.assertRaises(ValueError):
            reopen_review_line(self.conn, self.line, actor_user_id=self.user)

    def test_a_closed_note_reopens_when_the_line_was_never_consolidated(self):
        # Nota DONE com linha que ficou em "não é nenhum": o produto entrou no
        # catálogo depois, e a linha precisa poder ser religada. A nota volta a
        # IN_REVIEW (fechada com linha pendente é estado que a consolidação não
        # prevê) e a transição deixa rastro em audit_log.
        receipt = self._receipt(status="DONE")
        line = self._line(receipt, 1)
        with self.conn:
            apply_review_decision(self.conn, line, "NO_MATCH",
                                  match_note="produto ainda nao catalogado",
                                  actor_user_id=self.user)
        with self.conn:
            resultado = reopen_review_line(self.conn, line, actor_user_id=self.user)
        self.assertEqual(self._state(line)[0], "PENDING")
        self.assertTrue(resultado["receipt_reopened"])
        self.assertEqual(resultado["receipt_status"], "IN_REVIEW")
        with self.conn.cursor() as cur:
            cur.execute("SELECT status FROM staging_receipts WHERE id = %s", (receipt,))
            self.assertEqual(cur.fetchone()[0], "IN_REVIEW")
            cur.execute(
                "SELECT before_data, after_data FROM audit_log "
                " WHERE table_name = 'staging_receipts' AND record_id = %s",
                (receipt,),
            )
            antes, depois = cur.fetchone()
            self.assertEqual(antes["status"], "DONE")
            self.assertEqual(depois["status"], "IN_REVIEW")
            self.assertIn("reaberta na revisão", depois["motivo"])

    def test_a_line_in_review_keeps_the_note_status_untouched(self):
        # Controle: nota em revisão não ganha transição nem auditoria — só a nota
        # fechada precisa voltar. Sem este caso, o teste acima passaria mesmo se
        # o serviço escrevesse audit_log para toda reabertura.
        with self.conn:
            apply_review_decision(self.conn, self.line, "NO_MATCH",
                                  match_note="produto ainda nao catalogado",
                                  actor_user_id=self.user)
        with self.conn:
            resultado = reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.assertFalse(resultado["receipt_reopened"])
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM audit_log WHERE table_name = 'staging_receipts' "
                " AND record_id = %s",
                (self.receipt,),
            )
            self.assertEqual(cur.fetchone()[0], 0)

    def test_a_consolidated_line_is_refused(self):
        apply_review_decision(
            self.conn, self.line, "CONFIRMED",
            product_id=PRODUCT_ID, presentation_id=PRESENTATION_ID,
            actor_user_id=self.user,
        )
        note = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO purchase_notes (id, user_id, store_id, staging_receipt_id, "
                    "  purchase_date, amount_paid) "
                    "VALUES (%s, %s, %s, %s, '2026-10-01', 15.00)",
                    (note, self.user, STORE_ID, self.receipt),
                )
                cur.execute(
                    "INSERT INTO line_items (note_id, product_id, presentation_id, line_no, "
                    "  unit_price, quantity, discount_line, line_total) "
                    "VALUES (%s, %s, %s, 1, 15.00, 1, 0, 15.00)",
                    (note, PRODUCT_ID, PRESENTATION_ID),
                )
        with self.assertRaises(ValueError) as ctx:
            reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.assertIn("already consolidated", str(ctx.exception))
        # A linha continua confirmada: a recusa não deixa estado pela metade.
        self.assertEqual(self._state(self.line)[0], "CONFIRMED")


if __name__ == "__main__":
    unittest.main()

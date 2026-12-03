"""R1: linha aprovada que não pode ser escrita não fecha a nota.

`consolidate_receipt` escrevia só as linhas elegíveis e decidia o status
contando apenas `PENDING`/`SKIPPED`. Uma linha `CONFIRMED` recusada pela
elegibilidade (vínculo incoerente, sem unidade de venda, fator inválido) saía da
conta: a nota fechava `DONE` e a resposta dizia `complete=True` com um item
aprovado fora da camada confiável.
"""
import unittest
from decimal import Decimal

from test_consolidation import ConsolidationTestBase, _norm_email
from services.consolidation import consolidate_receipt, get_receipt_progress

PRODUTO_ARROZ = "33333333-3333-3333-3333-333333333333"
PRODUTO_LEITE = "44444444-4444-4444-4444-444444444444"
APRESENTACAO_ARROZ = "55555555-5555-5555-5555-555555555555"
# Mesma apresentação de arroz, mas SEM unidade de venda reconhecida: a FK
# composta (presentation_id, product_id) impede apontar para apresentação de
# outro produto, então a inelegibilidade real vem da unidade ausente.
APRESENTACAO_SEM_UNIDADE = "77777777-7777-7777-7777-777777777777"


class IneligibleApprovedLineTests(ConsolidationTestBase):
    def test_approved_line_with_broken_link_keeps_the_note_open(self):
        receipt = self.make_receipt(
            total_gross=Decimal("40.00"), amount_paid=Decimal("40.00"),
        )
        self.make_line(
            receipt, 1, product_id=PRODUTO_ARROZ, presentation_id=APRESENTACAO_ARROZ,
            review_state="CONFIRMED", reviewed=True, line_total=Decimal("20.00"),
        )
        # Aprovada, mas a apresentação não tem unidade de venda reconhecida:
        # a elegibilidade recusa e o item não pode ir para `line_items`.
        self.make_line(
            receipt, 2, description="ARROZ SINTETICO POR PESO", sale_unit="KG",
            product_id=PRODUTO_ARROZ, presentation_id=APRESENTACAO_SEM_UNIDADE,
            review_state="CONFIRMED", reviewed=True, line_total=Decimal("20.00"),
        )

        result = consolidate_receipt(self.conn, receipt)

        self.assertEqual(result["status"], "IN_REVIEW")
        self.assertFalse(result["complete"])
        self.assertTrue(result["blockers"], "a recusa tem de aparecer como bloqueio")
        texto = " ".join(result["blockers"])
        self.assertIn("linha 2", texto)
        self.assertIn("unidade de venda", texto.lower())

        # O que era elegível entrou: a nota existe e tem uma linha.
        self.assertEqual(result["consolidated_lines"], 1)
        progress = get_receipt_progress(self.conn, receipt)
        self.assertFalse(progress["complete"])

    def test_all_eligible_approved_lines_still_close_the_note(self):
        receipt = self.make_receipt(
            total_gross=Decimal("20.00"), amount_paid=Decimal("20.00"),
        )
        self.make_line(
            receipt, 1, product_id=PRODUTO_ARROZ, presentation_id=APRESENTACAO_ARROZ,
            review_state="CONFIRMED", reviewed=True, line_total=Decimal("20.00"),
        )

        result = consolidate_receipt(self.conn, receipt)

        self.assertEqual(result["status"], "DONE")
        self.assertTrue(result["complete"])
        self.assertEqual(result["blockers"], [])

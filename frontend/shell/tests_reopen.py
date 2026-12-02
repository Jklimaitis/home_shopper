"""Reabrir uma linha decidida — ação do titular, com PRG e recusa do servidor.

O que cada bloco prova:

* o botão existe só onde há decisão a desfazer (linha decidida, não descartada);
* `POST` devolve **303** para a nota, na linha reaberta, com `?ok=REOPENED`;
* a página de destino mostra o aviso "Decisão desfeita" e o texto que explica o
  que aconteceu com o vínculo e com a solicitação de catálogo;
* recusa do servidor (409: linha consolidada) vira aviso na própria página, com
  o motivo que veio da API — sem redirect;
* POST sem CSRF é rejeitado.
"""
from unittest import mock

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client

RECEIPT = "aaaaaaaa-0000-4000-8000-0000000000aa"
LINE_CONFIRMED = "11111111-0000-4000-8000-0000000000a3"
LINE_PENDING = "11111111-0000-4000-8000-0000000000a1"
PRODUCT = "22222222-0000-4000-8000-0000000000b1"
PRESENTATION = "33333333-0000-4000-8000-0000000000b2"


def queue_item():
    return {
        "staging_receipt_id": RECEIPT, "source": "SEFAZ", "status": "IN_REVIEW",
        "store_name": "Mercado Sintético", "issued_at": "2026-06-15",
        "total_gross": "10.00", "discount_total": "0.00", "amount_paid": "10.00",
        "total_computed": "10.00", "divergence_cents": 0, "total_lines": 1,
        "lines_to_review": 1, "lines_skipped": 0, "unmatched_lines": 0,
    }


def linha(line_id, **overrides):
    base = {
        "id": line_id, "line_no": 1, "description_raw": "LEITE UHT INTEGRAL 1L",
        "store_code": None, "sale_unit": "UN", "quantity": "1.000",
        "unit_price": "4.99", "discount_line": "0.00", "line_total": "4.99",
        "product_id": PRODUCT, "presentation_id": PRESENTATION,
        "match_source": "MANUAL", "review_state": "CONFIRMED", "reviewed": True,
        "discarded": False, "match_note": None, "match_note_parsed": None,
    }
    base.update(overrides)
    return base


def payload(lines):
    return {
        "receipt_id": RECEIPT,
        "progress": {"total": len(lines), "resolved": 1, "pending": 0, "skipped": 0,
                     "discarded": 0, "consolidated": None},
        "lines": lines,
    }


def preview():
    return {
        "receipt_id": RECEIPT, "status": "IN_REVIEW", "store_known": True,
        "declared_date": "2026-06-15", "total_lines": 1, "confirmed_lines": 1,
        "pending_lines": 0, "no_match_lines": 0, "consolidated_line_count": 0,
        "purchase_note_id": None, "blockers": [], "complete": False, "incomplete": True,
    }


@override_settings(PROGRESSIVE_LOADING=False)
class ReopenTests(SimpleTestCase):
    def _render(self, lines):
        with mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]), \
             mock.patch.object(api_client, "fetch_receipt_lines", return_value=payload(lines)), \
             mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()):
            return self.client.get(reverse("shell:review_detail", args=[RECEIPT]))

    def _post(self, *, resultado=None, erro=None):
        patches = [
            mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]),
            mock.patch.object(api_client, "fetch_receipt_lines",
                              return_value=payload([linha(LINE_CONFIRMED)])),
            mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()),
        ]
        if erro is not None:
            patches.append(mock.patch.object(api_client, "reopen_line", side_effect=erro))
        else:
            patches.append(mock.patch.object(api_client, "reopen_line", return_value=resultado))
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return self.client.post(reverse("shell:review_reopen", args=[RECEIPT, LINE_CONFIRMED]))

    def test_the_button_appears_only_on_a_decided_line(self):
        decidida = self._render([linha(LINE_CONFIRMED)])
        self.assertContains(decidida, "Reabrir linha")
        # A linha pendente recebe o formulário de decisão, não o de reabrir.
        pendente = self._render([linha(LINE_PENDING, review_state="PENDING", reviewed=False,
                                       product_id=None, presentation_id=None,
                                       match_source="NONE")])
        self.assertNotContains(pendente, "Reabrir linha")

    def test_done_note_offers_reopen_only_while_the_line_is_not_consolidated(self):
        """Nota fora da fila (DONE) só reabre linha cujo preço não foi consolidado."""
        from .review_queue import line_rows

        livre = line_rows([linha(LINE_CONFIRMED, consolidated=False)], receipt_in_review=False)
        self.assertTrue(livre[0]["can_reopen"])

        consolidada = line_rows([linha(LINE_CONFIRMED, consolidated=True)], receipt_in_review=False)
        self.assertFalse(consolidada[0]["can_reopen"])

    def test_a_discarded_line_gets_no_reopen(self):
        pagina = self._render([linha(LINE_CONFIRMED, discarded=True)])
        self.assertNotContains(pagina, "Reabrir linha")

    def test_reopen_redirects_to_the_line_with_the_notice(self):
        response = self._post(resultado=payload([linha(LINE_PENDING, review_state="PENDING",
                                                       reviewed=False, product_id=None,
                                                       presentation_id=None, match_source="NONE")]))
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response["Location"].endswith(f"?ok=REOPENED#linha-{LINE_CONFIRMED}"))

    def test_the_notice_explains_what_was_undone(self):
        with mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]), \
             mock.patch.object(api_client, "fetch_receipt_lines",
                               return_value=payload([linha(LINE_PENDING, review_state="PENDING",
                                                           reviewed=False, product_id=None,
                                                           presentation_id=None,
                                                           match_source="NONE")])), \
             mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()):
            pagina = self.client.get(
                reverse("shell:review_detail", args=[RECEIPT]) + "?ok=REOPENED"
            )
        self.assertContains(pagina, "Decisão desfeita")
        self.assertContains(pagina, "voltou a dever decisão")
        self.assertContains(pagina, "solicitação de catálogo")

    def test_a_consolidated_line_is_refused_with_the_server_reason(self):
        response = self._post(
            erro=api_client.ApiConflict(
                "409",
                detail="staging line X is already consolidated (receipt Y, line 1)",
            )
        )
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "recusada pelo estado atual", status_code=409)
        self.assertContains(response, "already consolidated", status_code=409)

    def test_post_without_csrf_is_rejected(self):
        csrf_client = Client(enforce_csrf_checks=True)
        with mock.patch.object(api_client, "reopen_line",
                               side_effect=AssertionError("não deveria chamar a API")):
            response = csrf_client.post(
                reverse("shell:review_reopen", args=[RECEIPT, LINE_CONFIRMED])
            )
        self.assertEqual(response.status_code, 403)

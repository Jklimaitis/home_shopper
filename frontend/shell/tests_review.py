"""Testes da Tela 4 (fila de revisão) contra uma API falsa, sem banco e sem rede.

O que cada bloco prova — os critérios de aceite do card FE-006:

* a fila sai **na ordem do servidor** (nada é reordenado no template);
* cabeçalho e totais da nota vêm da **fila**, não do detalhe;
* a decisão é um formulário SSR com CSRF que vira `PATCH` de UMA linha; a
  resposta da API substitui o estado (nenhum contador é recalculado aqui);
* "pular" grava `SKIPPED` e a linha continua devendo decisão
  (`lines_to_review` não cai);
* o CTA da consolidação só habilita com `blockers` vazio e linha aprovada
  aguardando consolidação; a recusa do servidor aparece como veio;
* `progress.consolidated = null` é desconhecido, nunca zero;
* `discarded` aparece distinto de pendente e não recebe decisão;
* nada em massa, nada implícito, nenhuma escrita no catálogo;
* 401/403/409/422/503 com textos e status distintos; erro de API nunca vira
  tela vazia;
* nenhuma URL de API, bearer ou `<script>` chega ao navegador.
"""
from unittest import mock
import json

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client

RECEIPT = "aaaaaaaa-0000-4000-8000-0000000000aa"
RECEIPT_B = "bbbbbbbb-0000-4000-8000-0000000000bb"
RECEIPT_C = "cccccccc-0000-4000-8000-0000000000cc"
MISSING = "eeeeeeee-0000-4000-8000-0000000000ff"

LINE_PENDING = "11111111-0000-4000-8000-0000000000a1"
LINE_SKIPPED = "11111111-0000-4000-8000-0000000000a2"
LINE_CONFIRMED = "11111111-0000-4000-8000-0000000000a3"
LINE_DISCARDED = "11111111-0000-4000-8000-0000000000a4"

PRODUCT = "22222222-0000-4000-8000-0000000000b1"
PRESENTATION = "33333333-0000-4000-8000-0000000000b2"
PRODUCT_2 = "22222222-0000-4000-8000-0000000000b3"
PRESENTATION_2 = "33333333-0000-4000-8000-0000000000b4"


def queue_item(
    receipt_id=RECEIPT,
    *,
    store="Mercado Sintético",
    divergence=0,
    to_review=1,
    skipped=0,
    total=2,
    unmatched=1,
    status="IN_REVIEW",
    issued="2026-06-15",
    paid="10.00",
    gross="10.00",
    computed="10.00",
):
    return {
        "staging_receipt_id": receipt_id,
        "source": "SEFAZ",
        "status": status,
        "store_name": store,
        "issued_at": issued,
        "total_gross": gross,
        "discount_total": "0.00",
        "amount_paid": paid,
        "total_computed": computed,
        "divergence_cents": divergence,
        "total_lines": total,
        "lines_to_review": to_review,
        "lines_skipped": skipped,
        "unmatched_lines": unmatched,
    }


def line(line_id=LINE_PENDING, **overrides):
    base = {
        "id": line_id,
        "line_no": 1,
        "description_raw": "LEITE UHT INTEGRAL 1L",
        "store_code": None,
        "sale_unit": "UN",
        "quantity": "2.000",
        "unit_price": "4.99",
        "discount_line": "0.00",
        "line_total": "9.98",
        "product_id": None,
        "presentation_id": None,
        "match_source": "NONE",
        "review_state": "PENDING",
        "reviewed": False,
        "discarded": False,
        "match_note": None,
        "match_note_parsed": None,
    }
    base.update(overrides)
    return base


def pending_line(candidates=False):
    note = (
        {
            "reason": "ambiguous_description",
            "candidates": [
                {"presentation_id": PRESENTATION, "product_id": PRODUCT},
                {"presentation_id": PRESENTATION_2, "product_id": PRODUCT_2},
            ],
        }
        if candidates
        else {"reason": "no_match"}
    )
    return line(
        LINE_PENDING,
        match_note='{"reason": "ambiguous_description"}',
        match_note_parsed=note,
    )


def proposed_line(line_id=LINE_PENDING, *, source="DESCRIPTION",
                  reason="description", confidence=0.9):
    """Linha PENDING com vínculo proposto pelo matcher (produto+apresentação)."""
    note = {"reason": reason, "confidence": confidence}
    return line(
        line_id,
        product_id=PRODUCT,
        presentation_id=PRESENTATION,
        match_source=source,
        match_note=json.dumps(note),
        match_note_parsed=note,
    )


def lines_payload(lines, *, progress=None):
    if progress is None:
        progress = {
            "total": len(lines),
            "resolved": 0,
            "pending": len(lines),
            "skipped": 0,
            "discarded": 0,
            "consolidated": None,
        }
    return {"receipt_id": RECEIPT, "progress": progress, "lines": lines}


def preview(**overrides):
    base = {
        "receipt_id": RECEIPT,
        "status": "IN_REVIEW",
        "store_known": True,
        "declared_date": "2026-06-15",
        "total_lines": 2,
        "confirmed_lines": 1,
        "pending_lines": 1,
        "no_match_lines": 0,
        "consolidated_line_count": 0,
        "purchase_note_id": None,
        "blockers": [],
        "complete": False,
        "incomplete": True,
    }
    base.update(overrides)
    return base


def detail_url(receipt_id=RECEIPT):
    return reverse("shell:review_detail", args=[receipt_id])


def decide_url(line_id=LINE_PENDING, receipt_id=RECEIPT):
    return reverse("shell:review_decide", args=[receipt_id, line_id])


def consolidate_url(receipt_id=RECEIPT):
    return reverse("shell:review_consolidate", args=[receipt_id])


@override_settings(PROGRESSIVE_LOADING=False)
class ReviewQueueTests(SimpleTestCase):
    """Fila por nota: ordem do servidor, cabeçalho da fila, estados distintos."""

    def _queue(self, receipts):
        return mock.patch.object(api_client, "list_staging_receipts", return_value=receipts)

    def test_queue_keeps_the_server_order_and_never_reorders(self):
        # O servidor manda divergência 0 primeiro e 500 depois: a tela não pode
        # "melhorar" a ordem — quem ordena é o ORDER BY do servidor.
        receipts = [
            queue_item(RECEIPT, store="Nota primeiro", divergence=0, issued="2026-01-01"),
            queue_item(RECEIPT_B, store="Nota segunda", divergence=500, issued="2026-02-02"),
            queue_item(RECEIPT_C, store="Nota terceira", divergence=120, issued=None),
        ]
        with self._queue(receipts):
            response = self.client.get(reverse("shell:review"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        positions = [
            content.index("Nota primeiro"),
            content.index("Nota segunda"),
            content.index("Nota terceira"),
        ]
        self.assertEqual(positions, sorted(positions))

    def test_queue_shows_the_counters_that_come_from_the_queue(self):
        receipts = [queue_item(to_review=3, skipped=1, total=5, divergence=12, unmatched=2)]
        with self._queue(receipts):
            response = self.client.get(reverse("shell:review"))
        self.assertContains(response, "3 linhas devendo decisão")
        self.assertContains(response, "1 adiada")
        self.assertContains(response, "5 linhas na nota")
        self.assertContains(response, "2 sem produto")
        self.assertContains(response, "R$ 0,12 a mais que a soma das linhas")
        self.assertContains(response, "Revisar 3 linhas")

    def test_divergence_unknown_is_not_zero(self):
        receipts = [queue_item(divergence=None)]
        with self._queue(receipts):
            response = self.client.get(reverse("shell:review"))
        self.assertContains(response, "divergência não calculada")
        self.assertNotContains(response, "sem divergência declarada")

    def test_empty_queue_is_a_distinct_state(self):
        with self._queue([]):
            response = self.client.get(reverse("shell:review"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nenhuma nota em revisão")
        self.assertNotContains(response, "Notas na fila")

    def test_api_unavailable_is_a_503_with_its_own_text(self):
        with mock.patch.object(
            api_client, "list_staging_receipts", side_effect=api_client.ApiUnavailable("503")
        ):
            response = self.client.get(reverse("shell:review"))
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, "A revisão está indisponível", status_code=503)

    def test_unauthorized_points_to_a_new_login(self):
        with mock.patch.object(
            api_client, "list_staging_receipts", side_effect=api_client.ApiUnauthorized("401")
        ):
            response = self.client.get(reverse("shell:review"))
        self.assertEqual(response.status_code, 401)
        self.assertContains(response, "Sessão encerrada", status_code=401)
        self.assertContains(response, "Já entrei, recarregar", status_code=401)

    def test_read_route_does_not_accept_post(self):
        self.assertEqual(self.client.post(reverse("shell:review")).status_code, 405)

    def test_queue_points_a_note_without_pending_lines_to_the_confirmation(self):
        """Nota sem linha a decidir: a fila precisa de link que funcione.

        O ramo só renderiza quando `lines_to_review == 0`, e as fixtures antigas
        sempre tinham pendência — foi assim que um `{% url %}` com a chave errada
        chegou em produção e derrubou a fila com NoReverseMatch.
        """
        sem_pendencia = queue_item(to_review=0, unmatched=3, total=3, status="PENDING")
        with self._queue([queue_item(), sem_pendencia]):
            response = self.client.get(reverse("shell:review"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("conferir a consolidação", content)
        self.assertIn(f"/review/{RECEIPT}/#review-confirmation-title", content)

    def test_streaming_sends_the_skeleton_before_the_queue(self):
        with override_settings(PROGRESSIVE_LOADING=True), self._queue([queue_item()]):
            response = self.client.get(reverse("shell:review"))
            content = b"".join(response.streaming_content).decode()
        self.assertIn("Lendo a fila de revisão", content)
        self.assertIn("Mercado Sintético", content)
        self.assertLess(
            content.index("Lendo a fila de revisão"), content.index("Mercado Sintético")
        )


@override_settings(PROGRESSIVE_LOADING=False)
class ReviewDetailTests(SimpleTestCase):
    """Dois níveis: revisão das linhas e confirmação da nota."""

    def _detail(self, *, receipts=None, payload=None, preview_payload=None, preview_error=None):
        receipts = receipts if receipts is not None else [queue_item()]
        payload = payload if payload is not None else lines_payload([pending_line()])
        preview_payload = preview_payload if preview_payload is not None else preview()
        patches = [
            mock.patch.object(api_client, "list_staging_receipts", return_value=receipts),
            mock.patch.object(api_client, "fetch_receipt_lines", return_value=payload),
        ]
        if preview_error is not None:
            patches.append(
                mock.patch.object(
                    api_client, "fetch_consolidation_preview", side_effect=preview_error
                )
            )
        else:
            patches.append(
                mock.patch.object(
                    api_client, "fetch_consolidation_preview", return_value=preview_payload
                )
            )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return self.client.get(detail_url())

    def test_note_with_no_match_lines_offers_the_curation_route(self):
        """Sem produto não há item aprovado — a nota aponta para a curadoria."""
        sem_produto = line(LINE_SKIPPED, review_state="NO_MATCH", reviewed=True,
                           match_note="sem correspondencia",
                           match_note_parsed={"reason": "no_match"})
        payload = lines_payload(
            [sem_produto],
            progress={"total": 1, "resolved": 1, "pending": 0, "skipped": 0,
                      "discarded": 0, "consolidated": 0},
        )
        response = self._detail(payload=payload,
                                preview_payload=preview(confirmed_lines=0, pending_lines=0,
                                                        no_match_lines=1, total_lines=1))
        content = response.content.decode()
        self.assertIn("Curar os itens desta nota", content)
        self.assertIn(f"?recibo={RECEIPT}", content)

    def test_note_with_nothing_to_decide_puts_the_confirmation_first(self):
        """Nota só com "não é nenhum": 32 cartões escondiam o único passo restante."""
        sem_produto = line(LINE_SKIPPED, review_state="NO_MATCH", reviewed=True,
                           match_note="sem correspondencia",
                           match_note_parsed={"reason": "no_match"})
        payload = lines_payload(
            [sem_produto],
            progress={"total": 1, "resolved": 1, "pending": 0, "skipped": 0,
                      "discarded": 0, "consolidated": 0},
        )
        response = self._detail(payload=payload,
                                preview_payload=preview(confirmed_lines=0, pending_lines=0,
                                                        no_match_lines=1, total_lines=1))
        content = response.content.decode()
        self.assertLess(
            content.index("2. Confirmação da nota"),
            content.index("Linha 1"),
            "a confirmação apareceu depois das linhas",
        )

    def test_note_with_lines_to_decide_offers_a_jump_link(self):
        response = self._detail()
        content = response.content.decode()
        self.assertIn("Conferir e consolidar esta nota", content)
        # Com linha devendo decisão a confirmação continua no fim, uma vez só.
        self.assertEqual(content.count("2. Confirmação da nota"), 1)

    def test_header_comes_from_the_queue_not_from_the_detail(self):
        # A nota tem 4 linhas devendo decisão na fila; o detalhe diz pending=0.
        # O cabeçalho tem de repetir a fila, e os contadores do detalhe são os
        # do detalhe — cada número com UMA fonte.
        receipts = [queue_item(to_review=4, total=6)]
        payload = lines_payload(
            [pending_line()],
            progress={"total": 6, "resolved": 6, "pending": 0, "skipped": 0,
                      "discarded": 0, "consolidated": None},
        )
        response = self._detail(receipts=receipts, payload=payload)
        self.assertContains(response, "4 linhas devendo decisão")
        self.assertContains(response, "6 linhas na nota")

    def test_consolidated_null_is_unknown_and_never_zero(self):
        response = self._detail()
        self.assertContains(response, "desconhecido: a leitura de linhas não consulta a consolidação")
        self.assertNotContains(response, "0 linhas consolidadas")

    def test_discarded_line_is_distinct_and_takes_no_decision(self):
        payload = lines_payload(
            [
                pending_line(),
                line(LINE_DISCARDED, review_state="PENDING", discarded=True,
                     description_raw="LINHA COM ERRO DE OCR"),
            ],
            progress={"total": 2, "resolved": 0, "pending": 1, "skipped": 0,
                      "discarded": 1, "consolidated": None},
        )
        response = self._detail(payload=payload)
        self.assertContains(response, "fora da revisão (descartada)")
        self.assertContains(response, "Linha descartada: está fora da revisão")
        # Uma linha decidível, uma descartada: um único formulário de decisão.
        self.assertEqual(response.content.decode().count("/decide/"), 1)

    def test_bulk_confirm_button_lists_only_proposed_pending_lines(self):
        payload = lines_payload(
            [
                proposed_line(LINE_PENDING, reason="description", confidence=0.9),
                line(
                    "11111111-0000-4000-8000-0000000000a5",
                    line_no=2,
                    product_id=PRODUCT_2,
                    presentation_id=PRESENTATION_2,
                    match_source="BARCODE",
                    match_note='{"reason":"gtin_candidate_from_store_code"}',
                    match_note_parsed={"reason": "gtin_candidate_from_store_code"},
                ),
                pending_line(),
            ]
        )
        response = self._detail(payload=payload)
        content = response.content.decode()
        self.assertIn("confirm-proposals/", content)
        self.assertIn("Confirmar as 2 sugestões do matcher", content)
        self.assertIn("1 por código de barras", content)
        self.assertIn("1 por descrição da loja", content)
        # A linha sem proposta continua com a decisão individual.
        self.assertIn("/decide/", content)

    def test_bulk_confirm_button_is_absent_without_proposed_lines(self):
        response = self._detail()
        content = response.content.decode()
        self.assertNotIn("confirm-proposals/", content)
        self.assertNotIn("Sugestões do matcher prontas para confirmar", content)

    def test_only_one_form_per_decidable_line_and_no_bulk_action(self):
        payload = lines_payload(
            [
                pending_line(),
                line(LINE_SKIPPED, review_state="SKIPPED", match_note_parsed={"reason": "no_match"}),
                line(LINE_CONFIRMED, review_state="CONFIRMED", reviewed=True,
                     product_id=PRODUCT, presentation_id=PRESENTATION),
            ]
        )
        response = self._detail(payload=payload)
        content = response.content.decode()
        # PENDING e SKIPPED ainda devem decisão → dois formulários de decisão.
        self.assertEqual(content.count("/decide/"), 2)
        for forbidden in ("Confirmar todos", "confirmar todos", "Aprovar todas", "as de confiança"):
            self.assertNotIn(forbidden, content)

    @override_settings(PROGRESSIVE_LOADING=True)
    def test_forms_carry_a_csrf_token(self):
        for patcher in (
            mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]),
            mock.patch.object(
                api_client, "fetch_receipt_lines", return_value=lines_payload([pending_line()])
            ),
            mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(detail_url())
        content = b"".join(response.streaming_content).decode() if response.streaming else ""
        self.assertIn('name="csrfmiddlewaretoken"', content)
        self.assertIn("csrftoken", response.cookies)

    def test_blockers_disable_the_cta_and_are_shown_verbatim(self):
        blocker = (
            "data declarada ausente (issued_at NULL): a revisao humana informa a data da nota, "
            "nunca a data da revisao"
        )
        response = self._detail(preview_payload=preview(blockers=[blocker]))
        self.assertContains(response, blocker)
        self.assertContains(response, "CTA desabilitado: o servidor informou bloqueio")
        self.assertContains(response, 'disabled aria-disabled="true"')

    def test_cta_is_enabled_with_no_blockers_and_an_approved_line_waiting(self):
        response = self._detail(
            preview_payload=preview(confirmed_lines=2, consolidated_line_count=0, blockers=[])
        )
        content = response.content.decode()
        self.assertIn("Consolidar itens aprovados", content)
        self.assertNotIn('disabled aria-disabled="true"', content)

    def test_cta_is_disabled_when_there_is_nothing_approved_to_consolidate(self):
        response = self._detail(
            preview_payload=preview(confirmed_lines=2, consolidated_line_count=2, blockers=[])
        )
        self.assertContains(response, "CTA desabilitado: não há linha aprovada aguardando consolidação")
        self.assertContains(response, 'disabled aria-disabled="true"')

    def test_consolidation_preview_failure_keeps_the_lines_and_disables_the_cta(self):
        response = self._detail(preview_error=api_client.ApiUnavailable("503"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "LEITE UHT INTEGRAL 1L")
        self.assertContains(response, "O resumo da consolidação não pôde ser lido")
        self.assertContains(response, "O CTA fica desabilitado")
        self.assertContains(response, 'disabled aria-disabled="true"')

    def test_note_outside_the_queue_is_read_only(self):
        response = self._detail(receipts=[queue_item(RECEIPT_B)])
        self.assertContains(response, "Esta nota não está na fila de revisão")
        self.assertContains(response, "Nota sem cabeçalho na fila")
        self.assertNotContains(response, "/decide/")

    def test_invalid_receipt_id_is_404_not_500(self):
        response = self.client.get(reverse("shell:review_detail", args=["nao-e-uuid"]))
        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Nota ou linha não encontrada", status_code=404)

    def test_lines_not_found_is_404(self):
        with mock.patch.object(
            api_client, "list_staging_receipts", return_value=[queue_item()]
        ), mock.patch.object(
            api_client, "fetch_receipt_lines", side_effect=api_client.ApiNotFound("404")
        ):
            response = self.client.get(detail_url(MISSING))
        self.assertEqual(response.status_code, 404)

    def test_lines_unauthorized_is_401_with_login_text(self):
        with mock.patch.object(
            api_client, "list_staging_receipts", return_value=[queue_item()]
        ), mock.patch.object(
            api_client, "fetch_receipt_lines", side_effect=api_client.ApiUnauthorized("401")
        ):
            response = self.client.get(detail_url())
        self.assertEqual(response.status_code, 401)
        self.assertContains(response, "Sessão encerrada", status_code=401)

    def test_candidates_are_shown_without_inventing_a_product_name(self):
        response = self._detail(payload=lines_payload([pending_line(candidates=True)]))
        self.assertContains(response, f"produto {PRODUCT} · apresentação {PRESENTATION}")
        self.assertContains(response, "A API não manda nome de produto no candidato")
        self.assertContains(response, "mais de uma descrição compatível no catálogo")

    def test_the_suggestion_shows_the_product_name_and_not_the_uuid(self):
        # O matcher já deixou o vínculo na linha. O card mostrava só
        # "produto <uuid>", então quem revisava não sabia que a linha já vinha
        # casada com "mexerica morgot kg" -- e refazia a busca à mão.
        payload = lines_payload([line(
            LINE_PENDING,
            product_id=PRODUCT,
            presentation_id=PRESENTATION,
            match_source="DESCRIPTION",
            match_note='{"reason": "description", "confidence": 0.9}',
            match_note_parsed={"reason": "description", "confidence": 0.9},
            product_name="mexerica morgot kg",
            product_brand=None,
            presentation_label="peso (KG)",
            match_confidence=0.9,
        )])
        response = self._detail(payload=payload)
        self.assertContains(response, "Parece ser:")
        self.assertContains(response, "mexerica morgot kg")
        self.assertContains(response, "confiança 90%")
        # O UUID sai da vista e vai para o campo oculto que o botão envia.
        self.assertNotContains(response, f"produto {PRODUCT}")
        self.assertContains(response, f'name="product_id" value="{PRODUCT}"')

    def test_a_line_without_suggestion_says_the_catalog_has_no_match(self):
        response = self._detail()
        self.assertContains(response, "Sem sugestão do matcher")

    def test_no_api_url_bearer_or_script_reaches_the_browser(self):
        with self.settings(API_BASE_URL="http://127.0.0.1:9999", API_TOKEN="token-secreto-de-teste"):
            response = self._detail()
        content = response.content.decode()
        self.assertNotIn("127.0.0.1:9999", content)
        self.assertNotIn("token-secreto-de-teste", content)
        self.assertNotIn("<script", content)
        self.assertNotIn("style=", content)


@override_settings(PROGRESSIVE_LOADING=False)
class ReviewDecideTests(SimpleTestCase):
    """Decisão por linha: formulário SSR → PATCH de UMA linha → estado do servidor."""

    def _post(self, data, *, decision):
        """`decision` são os kwargs do mock de `decide_line`; devolve a resposta e o mock."""
        with mock.patch.object(
            api_client, "list_staging_receipts", return_value=[queue_item()]
        ), mock.patch.object(
            api_client, "fetch_receipt_lines", return_value=lines_payload([pending_line()])
        ), mock.patch.object(
            api_client, "fetch_consolidation_preview", return_value=preview()
        ):
            with mock.patch.object(api_client, "decide_line", **decision) as sent:
                response = self.client.post(decide_url(), data)
        return response, sent

    def _following(self, response, payload):
        """GET do destino do redirect (POST -> redirect -> GET).

        O destino é a própria página de detalhe com `?ok=<decisão>` e a âncora
        da linha; aqui a leitura devolve o estado atualizado.
        """
        with mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]), \
             mock.patch.object(api_client, "fetch_receipt_lines", return_value=payload), \
             mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()):
            return self.client.get(response["Location"].split("#")[0])

    def test_confirm_sends_the_selected_candidate_and_redirects_to_the_line(self):
        # Se o detalhe fosse relido, o contador viria do GET — aqui o GET
        # estoura de propósito: o estado tem de vir do corpo do PATCH.
        updated = lines_payload(
            [line(LINE_PENDING, review_state="CONFIRMED", reviewed=True,
                  product_id=PRODUCT, presentation_id=PRESENTATION)],
            progress={"total": 1, "resolved": 1, "pending": 0, "skipped": 0,
                      "discarded": 0, "consolidated": None},
        )
        response, sent = self._post(
            {"decision": "CONFIRMED", "candidate": f"{PRODUCT}|{PRESENTATION}"},
            decision={"return_value": updated},
        )
        sent.assert_called_once_with(
            RECEIPT, LINE_PENDING,
            {"decision": "CONFIRMED", "product_id": PRODUCT, "presentation_id": PRESENTATION},
        )
        # PRG: 303 para a página da nota, na linha decidida, com o aviso na query.
        self.assertEqual(response.status_code, 303)
        self.assertEqual(
            response["Location"],
            f"{reverse('shell:review_detail', args=[RECEIPT])}?ok=CONFIRMED#linha-{LINE_PENDING}",
        )
        seguida = self._following(response, updated)
        self.assertContains(seguida, "Decisão gravada")
        self.assertContains(seguida, "0 linhas devendo decisão")

    def test_skip_persists_and_the_line_still_owes_a_decision(self):
        # D1: pular grava SKIPPED, reviewed continua FALSE, a linha continua em
        # lines_to_review e o card volta a oferecer decisão.
        updated = lines_payload(
            [line(LINE_SKIPPED, review_state="SKIPPED", reviewed=False,
                  match_note_parsed={"reason": "no_match"})],
            progress={"total": 1, "resolved": 0, "pending": 0, "skipped": 1,
                      "discarded": 0, "consolidated": None},
        )
        response, sent = self._post({"decision": "SKIPPED"}, decision={"return_value": updated})
        sent.assert_called_once_with(RECEIPT, LINE_PENDING, {"decision": "SKIPPED"})
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response["Location"].endswith(f"?ok=SKIPPED#linha-{LINE_PENDING}"))
        seguida = self._following(response, updated)
        self.assertContains(seguida, "1 linha devendo decisão")
        self.assertContains(seguida, "adiada — continua devendo decisão")
        self.assertContains(seguida, "Pular grava o adiamento")
        # A linha adiada continua decidível: o formulário existe de novo.
        self.assertContains(seguida, "/decide/")

    def test_no_match_requires_a_reason_before_touching_the_api(self):
        response, sent = self._post(
            {"decision": "NO_MATCH", "reason": "   "},
            decision={"side_effect": AssertionError("não deveria chamar a API")},
        )
        self.assertEqual(response.status_code, 422)
        sent.assert_not_called()
        self.assertContains(response, "precisa de um motivo", status_code=422)

    def test_confirm_without_candidate_or_ids_is_refused(self):
        response, sent = self._post(
            {"decision": "CONFIRMED"},
            decision={"side_effect": AssertionError("não deveria chamar a API")},
        )
        self.assertEqual(response.status_code, 422)
        sent.assert_not_called()
        self.assertContains(response, "A tela não escolhe um vínculo por você", status_code=422)

    def test_identifiers_must_be_uuids(self):
        response, sent = self._post(
            {"decision": "CONFIRMED", "product_id": "nao-e-uuid", "presentation_id": PRESENTATION},
            decision={"side_effect": AssertionError("não deveria chamar a API")},
        )
        self.assertEqual(response.status_code, 422)
        sent.assert_not_called()
        self.assertContains(response, "precisa ser um identificador válido", status_code=422)

    def test_conflict_and_forbidden_are_distinct_states(self):
        response, _ = self._post(
            {"decision": "SKIPPED"},
            decision={
                "side_effect": api_client.ApiConflict(
                    "409", detail="Linha já decidida (CONFIRMED)"
                )
            },
        )
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "A decisão foi recusada pelo estado atual", status_code=409)
        self.assertContains(response, "Linha já decidida (CONFIRMED)", status_code=409)

        response, _ = self._post(
            {"decision": "SKIPPED"},
            decision={
                "side_effect": api_client.ApiForbidden(
                    "403", detail="Nota não disponível para este titular"
                )
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "não está sob a autoridade deste titular", status_code=403)
        self.assertContains(response, "Nota não disponível para este titular", status_code=403)

    def test_api_422_is_a_distinct_state(self):
        response, _ = self._post(
            {"decision": "SKIPPED"},
            decision={
                "side_effect": api_client.ApiInvalidRequest("422", detail="payload inválido")
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertContains(response, "O servidor recusou o payload da decisão", status_code=422)

    def test_unauthorized_on_write_points_to_login(self):
        response, _ = self._post(
            {"decision": "SKIPPED"},
            decision={"side_effect": api_client.ApiUnauthorized("401")},
        )
        self.assertEqual(response.status_code, 401)
        self.assertContains(response, "Sessão encerrada", status_code=401)

    @override_settings(PROGRESSIVE_LOADING=True)
    def test_post_without_csrf_token_is_rejected(self):
        csrf_client = Client(enforce_csrf_checks=True)
        with mock.patch.object(
            api_client, "list_staging_receipts", return_value=[queue_item()]
        ), mock.patch.object(
            api_client, "decide_line", side_effect=AssertionError("não deveria chamar a API")
        ):
            response = csrf_client.post(decide_url(), {"decision": "SKIPPED"})
        self.assertEqual(response.status_code, 403)

    def test_unknown_decision_is_refused(self):
        response, sent = self._post(
            {"decision": "CONFIRM_ALL"},
            decision={"side_effect": AssertionError("não deveria chamar a API")},
        )
        self.assertEqual(response.status_code, 422)
        sent.assert_not_called()
        self.assertContains(response, "Escolha uma das três decisões", status_code=422)


@override_settings(PROGRESSIVE_LOADING=False)
class ReviewConsolidateTests(SimpleTestCase):
    """Consolidação como etapa separada, com a recusa do servidor visível."""

    def _post(self, consolidation, preview_payload=None):
        """`consolidation` são os kwargs do mock; devolve a resposta e o mock."""
        with mock.patch.object(
            api_client, "list_staging_receipts", return_value=[queue_item()]
        ), mock.patch.object(
            api_client, "fetch_receipt_lines", return_value=lines_payload([pending_line()])
        ), mock.patch.object(
            api_client,
            "fetch_consolidation_preview",
            return_value=preview_payload if preview_payload is not None else preview(),
        ):
            with mock.patch.object(
                api_client, "consolidate_receipt", **consolidation
            ) as sent:
                response = self.client.post(consolidate_url())
        return response, sent

    def test_successful_consolidation_shows_the_partial_result(self):
        result = {
            "receipt_id": RECEIPT,
            "written": True,
            "status": "IN_REVIEW",
            "blockers": [],
            "purchase_note_id": "44444444-0000-4000-8000-0000000000c1",
            "consolidated_lines": 1,
            "pending_lines": 1,
            "complete": False,
        }
        response, sent = self._post({"return_value": result})
        sent.assert_called_once_with(RECEIPT)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Consolidação parcial gravada")
        self.assertContains(response, "Linhas na camada confiável desta nota: 1")
        self.assertContains(response, "NÃO é apresentada como concluída")
        self.assertContains(response, "Nada foi criado ou alterado no catálogo global")

    def test_blocked_consolidation_shows_the_server_message_and_blockers(self):
        blocker = "estabelecimento ausente (store_id NULL)"
        response, _ = self._post(
            {
                "side_effect": api_client.ApiConflict(
                    "409",
                    detail={
                        "message": "Consolidação bloqueada",
                        "blockers": [blocker],
                        "pending_lines": 1,
                        "status": "IN_REVIEW",
                    },
                )
            }
        )
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, "Consolidação bloqueada", status_code=409)
        self.assertContains(response, blocker, status_code=409)
        self.assertContains(response, "Bloqueios recusados pelo servidor (como vieram)", status_code=409)

    def test_consolidation_forbidden_is_distinct_from_conflict(self):
        response, _ = self._post(
            {
                "side_effect": api_client.ApiForbidden(
                    "403", detail="Nota não disponível para este titular"
                )
            }
        )
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "não está sob a autoridade deste titular", status_code=403)

    def test_consolidation_unavailable_is_503(self):
        response, _ = self._post({"side_effect": api_client.ApiUnavailable("503")})
        self.assertEqual(response.status_code, 503)
        self.assertContains(response, "A API não respondeu", status_code=503)


@override_settings(PROGRESSIVE_LOADING=False)
class ReviewBulkConfirmTests(SimpleTestCase):
    """Botão de confirmação em lote das sugestões do matcher (ação explícita)."""

    def _post(self, result):
        with mock.patch.object(
            api_client, "list_staging_receipts", return_value=[queue_item()]
        ), mock.patch.object(
            api_client, "fetch_receipt_lines",
            return_value=lines_payload([proposed_line(), pending_line()]),
        ), mock.patch.object(
            api_client, "fetch_consolidation_preview", return_value=preview()
        ), mock.patch.object(api_client, "confirm_proposals", **result) as sent:
            response = self.client.post(
                reverse("shell:review_confirm_proposals", args=[RECEIPT])
            )
        return response, sent

    def test_successful_bulk_confirmation_shows_the_result(self):
        response, sent = self._post({
            "return_value": {
                "receipt_id": RECEIPT,
                "confirmed_lines": 10,
                "conflict_lines": 0,
                "remaining_pending_lines": 0,
            }
        })
        sent.assert_called_once_with(RECEIPT)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sugestões confirmadas")
        self.assertContains(response, "10 linha(s) com sugestão do matcher foram confirmadas")
        self.assertContains(response, "Nada foi criado ou alterado no catálogo")

    def test_bulk_confirmation_reports_conflict_lines_kept_pending(self):
        response, _ = self._post({
            "return_value": {
                "receipt_id": RECEIPT,
                "confirmed_lines": 1,
                "conflict_lines": 2,
                "remaining_pending_lines": 3,
            }
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "2 linha(s) ficaram para revisão individual")
        self.assertContains(response, "3 linha(s) continuam pendentes")

    def test_bulk_confirmation_refusal_shows_server_detail(self):
        response, _ = self._post({
            "side_effect": api_client.ApiConflict(
                "409", detail="Nenhuma linha pendente com sugestão do matcher para confirmar"
            )
        })
        self.assertEqual(response.status_code, 409)
        self.assertContains(
            response, "Nenhuma linha pendente com sugestão do matcher para confirmar", status_code=409
        )

    def test_bulk_confirmation_with_invalid_receipt_is_404_without_api_call(self):
        with mock.patch.object(
            api_client, "confirm_proposals", side_effect=AssertionError("não deveria chamar")
        ) as sent:
            response = self.client.post(
                reverse("shell:review_confirm_proposals", args=["nao-e-uuid"])
            )
        self.assertEqual(response.status_code, 404)
        sent.assert_not_called()


class ReviewBoundaryTests(SimpleTestCase):
    """A tela não escreve no catálogo e não inventa rota."""

    def test_review_views_never_touch_the_catalog(self):
        source = (
            __import__("pathlib").Path(__file__).with_name("review_views.py").read_text()
        ) + (
            __import__("pathlib").Path(__file__).with_name("review_queue.py").read_text()
        )
        for forbidden in ("search_products", "list_stores", "/products", "catalog_write"):
            self.assertNotIn(forbidden, source)

    def test_only_review_functions_of_the_client_are_used(self):
        source = (
            __import__("pathlib").Path(__file__).with_name("review_views.py").read_text()
        )
        used = {name for name in dir(api_client) if f"api_client.{name}(" in source}
        self.assertTrue(used)
        self.assertTrue(
            used <= {
                "decide_line",
                "consolidate_receipt",
                "confirm_proposals",
                "fetch_consolidation_preview",
                "fetch_receipt_lines",
                "list_staging_receipts",
                # Reabrir é escrita de revisão, do titular, sobre a própria linha.
                "reopen_line",
                # Busca no catálogo compartilhado (ADR-0004) para o vínculo
                # manual: a revisão só oferece o par produto+apresentação que já
                # existe, e a leitura é pública como a da Tela 2.
                "search_catalog_options",
            },
            f"funções inesperadas usadas pela revisão: {used}",
        )

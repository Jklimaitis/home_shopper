"""Busca no catálogo dentro da linha de revisão (vínculo manual).

O que cada bloco prova:

* a tela de sempre não muda: sem `?buscar=`, nenhum formulário de busca é
  renderizado — a mudança é aditiva;
* `?buscar=<id>` abre a busca SÓ naquela linha e, abaixo de 2 caracteres, a
  tela explica em vez de chamar a API;
* com termo válido, o BFF lê `GET /catalog/options` e cada resultado carrega o
  par `produto|apresentação` no campo `candidate` — o mesmo caminho dos
  candidatos do matcher, então "vincular" vira o `PATCH` de UMA linha;
* falha de leitura vira painel em erro: a linha continua pendente, a página
  continua de pé e nada é decidido;
* linha que já não aceita decisão (confirmada, descartada, nota fora da fila)
  não recebe busca — a API recusaria o `PATCH` com 409/422;
* nada de URL de API, bearer ou `<script>` chega ao navegador.
"""
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client

RECEIPT = "aaaaaaaa-0000-4000-8000-0000000000aa"
LINE_PENDING = "11111111-0000-4000-8000-0000000000a1"
LINE_CONFIRMED = "11111111-0000-4000-8000-0000000000a3"
LINE_DISCARDED = "11111111-0000-4000-8000-0000000000a4"
PRODUCT = "22222222-0000-4000-8000-0000000000b1"
PRESENTATION = "33333333-0000-4000-8000-0000000000b2"


def queue_item(receipt_id=RECEIPT, **overrides):
    base = {
        "staging_receipt_id": receipt_id,
        "source": "SEFAZ",
        "status": "IN_REVIEW",
        "store_name": "Mercado Sintético",
        "issued_at": "2026-06-15",
        "total_gross": "10.00",
        "discount_total": "0.00",
        "amount_paid": "10.00",
        "total_computed": "10.00",
        "divergence_cents": 0,
        "total_lines": 1,
        "lines_to_review": 1,
        "lines_skipped": 0,
        "unmatched_lines": 1,
    }
    base.update(overrides)
    return base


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


def lines_payload(lines):
    return {
        "receipt_id": RECEIPT,
        "progress": {
            "total": len(lines),
            "resolved": 0,
            "pending": len(lines),
            "skipped": 0,
            "discarded": 0,
            "consolidated": None,
        },
        "lines": lines,
    }


def preview():
    return {
        "receipt_id": RECEIPT,
        "status": "IN_REVIEW",
        "store_known": True,
        "declared_date": "2026-06-15",
        "total_lines": 1,
        "confirmed_lines": 0,
        "pending_lines": 1,
        "no_match_lines": 0,
        "consolidated_line_count": 0,
        "purchase_note_id": None,
        "blockers": [],
        "complete": False,
        "incomplete": True,
    }


def options_payload(*options):
    return {
        "query": "leite",
        "matched": len(options),
        "returned": len(options),
        "has_more": False,
        "options": list(options),
    }


def option(product_id=PRODUCT, presentation_id=PRESENTATION, **overrides):
    base = {
        "product_id": product_id,
        "product_name": "LEITE UHT INTEGRAL 1L",
        "brand": "Italac",
        "base_unit": "ML",
        "presentation_id": presentation_id,
        "presentation_label": "1000 ML",
        "content_quantity": "1000.000000",
        "content_unit": "ML",
        "factor_base": "1000.000000",
    }
    base.update(overrides)
    return base


@override_settings(PROGRESSIVE_LOADING=False)
class ReviewLineSearchTests(SimpleTestCase):
    """A busca abre na linha pedida e só nela."""

    def detail(self, lines=None, *, query="", options=None, error=None):
        lines = lines if lines is not None else [line()]
        patches = [
            mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]),
            mock.patch.object(api_client, "fetch_receipt_lines", return_value=lines_payload(lines)),
            mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()),
        ]
        if error is not None:
            patches.append(
                mock.patch.object(api_client, "search_catalog_options", side_effect=error)
            )
        elif options is not None:
            patches.append(
                mock.patch.object(
                    api_client, "search_catalog_options", return_value=options_payload(*options)
                )
            )
        else:
            patches.append(
                mock.patch.object(
                    api_client,
                    "search_catalog_options",
                    side_effect=AssertionError("a tela chamou a busca sem termo válido"),
                )
            )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        url = reverse("shell:review_detail", args=[RECEIPT])
        return self.client.get(url + query)

    def test_the_affordance_is_collapsed_and_costs_no_read(self):
        response = self.detail()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        # A porta de entrada existe em toda linha decidível...
        self.assertIn("Procurar produto no catálogo", content)
        # ...fechada, e abrir não lê nada: só o envio do termo consulta a API.
        self.assertNotIn('class="review-search" open', content)
        self.assertNotIn("review-search__results", content)

    def test_the_link_is_offered_only_where_a_decision_is_possible(self):
        response = self.detail(
            [line(), line(LINE_CONFIRMED, review_state="CONFIRMED", reviewed=True),
             line(LINE_DISCARDED, discarded=True)]
        )
        content = response.content.decode()
        self.assertEqual(content.count("Procurar produto no catálogo"), 1)

    def test_short_term_explains_instead_of_calling_the_api(self):
        response = self.detail(query=f"?buscar={LINE_PENDING}&q=l")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Digite ao menos 2 letras")

    def test_a_valid_term_lists_the_pairs_ready_to_link(self):
        response = self.detail(query=f"?buscar={LINE_PENDING}&q=leite", options=[option()])
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("LEITE UHT INTEGRAL 1L", content)
        self.assertIn("Italac", content)
        self.assertIn("1000 ML", content)
        # O par exato que o formulário de decisão espera.
        self.assertIn(f'value="{PRODUCT}|{PRESENTATION}"', content)
        # Cada resultado decide por POST na rota da linha.
        self.assertIn(reverse("shell:review_decide", args=[RECEIPT, LINE_PENDING]), content)

    def test_a_search_without_results_says_so_and_links_nothing(self):
        response = self.detail(query=f"?buscar={LINE_PENDING}&q=zzzz", options=[])
        self.assertContains(response, "Nenhum produto do catálogo casa com este texto")
        self.assertNotIn(f'value="{PRODUCT}|{PRESENTATION}"', response.content.decode())

    def test_the_api_being_unavailable_keeps_the_line_pending(self):
        response = self.detail(
            query=f"?buscar={LINE_PENDING}&q=leite", error=api_client.ApiUnavailable("503")
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "não pôde ser lida")
        self.assertContains(response, "a linha continua pendente")

    def test_a_line_that_no_longer_accepts_a_decision_gets_no_search(self):
        response = self.detail(
            [line(LINE_CONFIRMED, review_state="CONFIRMED", reviewed=True)],
            query=f"?buscar={LINE_CONFIRMED}&q=leite",
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn("Procurar produto no catálogo", content)
        self.assertNotIn('class="review-search" open', content)
        # A linha explica o motivo de não aceitar decisão, e não oferece busca.
        self.assertIn("não recebe outra", content)

    def test_an_unknown_line_id_opens_nothing_and_does_not_break_the_page(self):
        response = self.detail(query="?buscar=nao-e-uuid&q=leite")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn('class="review-search" open', content)

    def test_the_search_form_targets_the_detail_page_even_when_rendered_at_the_post_url(self):
        """Regressão: a página de decisão é renderizada na URL do POST.

        Com `action=""` a busca virava GET em `.../lines/<id>/decide/` e a rota
        de escrita respondia 405. O formulário tem de apontar sempre para o
        detalhe da nota.
        """
        linhas = lines_payload([line()])
        with mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]), \
             mock.patch.object(api_client, "decide_line", return_value=linhas), \
             mock.patch.object(api_client, "fetch_receipt_lines", return_value=linhas), \
             mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()):
            response = self.client.post(
                reverse("shell:review_decide", args=[RECEIPT, LINE_PENDING]),
                {"decision": "SKIPPED"},
            )
        # PRG: a decisão responde 303 para a página da nota, na linha decidida —
        # a página nunca mais é renderizada na URL da rota de escrita.
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response["Location"].endswith(f"#linha-{LINE_PENDING}"))
        with mock.patch.object(api_client, "list_staging_receipts", return_value=[queue_item()]), \
             mock.patch.object(api_client, "fetch_receipt_lines", return_value=linhas), \
             mock.patch.object(api_client, "fetch_consolidation_preview", return_value=preview()):
            pagina = self.client.get(response["Location"].split("#")[0])
        detalhe = reverse("shell:review_detail", args=[RECEIPT])
        self.assertIn(f'action="{detalhe}#linha-{LINE_PENDING}"', pagina.content.decode())

    def test_no_api_address_token_or_script_reaches_the_browser(self):
        response = self.detail(query=f"?buscar={LINE_PENDING}&q=leite", options=[option()])
        content = response.content.decode()
        self.assertNotIn("<script", content)
        self.assertNotIn("Bearer", content)
        self.assertNotIn("127.0.0.1", content)
        self.assertNotIn("/catalog/options", content)

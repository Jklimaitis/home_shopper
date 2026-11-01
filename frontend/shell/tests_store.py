"""Testes da Tela 3 (detalhe da loja) contra uma API falsa, sem banco e sem rede.

Um bloco por critério de aceite do card `TASK-FE-005`:

1. consumo no servidor (BFF): URL da API, bearer e `<script>` não chegam ao
   navegador; o filtro é aplicado pela API, não no template;
2. preço **e** `base_unit` sempre juntos, `ref_date` visível;
3. "vs média" com os quatro insumos de P04 e, sem base, o `no_base_label` da
   própria resposta — nunca zero;
4. o rótulo do bloco declara o recorte de `comparison`, copiado verbatim;
5. bloco fiscal/cobertura com recorte próprio (P08), sem herdar `q`/categoria;
6. paginação por `page`: `matched`/`returned`/`has_more`, nunca o tamanho da
   página como total;
7. nome de loja nunca truncado; cor semântica só para variação;
8. estados vazio, carregando, 503, 401 (e 404/422) distintos;
9. ausência de base (quatro nulos) e recorte fiscal independente do filtro.
"""
import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from . import api_client

STORE_A = "aaaaaaaa-0000-4000-8000-00000000000a"
STORE_B = "bbbbbbbb-0000-4000-8000-00000000000b"
STORE_C = "cccccccc-0000-4000-8000-00000000000c"

COMPARISON = {
    "window_days": 30,
    "window_rule": "REGRA-DA-JANELA: [ref_date - 29, ref_date], inclusiva nas duas pontas",
    "comparators_scope": "ESCOPO-DOS-COMPARADORES: outras lojas do titular, mesma base_unit",
    "mean_rule": "REGRA-DA-MEDIA: media aritmetica simples, sem ponderacao",
    "no_base_label": "sem base comparável",
}


def product(
    product_id,
    name,
    *,
    unit="UN",
    price="24.90000000",
    ref_date="2026-10-05",
    samples=2,
    count=None,
    mean=None,
    latest=None,
    ids=None,
    category="Mercearia",
    brand=None,
):
    return {
        "product_id": product_id,
        "name": name,
        "brand": brand,
        "category": category,
        "base_unit": unit,
        "price": price,
        "ref_date": ref_date,
        "samples": samples,
        "comparators_count": count,
        "comparators_mean": mean,
        "latest_comparator_date": latest,
        "comparator_store_ids": ids,
    }


def payload(
    products,
    *,
    page=None,
    coverage=None,
    store=None,
    comparison=None,
):
    return {
        "store": store
        or {
            "id": STORE_A,
            "name": "Mercado Bom Preço",
            "cnpj": "90000000000101",
            "ibge_code": "3550308",
            "trade_name": None,
        },
        "comparison": comparison or COMPARISON,
        "page": page or {"limit": 10, "offset": 0, "matched": len(products), "returned": len(products), "has_more": False},
        "products": products,
        "coverage": coverage
        if coverage is not None
        else {
            "scope": "ESCOPO-DA-COBERTURA: titular + esta loja, TODAS as observacoes",
            "products": 13,
            "observations": 14,
            "first_ref_date": "2026-09-20",
            "last_ref_date": "2026-10-05",
            "fiscal": {
                "scope": "ESCOPO-FISCAL: notas consolidadas do titular nesta loja",
                "notes": 2,
                "first_purchase_date": "2026-09-10",
                "last_purchase_date": "2026-10-02",
                "amount_paid_total": "238.70",
                "notes_with_access_key": 1,
                "notes_without_access_key": 1,
                "lines": 2,
            },
        },
    }


WITH_BASE = product(
    "11111111-0000-4000-8000-000000000011",
    "ARROZ BRANCO 5KG",
    unit="G",
    price="0.02500000",
    samples=2,
    count=2,
    mean="0.03250000",
    latest="2026-10-04",
    ids=[STORE_B, STORE_C],
)
WITHOUT_BASE = product(
    "11111111-0000-4000-8000-000000000012",
    "LEITE UHT 1L",
    unit="ML",
    price="0.00400000",
    ref_date="2026-10-02",
    samples=1,
)
NO_UNIT = product(
    "11111111-0000-4000-8000-000000000013",
    "SABONETE NEUTRO 90G",
    unit="",
    price="2.19000000",
    ref_date="2026-09-28",
    samples=1,
)

STORES = [
    {"id": STORE_A, "name": "Mercado Bom Preço", "cnpj": "90000000000101", "ibge_code": None, "trade_name": None},
    {"id": STORE_B, "name": "Supermercado Central", "cnpj": "90000000000102", "ibge_code": None, "trade_name": None},
    {"id": STORE_C, "name": "Atacadão do Bairro", "cnpj": "90000000000103", "ibge_code": None, "trade_name": None},
]
CATEGORIES = [
    {"id": "9f1c0000-0000-4000-8000-000000000001", "name": "Laticínios"},
    {"id": "9f1c0000-0000-4000-8000-000000000003", "name": "Mercearia"},
]

ROOT = Path(settings.BASE_DIR)


def body_of(response) -> str:
    """Corpo completo, inclusive de resposta em fluxo (renderização progressiva)."""
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content).decode("utf-8")
    return response.content.decode("utf-8")


def detail_url(store_id=STORE_A) -> str:
    return f"/stores/{store_id}/"


class StoreRenderingTests(SimpleTestCase):
    """Renderização por estado, com a API substituída por `unittest.mock`."""

    def _render(self, data, *, query=None, progressive=True, path=None, categories=None, stores=None, catalog=None):
        settings_override = override_settings(PROGRESSIVE_LOADING=progressive)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        target = path or detail_url()
        with mock.patch.object(api_client, "fetch_store_detail", return_value=data) as fetched, mock.patch.object(
            api_client, "list_stores", return_value=stores if stores is not None else STORES
        ), mock.patch.object(
            api_client, "list_categories", return_value=categories if categories is not None else CATEGORIES
        ), mock.patch.object(
            # O status de marca da Tela 3 é cruzado com a descoberta do catálogo.
            # Sem este dublê a tela tentaria ler a API de verdade; o padrão é
            # "nenhum produto decidido", que é o caso de uma leitura vazia.
            api_client,
            "list_catalog",
            return_value=catalog or {"page": {"limit": 200, "offset": 0, "matched": 0, "returned": 0, "has_more": False}, "products": []},
        ):
            response = self.client.get(target, query or {})
            self.fetched = fetched
            # O corpo em fluxo é consumido aqui: o gerador roda dentro do bloco
            # com a API substituída, não depois dele.
            body = body_of(response)
        return response, body

    # ── 1. fronteira do BFF ─────────────────────────────────────────────────

    @override_settings(API_BASE_URL="http://api.interno.invalid:8000", API_TOKEN="bearer-super-secreto-123456")
    def test_api_url_bearer_and_script_never_reach_the_browser(self):
        data = payload([WITH_BASE, WITHOUT_BASE])
        for progressive in (True, False):
            with self.subTest(progressive=progressive):
                response, body = self._render(data, progressive=progressive)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("api.interno.invalid", body)
                self.assertNotIn("bearer-super-secreto-123456", body)
                self.assertNotIn("Bearer ", body)
                self.assertNotIn("<script", body)
                self.assertNotIn("fetch(", body)

    def test_filters_are_applied_by_the_api_not_in_the_template(self):
        data = payload([WITH_BASE])
        self._render(
            data,
            query={"q": "ARROZ", "category_id": CATEGORIES[1]["id"], "limit": "10", "offset": "0"},
        )
        self.fetched.assert_called_once()
        args, kwargs = self.fetched.call_args
        self.assertEqual(args[0], STORE_A)
        self.assertEqual(kwargs["q"], "ARROZ")
        self.assertEqual(kwargs["category_id"], CATEGORIES[1]["id"])
        self.assertEqual(kwargs["limit"], 10)
        self.assertEqual(kwargs["offset"], 0)

    # ── 2. preço com unidade-base e data ────────────────────────────────────

    def test_price_always_carries_the_base_unit_and_the_ref_date_is_visible(self):
        response, body = self._render(payload([WITH_BASE, WITHOUT_BASE]))
        self.assertEqual(response.status_code, 200)
        self.assertIn("R$ 0,0250</span>", body.replace('<span class="price-tag__unit">/G', "</span>"))
        self.assertIn("R$ 0,0250", body)
        self.assertIn("/G", body)
        self.assertIn("R$ 0,0040", body)
        self.assertIn("/ML", body)
        self.assertIn("última observação em 05/10/2026", body)
        self.assertIn("última observação em 02/10/2026", body)
        self.assertIn("unidade-base G (por grama)", body)
        self.assertIn("unidade-base ML (por mililitro)", body)

    def test_a_price_without_base_unit_is_not_rendered(self):
        response, body = self._render(payload([NO_UNIT]))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("R$ 2,19", body)
        self.assertIn("a resposta não trouxe a unidade-base deste produto", body)

    # ── 3. "vs média" com os quatro insumos / sem base ──────────────────────

    def test_vs_mean_shows_count_mean_latest_date_and_comparator_ids(self):
        _, body = self._render(payload([WITH_BASE]))
        self.assertIn("Lojas comparadas", body)
        self.assertIn("Média das outras lojas", body)
        self.assertIn("R$ 0,0325", body)
        self.assertIn("Observação mais recente do comparador", body)
        self.assertIn("04/10/2026", body)
        self.assertIn("Lojas comparadas (identificadores)", body)
        self.assertIn(STORE_B, body)
        self.assertIn(STORE_C, body)
        # Nome resolvido pelo catálogo, ao lado do identificador.
        self.assertIn("Supermercado Central", body)
        self.assertIn("Atacadão do Bairro", body)

    def test_without_a_comparable_base_the_label_comes_from_the_response_and_is_never_zero(self):
        comparison = dict(COMPARISON, no_base_label="rótulo declarado pela API")
        _, body = self._render(payload([WITHOUT_BASE], comparison=comparison))
        self.assertIn("rótulo declarado pela API", body)
        self.assertNotIn("0 lojas comparadas", body)
        self.assertNotIn("0,0000", body)
        self.assertNotIn("comparators", body)
        self.assertIn("a API não devolveu contador, média, data nem lojas comparadas", body)

    def test_a_partial_comparison_block_is_reported_instead_of_invented(self):
        partial = product(
            "11111111-0000-4000-8000-000000000014",
            "CAFÉ TORRADO 500G",
            unit="G",
            price="0.03490000",
            count=1,
            mean=None,
            latest="2026-09-30",
            ids=[STORE_B],
        )
        _, body = self._render(payload([partial]))
        self.assertIn("sem base comparável", body)
        self.assertIn("bloco de comparação incompleto", body)
        self.assertNotIn("R$ 0,0000", body)

    # ── 4. recorte declarado ────────────────────────────────────────────────

    def test_the_block_label_declares_the_comparison_recut_verbatim(self):
        _, body = self._render(payload([WITH_BASE]))
        self.assertIn(COMPARISON["window_rule"], body)
        self.assertIn(COMPARISON["comparators_scope"], body)
        self.assertIn(COMPARISON["mean_rule"], body)
        self.assertIn(COMPARISON["no_base_label"], body)
        self.assertIn("Declarado pela própria resposta da API", body)

    # ── 5. cobertura/fiscal com recorte próprio (P08) ───────────────────────

    def test_fiscal_and_coverage_blocks_have_their_own_scope_independent_of_the_filter(self):
        filtered = payload(
            [WITH_BASE],
            page={"limit": 10, "offset": 0, "matched": 1, "returned": 1, "has_more": False},
        )
        _, body = self._render(filtered, query={"q": "ARROZ"})
        # A lista está filtrada (1 produto), a cobertura continua sendo a loja inteira (13).
        self.assertIn("1 produto no filtro", body)
        self.assertIn("ESCOPO-DA-COBERTURA", body)
        self.assertIn("ESCOPO-FISCAL", body)
        self.assertIn("não herda a busca, a categoria nem a paginação", body)
        coverage = body.split('class="card-stat stack store-coverage"', 1)[1]
        self.assertIn(">13<", coverage)
        self.assertIn(">14<", coverage)
        # Notas com e sem chave de acesso são distinguidas, não somadas.
        self.assertIn("Notas com chave de acesso", coverage)
        self.assertIn("Notas sem chave de acesso", coverage)
        self.assertIn("conferível na SEFAZ pela chave", coverage)
        self.assertIn("a nota existe, mas não é conferível pela chave", coverage)
        self.assertIn("R$ 238,70", coverage)

    def test_a_missing_coverage_block_is_declared_instead_of_zeroed(self):
        data = payload([WITH_BASE])
        data.pop("coverage")
        _, body = self._render(data)
        self.assertIn("Cobertura não informada nesta resposta", body)

    # ── 6. paginação por `page` ─────────────────────────────────────────────

    def test_pagination_uses_matched_returned_and_has_more(self):
        data = payload(
            [WITH_BASE],
            page={"limit": 10, "offset": 0, "matched": 13, "returned": 1, "has_more": True},
        )
        _, body = self._render(data)
        self.assertIn("13 produtos no filtro", body)
        self.assertIn("exibindo 1–1 de 13", body)
        self.assertIn("Próxima página", body)
        self.assertIn("offset=1", body)
        self.assertNotIn("1 produto no filtro", body)

    def test_second_page_offers_the_previous_page_and_stops_when_has_more_is_false(self):
        data = payload(
            [WITH_BASE],
            page={"limit": 10, "offset": 10, "matched": 13, "returned": 3, "has_more": False},
        )
        _, body = self._render(data, query={"offset": "10", "limit": "10"})
        self.assertIn("exibindo 11–13 de 13", body)
        self.assertIn("Página anterior", body)
        self.assertIn("offset=0", body)
        self.assertNotIn("Próxima página", body)

    def test_the_page_size_is_never_reported_as_the_total(self):
        data = payload(
            [WITH_BASE],
            page={"limit": 10, "offset": 0, "matched": 13, "returned": 3, "has_more": True},
        )
        _, body = self._render(data)
        self.assertIn("13 produtos no filtro", body)
        self.assertNotIn(">3 produtos no filtro<", body)

    # ── 7. nome nunca truncado ──────────────────────────────────────────────

    def test_a_long_store_name_is_rendered_whole(self):
        long_name = "Supermercado Municipal Vila Nova Carraó Comércio de Alimentos e Bebidas Ltda"
        data = payload([WITH_BASE], store={"id": STORE_A, "name": long_name, "cnpj": "90000000000101", "ibge_code": None, "trade_name": "Vila Nova Carraó"})
        _, body = self._render(data)
        self.assertIn(long_name, body)
        self.assertIn("nome fantasia Vila Nova Carraó", body)
        templates = "\n".join(
            path.read_text() for path in (ROOT / "templates").rglob("*.html")
        )
        self.assertNotIn("truncatechars", templates)
        self.assertNotIn("|cut", templates)
        css = (ROOT / "static/frontend/store_detail.css").read_text()
        self.assertNotIn("text-overflow", css)
        self.assertNotIn("nowrap", css)
        self.assertIn("overflow-wrap: anywhere", css)

    def test_semantic_colour_is_only_used_for_the_mean_variation(self):
        _, body = self._render(payload([WITH_BASE]))
        # A seta da variação é o único elemento com cor semântica de preço.
        for token in ("price-drop", "price-rise", "price-stable"):
            occurrences = body.count(f"store-delta--{token.split('-')[-1]}")
            self.assertLessEqual(occurrences, 1)
        self.assertIn("compare-badge", body)

    # ── 8. estados distintos ────────────────────────────────────────────────

    def test_states_are_distinct_empty_loading_unavailable_and_unauthorized(self):
        data = payload([])
        response, body = self._render(data, progressive=False)
        self.assertEqual(response.status_code, 200)
        self.assertIn("ainda não tem produto com preço observado", body)

        response, body = self._render(payload([]), query={"q": "arroz"}, progressive=False)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Nenhum produto desta loja para este filtro", body)
        self.assertNotIn("ainda não tem produto com preço observado", body)

        response = self._api_error(api_client.ApiUnavailable("503"))
        body = body_of(response)
        self.assertEqual(response.status_code, 503)
        self.assertIn("O serviço de preços está indisponível", body)
        self.assertIn("API indisponível", body)

        response = self._api_error(api_client.ApiUnauthorized("401"))
        body = body_of(response)
        self.assertEqual(response.status_code, 401)
        self.assertIn("Sessão encerrada", body)
        self.assertIn("401", body)

        response = self._api_error(api_client.ApiNotFound("404"))
        body = body_of(response)
        self.assertEqual(response.status_code, 404)
        self.assertIn("não encontrada", body)

        # Estado de carregamento: o esqueleto sai antes da leitura da API.
        response, body = self._render(payload([WITH_BASE]))
        self.assertIn("Carregando os produtos desta loja", body)
        self.assertLess(
            body.index("Carregando os produtos desta loja"),
            body.index("store-result"),
        )

    def _api_error(self, error):
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with mock.patch.object(api_client, "fetch_store_detail", side_effect=error):
            return self.client.get(detail_url())

    def test_invalid_parameters_and_store_ids_are_rejected_without_reading_prices(self):
        cases = [
            ("/stores/nao-e-uuid/", 404, "não encontrada"),
            (detail_url() + "?limit=0", 422, "Pedido inválido"),
            (detail_url() + "?limit=201", 422, "Pedido inválido"),
            (detail_url() + "?offset=-1", 422, "Pedido inválido"),
            (detail_url() + "?limit=abc", 422, "Pedido inválido"),
            (detail_url() + "?category_id=nao-e-uuid", 422, "Pedido inválido"),
        ]
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with mock.patch.object(api_client, "fetch_store_detail") as fetched:
            for path, status, text in cases:
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, status)
                    self.assertIn(text, body_of(response))
            fetched.assert_not_called()

    def test_routes_are_read_only(self):
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with mock.patch.object(api_client, "fetch_store_detail", return_value=payload([WITH_BASE])), mock.patch.object(
            api_client, "list_stores", return_value=STORES
        ), mock.patch.object(api_client, "list_categories", return_value=CATEGORIES):
            for url in (detail_url(), "/stores/"):
                with self.subTest(url=url):
                    self.assertEqual(self.client.post(url).status_code, 405)
                    self.assertEqual(self.client.head(url).status_code, 200)


class StoresIndexTests(SimpleTestCase):
    """Lista de lojas: cabeçalho do catálogo e link para o detalhe."""

    def _render(self, stores, *, progressive=True):
        settings_override = override_settings(PROGRESSIVE_LOADING=progressive)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with mock.patch.object(api_client, "list_stores", return_value=stores):
            response = self.client.get("/stores/")
            return response, body_of(response)
    def test_the_list_shows_the_store_header_and_links_to_the_detail(self):
        response, body = self._render(STORES)
        self.assertEqual(response.status_code, 200)
        self.assertIn("3 lojas no catálogo", body)
        self.assertIn("Mercado Bom Preço", body)
        self.assertIn("CNPJ 90.000.000/0001-01", body)
        self.assertIn(f'href="{detail_url()}"', body)
        self.assertIn('aria-current="page"', body)
        self.assertEqual(body.count('class="pill-tab'), 4)
        self.assertNotIn("R$", body)

    def test_empty_catalogue_is_a_state_of_its_own(self):
        response, body = self._render([])
        self.assertEqual(response.status_code, 200)
        self.assertIn("Nenhuma loja no catálogo", body)
        self.assertNotIn("0 lojas no catálogo", body)

    def test_unavailable_api_is_503_and_not_an_empty_catalogue(self):
        settings_override = override_settings(PROGRESSIVE_LOADING=False)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        with mock.patch.object(api_client, "list_stores", side_effect=api_client.ApiUnavailable("503")):
            response = self.client.get("/stores/")
            body = body_of(response)
        self.assertEqual(response.status_code, 503)
        self.assertIn("O serviço de preços está indisponível", body)
        self.assertNotIn("Nenhuma loja no catálogo", body)


class PresentationHelpersTests(SimpleTestCase):
    """Regras puras da camada de apresentação (sem HTTP)."""

    def test_no_base_label_falls_back_only_when_the_response_omits_it(self):
        from . import store_detail

        self.assertEqual(store_detail.comparison_recut({})["no_base_label"], "sem base comparável")
        recut = store_detail.comparison_recut({"no_base_label": "veio da API"})
        self.assertEqual(recut["no_base_label"], "veio da API")

    def test_cnpj_is_masked_only_when_it_has_fourteen_digits(self):
        from . import store_detail

        self.assertEqual(store_detail.format_cnpj("90000000000101"), "90.000.000/0001-01")
        self.assertEqual(store_detail.format_cnpj("123"), "123")
        self.assertEqual(store_detail.format_cnpj(None), "")

    def test_position_labels_cover_below_above_and_equal(self):
        from decimal import Decimal

        from . import store_detail

        below = store_detail._position(Decimal("0.025"), Decimal("0.0325"))
        self.assertEqual(below["arrow"], "down")
        self.assertEqual(below["label"], "abaixo da média")
        self.assertTrue(below["delta_text"].startswith("\u2212"))
        above = store_detail._position(Decimal("0.04"), Decimal("0.0325"))
        self.assertEqual(above["label"], "acima da média")
        equal = store_detail._position(Decimal("0.0325"), Decimal("0.0325"))
        self.assertEqual(equal["label"], "na média")
        self.assertEqual(equal["arrow"], "flat")
        zero_mean = store_detail._position(Decimal("1"), Decimal("0"))
        self.assertEqual(zero_mean["delta_text"], "")

    def test_page_block_reports_matched_and_never_the_page_size(self):
        from . import store_detail

        page = store_detail.page_block(
            {"limit": 10, "offset": 10, "matched": 13, "returned": 3, "has_more": False},
            prev_url="/stores/x/?offset=0",
            next_url=None,
        )
        self.assertEqual(page["matched"], 13)
        self.assertEqual(page["range_text"], "exibindo 11–13 de 13")
        self.assertEqual(page["total_text"], "13 produtos no filtro")
        self.assertEqual(page["page_number"], 2)

    def test_brl_total_keeps_two_decimals_for_amounts_paid(self):
        from . import store_detail

        self.assertEqual(store_detail.brl_total("1238.7"), "R$ 1.238,70")
        self.assertEqual(store_detail.brl_total(None), "")

    def test_no_hardcoded_hex_or_pixel_value_in_the_screen_css(self):
        css = (ROOT / "static/frontend/store_detail.css").read_text()
        without_media = re.sub(r"@media[^{}]+\{", "", css)
        self.assertNotRegex(without_media, r"#[0-9a-fA-F]{3,8}\b")
        self.assertNotRegex(without_media, r"\b\d+(?:\.\d+)?(?:px|rem|em)\b")

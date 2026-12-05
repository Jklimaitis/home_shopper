"""Testes da Tela 2 contra uma API falsa, sem banco e sem rede.

O que cada bloco prova:

* nenhum preço é renderizado sem a unidade-base (o invariante central do card);
* empate destaca **todas** as lojas no menor preço (P07);
* loja única é "observação", nunca "melhor preço" (P07);
* os quatro estados de `comparison.status` têm texto distinto;
* loja do recorte sem observação aparece com ausência explícita;
* a faixa de estabilidade é ±10% inclusiva, com seta, rótulo e número exato (P06);
* "vs média" só aparece com nº de comparadores e data (P04);
* vazio, carregando, 503 e 401 são estados distintos;
* o carregamento é real: o esqueleto sai antes da leitura da API;
* nada da API (URL, token) e nenhum `<script>` chegam ao navegador.
"""
import re
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client, comparison

PRODUCT_ID = "11111111-1111-4111-8111-111111111111"
STORE_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
STORE_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
STORE_C = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
STORE_D = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


def store(
    store_id,
    name,
    *,
    price=12.0,
    unit="UN",
    coverage="OK",
    samples=2,
    observed="2026-06-20",
    change=None,
    count=0,
    mean=None,
    vs=None,
    unit_count=1,
    fresh=True,
): 
    return {
        "store_id": store_id,
        "store_name": name,
        "fresh": fresh and samples >= 1,
        "coverage": coverage,
        "base_unit": None if unit_count > 1 else unit,
        "unit_count": unit_count,
        "price": None if unit_count > 1 else price,
        "price_min": None if unit_count > 1 else price,
        "price_max": None if unit_count > 1 else price,
        "observed_at": observed,
        "price_change_pct": change,
        "samples": samples,
        "comparator_mean_price": mean,
        "comparator_store_count": count,
        "vs_comparator_mean_pct": vs,
    }


def payload(stores, *, status="COMPARISON", unit="UN", lowest=None, best=None, as_of="2026-06-20", mode="ALL_WITH_OBSERVATIONS", store_ids=None):
    return {
        "product": {"id": PRODUCT_ID, "name": "Leite Integral 1L", "brand": "Italac", "base_unit": unit},
        "scope": {
            "window_days": 30,
            "freshness_days": 30,
            "as_of": as_of,
            "store_mode": mode,
            "store_ids": store_ids if store_ids is not None else [row["store_id"] for row in stores],
        },
        "comparison": {
            "status": status,
            "base_unit": unit,
            "fresh_store_count": sum(1 for row in stores if row["fresh"]),
            "lowest_price": lowest,
            "best_store_ids": best or [],
        },
        "stores": stores,
    }


THREE_STORES = payload(
    [
        store(STORE_A, "Mercado Bom Preço", price=4.49, change=-11.96, count=2, mean=4.89, vs=-8.18),
        store(STORE_B, "Supermercado Central", price=4.99, change=4.75, count=2, mean=4.74, vs=5.27),
        store(STORE_C, "Atacadão do Bairro", price=5.29, coverage="INSUFFICIENT", samples=1, count=2, mean=4.74, vs=11.6),
    ],
    lowest=4.49,
    best=[STORE_A],
)


def body_of(response) -> str:
    """Corpo completo, inclusive de resposta em fluxo (renderização progressiva)."""
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content).decode("utf-8")
    return response.content.decode("utf-8")


def catalog_item(
    product_id,
    name,
    *,
    brand=None,
    status=None,
    origem=None,
    unit="UN",
    category=None,
):
    """Item de `GET /products` com os campos de marca da descoberta (db/026)."""
    return {
        "id": product_id,
        "name": name,
        "brand": brand,
        "brand_origem": origem,
        "brand_status": status,
        "base_unit": unit,
        "category_id": None,
        "category": category,
    }


def catalog_page(products=None, *, limit=20, offset=0, matched=None, has_more=False):
    """Envelope `{page, products}` da descoberta do catálogo."""
    products = products or []
    return {
        "page": {
            "limit": limit,
            "offset": offset,
            "matched": len(products) if matched is None else matched,
            "returned": len(products),
            "has_more": has_more,
        },
        "products": products,
    }


class CompareRenderingTests(SimpleTestCase):
    """Renderização por estado, com a API substituída por `unittest.mock`."""

    def _render(self, data, *, query=None, progressive=False, stores=None, catalog=None):
        settings_override = override_settings(PROGRESSIVE_LOADING=progressive)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        params = {"window_days": 30}
        params.update(query or {})
        with mock.patch.object(api_client, "fetch_product_prices", return_value=data), mock.patch.object(
            api_client, "list_stores", return_value=stores or [
                {"id": STORE_A, "name": "Mercado Bom Preço"},
                {"id": STORE_B, "name": "Supermercado Central"},
                {"id": STORE_C, "name": "Atacadão do Bairro"},
                {"id": STORE_D, "name": "Mercearia da Esquina"},
            ]
        ), mock.patch.object(
            api_client, "list_catalog", return_value=catalog or catalog_page()
        ):
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]), params)
            return response, body_of(response)

    # ── preço sempre com unidade ─────────────────────────────────────────────

    def test_every_rendered_price_carries_its_base_unit(self):
        _, body = self._render(THREE_STORES)
        prices = re.findall(r"R\$\s*[\d.,]+", body)
        with_unit = re.findall(r'R\$\s*[\d.,]+(?:/(?:UN|G|ML)|<span class="price-tag__unit">/(?:UN|G|ML)</span>)', body)
        self.assertGreaterEqual(len(prices), 3)
        self.assertEqual(len(prices), len(with_unit), "preço renderizado sem unidade-base")

    def test_price_without_base_unit_is_shown_as_absence_not_as_a_number(self):
        broken = payload([store(STORE_A, "Mercado Bom Preço", price=4.49, unit=None)], lowest=None, status="SINGLE_STORE_OBSERVATION")
        _, body = self._render(broken)
        self.assertNotIn("R$ 4,49", body)
        self.assertIn("Preço não disponível nesta janela", body)

    # ── P07: empate destaca todas as lojas ──────────────────────────────────

    def test_tie_highlights_every_store_sharing_the_lowest_price(self):
        tied = payload(
            [
                store(STORE_A, "Mercado Bom Preço", price=4.49, count=1, mean=4.49, vs=0.0),
                store(STORE_B, "Supermercado Central", price=4.49, count=1, mean=4.49, vs=0.0),
                store(STORE_C, "Atacadão do Bairro", price=5.29, count=2, mean=4.49, vs=17.82),
            ],
            lowest=4.49,
            best=[STORE_A, STORE_B],
        )
        _, body = self._render(tied)
        self.assertEqual(body.count("store-row store-row--best"), 2, "empate escondeu uma loja")
        self.assertEqual(len(re.findall(r'badge--best-price[^"]*">melhor preço', body)), 2)
        self.assertIn("R$ 4,49/UN", body)
        self.assertIn("Mercado Bom Preço, Supermercado Central", body)
        self.assertIn("empate entre 2 lojas", body)

    def test_single_store_is_an_observation_and_never_the_best_price(self):
        single = payload([store(STORE_A, "Mercado Bom Preço", price=4.49, samples=1, coverage="INSUFFICIENT", change=None)], status="SINGLE_STORE_OBSERVATION")
        _, body = self._render(single)
        self.assertIn("Observação de uma loja", body)
        self.assertIn("não um melhor preço", body)
        self.assertNotRegex(body, r'badge--best-price[^"]*">melhor preço')
        self.assertNotIn("store-row--best", body)
        self.assertNotIn("Menor preço", body)

    # ── P04: média só com contagem e data ───────────────────────────────────

    def test_comparator_mean_requires_a_count_and_the_newest_comparator_date(self):
        _, body = self._render(THREE_STORES)
        self.assertIn("−8,18% em relação à média de 2 outras lojas", body)
        self.assertIn("observação mais recente do comparador em 20/06/2026", body)

    def test_store_without_other_fresh_stores_says_there_is_no_basis(self):
        lonely = payload([store(STORE_A, "Mercado Bom Preço", price=4.49, count=0, mean=None, vs=None), store(STORE_B, "Supermercado Central", price=None, coverage="NO_OBSERVATIONS", samples=0, fresh=False, observed=None)], lowest=4.49, best=[STORE_A])
        _, body = self._render(lonely)
        self.assertIn("Sem base de comparação: nenhuma outra loja com observação nesta janela.", body)

    # ── P06: faixa de estabilidade ──────────────────────────────────────────

    def test_stability_band_is_inclusive_at_ten_percent(self):
        cases = [("10.0", "estável"), ("-10.0", "estável"), ("10.01", "alta"), ("-10.01", "queda")]
        for change, expected in cases:
            with self.subTest(change=change):
                data = payload([store(STORE_A, "Mercado Bom Preço", price=4.49, change=float(change))], status="SINGLE_STORE_OBSERVATION")
                response, body = self._render(data)
                match = re.search(r'class="badge badge--price-(?:stable|rise|drop)[^"]*">(.*?)</span>\s*</div>', body, re.S)
                self.assertIsNotNone(match, "nenhum badge de variação renderizado")
                badge = match.group(0)
                self.assertIn(expected, badge)
                self.assertIn('<svg class="icon icon--16"', badge, "variação sem seta")
                numbers = re.findall(r"\d+,\d{2}%", badge)
                self.assertTrue(numbers, "variação sem o número exato ao lado")

    def test_no_variation_shows_a_label_instead_of_a_zero(self):
        data = payload([store(STORE_A, "Mercado Bom Preço", price=4.49, change=None, samples=1, coverage="INSUFFICIENT")], status="SINGLE_STORE_OBSERVATION")
        _, body = self._render(data)
        self.assertIn("Sem variação registrada: menos de duas amostras na janela.", body)

    # ── cobertura e ausência explícita ──────────────────────────────────────

    def test_store_in_the_cut_without_observation_stays_on_screen(self):
        cut = payload(
            [
                store(STORE_A, "Mercado Bom Preço", price=4.49),
                store(STORE_D, "Mercearia da Esquina", price=None, coverage="NO_OBSERVATIONS", samples=0, fresh=False, observed=None),
            ],
            mode="EXPLICIT",
            store_ids=[STORE_A, STORE_D],
            status="SINGLE_STORE_OBSERVATION",
        )
        _, body = self._render(cut, query={"store_ids": [STORE_A, STORE_D]})
        self.assertIn("Mercearia da Esquina", body)
        self.assertIn("Nenhuma observação nesta janela", body)
        self.assertIn("Preço não disponível nesta janela", body)
        rows = re.findall(r'class="store-row(?: store-row--best)?"', body)
        self.assertEqual(len(rows), 2, "loja sem observação desapareceu da lista")

    def test_store_made_is_declared_and_never_a_best_price(self):
        """Produção da loja: a tela diz por que não compara.

        "Bandeja de sushi 190 g" de dois mercados não é o mesmo alimento; a tela
        mostra o histórico e diz explicitamente que não há melhor preço.
        """
        data = payload([store(STORE_A, "Mercado Um", price=4.49)], status="STORE_MADE")
        data["product"]["brand"] = None
        data["product"]["store_made"] = True
        response, body = self._render(data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Produção da loja", body)
        self.assertIn("não comparável entre mercados", body)
        self.assertNotIn("Menor preço", body)

    def test_store_name_is_never_truncated(self):
        long_name = "Supermercado Central da Vila Operária e Arredores Ltda"
        data = payload([store(STORE_A, long_name, price=4.49)], status="SINGLE_STORE_OBSERVATION")
        _, body = self._render(data)
        self.assertIn(long_name, body)

    # ── estados de comparison.status ────────────────────────────────────────

    def test_comparison_state_explains_the_winner(self):
        _, body = self._render(THREE_STORES)
        self.assertIn("Comparação de preços", body)
        self.assertIn("3 lojas com observação", body)
        self.assertIn("Menor preço:", body)

    def test_no_fresh_store_state_shows_no_price_at_all(self):
        stale = payload([store(STORE_C, "Atacadão do Bairro", price=None, coverage="NO_OBSERVATIONS", samples=0, fresh=False, observed=None)], status="NO_FRESH_STORE")
        _, body = self._render(stale)
        self.assertIn("Sem preço fresco", body)
        self.assertIn("Nenhuma loja do recorte tem observação desta janela", body)
        self.assertNotIn("R$", body)

    def test_mixed_units_state_publishes_no_average_or_best_price(self):
        mixed = payload(
            [
                store(STORE_A, "Mercado Bom Preço", price=0.0432, unit="G"),
                store(STORE_B, "Supermercado Central", price=0.0216, unit="ML"),
                store(STORE_C, "Atacadão do Bairro", price=None, unit_count=2),
            ],
            status="MIXED_UNITS",
            unit=None,
        )
        _, body = self._render(mixed)
        self.assertIn("Unidades diferentes entre lojas", body)
        self.assertIn("unidades-base diferentes (G e ML)", body)
        self.assertIn("mais de uma unidade na janela", body)
        self.assertNotRegex(body, r'badge--best-price[^"]*">melhor preço')
        self.assertNotIn("Menor preço", body)
        self.assertIn("Preço não atribuível: mais de uma unidade na janela", body)

    def test_window_presets_and_scope_are_declared(self):
        explicit = payload(
            [
                store(STORE_A, "Mercado Bom Preço", price=4.49, count=1, mean=4.99, vs=-10.02),
                store(STORE_B, "Supermercado Central", price=4.99, count=1, mean=4.49, vs=11.14),
            ],
            mode="EXPLICIT",
            store_ids=[STORE_A, STORE_B],
            lowest=4.49,
            best=[STORE_A],
        )
        _, body = self._render(explicit, query={"store_ids": [STORE_A, STORE_B]})
        self.assertIn("Janela de 30 dias, de 22/05/2026 a 20/06/2026", body)
        self.assertIn("recorte explícito de 2 lojas selecionadas", body)
        for days in (7, 30, 90, 180, 365):
            self.assertIn(f"window_days={days}", body)
        self.assertIn(f"store_ids={STORE_A}", body)

    # ── fronteira: nada da API no navegador ─────────────────────────────────

    @override_settings(API_TOKEN="token-secreto-do-servidor", API_BASE_URL="http://api.interno:9999")
    def test_api_token_and_base_url_never_reach_the_browser(self):
        _, body = self._render(THREE_STORES)
        self.assertNotIn("token-secreto-do-servidor", body)
        self.assertNotIn("api.interno", body)
        self.assertNotIn("9999", body)
        self.assertNotIn("<script", body)
        self.assertNotIn("Authorization", body)

    def test_comparison_page_keeps_one_current_navigation_link(self):
        _, body = self._render(THREE_STORES)
        self.assertEqual(body.count('aria-current="page"'), 1)
        self.assertIn('class="pill-tab" href="/products/" aria-current="page"', body)
        nav = re.search(r'<nav class="app-nav row".*?</nav>', body, re.S)
        self.assertIsNotNone(nav)
        self.assertEqual(nav.group(0).count('class="pill-tab"'), 4, "a navegação deveria manter quatro pills")


class CompareStateTests(SimpleTestCase):
    """Estados distintos: vazio, resultado vazio, 503, 401, 404, 422."""

    def test_empty_query_renders_the_empty_state_without_reading_the_catalog(self):
        with mock.patch.object(api_client, "list_catalog") as catalog, mock.patch.object(
            api_client, "list_brands", return_value=[{"brand": "Italac", "product_count": 2}]
        ):
            response = self.client.get(reverse("shell:compare_search"))
        catalog.assert_not_called()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Busque um produto para comparar", response.content.decode())

    def test_query_without_results_is_distinct_from_the_empty_state(self):
        with mock.patch.object(
            api_client, "list_catalog", return_value=catalog_page()
        ), mock.patch.object(api_client, "list_brands", return_value=[]):
            response = self.client.get(reverse("shell:compare_search"), {"q": "produto inexistente"})
        body = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Nenhum produto encontrado para “produto inexistente”", body)
        self.assertNotIn("Busque um produto para comparar", body)

    def test_search_results_link_to_the_comparison_screen(self):
        with mock.patch.object(
            api_client,
            "list_catalog",
            return_value=catalog_page(
                [catalog_item(PRODUCT_ID, "Leite Integral 1L", brand="Italac", status="com_marca")]
            ),
        ), mock.patch.object(api_client, "list_brands", return_value=[]):
            response = self.client.get(reverse("shell:compare_search"), {"q": "leite"})
        body = response.content.decode()
        self.assertIn(f'href="/compare/{PRODUCT_ID}/"', body)
        self.assertIn("1 produto para “leite”", body)

    def test_api_unavailable_is_503_and_has_its_own_text(self):
        with override_settings(PROGRESSIVE_LOADING=False), mock.patch.object(
            api_client, "fetch_product_prices", side_effect=api_client.ApiUnavailable("boom")
        ), mock.patch.object(api_client, "list_stores", side_effect=api_client.ApiUnavailable("boom")):
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]))
        self.assertEqual(response.status_code, 503)
        body = response.content.decode()
        self.assertIn("O serviço de preços está indisponível", body)
        self.assertIn("indisponibilidade 503", body)
        self.assertNotIn("R$", body)

    def test_expired_credential_is_401_and_asks_to_authenticate_again(self):
        with override_settings(PROGRESSIVE_LOADING=False), mock.patch.object(
            api_client, "fetch_product_prices", side_effect=api_client.ApiUnauthorized("401")
        ):
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]))
        self.assertEqual(response.status_code, 401)
        body = response.content.decode()
        self.assertIn("é preciso entrar novamente", body)
        self.assertIn("401", body)
        self.assertNotIn("O serviço de preços está indisponível", body)

    def test_unknown_product_is_404(self):
        with override_settings(PROGRESSIVE_LOADING=False), mock.patch.object(
            api_client, "fetch_product_prices", side_effect=api_client.ApiNotFound("404")
        ):
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]))
        self.assertEqual(response.status_code, 404)
        self.assertIn("Produto não encontrado no catálogo", response.content.decode())

    def test_window_outside_the_presets_is_refused_before_any_api_call(self):
        with mock.patch.object(api_client, "fetch_product_prices") as fetch:
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]), {"window_days": 45})
        fetch.assert_not_called()
        self.assertEqual(response.status_code, 422)
        self.assertIn("Janela fora dos presets da tela", response.content.decode())

    def test_invalid_store_id_is_refused_before_any_api_call(self):
        with mock.patch.object(api_client, "fetch_product_prices") as fetch:
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]), {"store_ids": "nao-e-uuid"})
        fetch.assert_not_called()
        self.assertEqual(response.status_code, 422)

    def test_search_read_only_and_post_is_refused(self):
        self.assertEqual(self.client.post(reverse("shell:compare_search")).status_code, 405)
        self.assertEqual(self.client.post(reverse("shell:compare_product", args=[PRODUCT_ID])).status_code, 405)


class ProgressiveLoadingTests(SimpleTestCase):
    """O esqueleto sai antes da leitura da API: o carregamento é real."""

    def test_skeleton_is_streamed_before_the_api_is_called(self):
        calls = []
        data = payload([store(STORE_A, "Mercado Bom Preço", price=4.49)], status="SINGLE_STORE_OBSERVATION")

        def fake_fetch(*args, **kwargs):
            calls.append(args)
            return data

        with override_settings(PROGRESSIVE_LOADING=True), mock.patch.object(
            api_client, "fetch_product_prices", side_effect=fake_fetch
        ), mock.patch.object(api_client, "list_stores", return_value=[]):
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]))
            self.assertTrue(response.streaming, "a comparação deveria ser renderizada em fluxo")
            chunks = iter(response.streaming_content)
            seen = []
            for chunk in chunks:
                seen.append(chunk.decode("utf-8"))
                if "Carregando os preços das lojas" in "".join(seen):
                    break
            first = "".join(seen)
            self.assertIn("Carregando os preços das lojas", first)
            self.assertIn("skeleton", first)
            self.assertIn('role="status"', first)
            self.assertEqual(calls, [], "a API foi lida antes do esqueleto sair")
            rest = b"".join(chunks).decode("utf-8")

        self.assertEqual(len(calls), 1)
        body = first + rest
        self.assertIn("Mercado Bom Preço", rest)
        self.assertNotIn("Carregando os preços das lojas", rest)
        self.assertTrue(body.rstrip().endswith("</html>"), "o documento em fluxo não foi fechado")
        self.assertEqual(body.count("<main"), 1)
        self.assertNotIn("<script", body)


class CompareTokenTests(SimpleTestCase):
    """O CSS novo da tela obedece à mesma regra de tokens do DS."""

    def test_compare_css_uses_only_defined_tokens(self):
        from pathlib import Path

        root = Path(settings.BASE_DIR)
        tokens = (root.parent / "design_system/tokens.css").read_text()
        defined = set(re.findall(r"(--[\w-]+)\s*:", tokens))
        raw = (root / "static/frontend/compare.css").read_text()
        # Comentários citam os valores medidos do DS; a checagem é sobre o código.
        content = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
        used = set(re.findall(r"var\((--[\w-]+)\)", content))
        self.assertFalse(used - defined, f"tokens indefinidos: {used - defined}")
        self.assertNotRegex(content, r"#[0-9a-fA-F]{3,8}\b|(?:rgb|hsl)a?\(")
        without_media = re.sub(r"@media[^{]+\{", "", content)
        self.assertNotRegex(without_media, r"\b\d+(?:\.\d+)?(?:px|rem|em)\b")

    def test_no_inline_style_in_comparison_templates(self):
        from pathlib import Path

        root = Path(settings.BASE_DIR)
        for relative in [
            "templates/pages/compare_search.html",
            "templates/pages/compare_page.html",
            "templates/components/compare_result.html",
            "templates/components/compare_error.html",
            "templates/components/compare_loading.html",
            "templates/components/compare_intro.html",
            "templates/components/store_price_row.html",
            "templates/components/store_filter.html",
            "templates/components/document_head.html",
            "templates/components/document_main_open.html",
            "templates/components/document_main_close.html",
        ]:
            with self.subTest(template=relative):
                content = (root / relative).read_text()
                self.assertNotIn("style=", content)
                self.assertNotIn("<script", content)


class PaidPriceTextTests(SimpleTestCase):
    """O valor pago aparece como informação secundária, nunca como preço da linha."""

    def test_it_shows_the_pack_and_the_amount_paid(self):
        texto = comparison.paid_text({
            "store_id": "s1", "last_purchase": {
                "date": "2026-10-23", "quantity": 1.0, "unit_price": 24.9,
                "paid_total": 24.9, "sale_unit": "UN", "content_kind": "FIXED",
                "content_quantity": 400, "content_unit": "ML",
            },
        })
        self.assertEqual(texto, "última compra: 400 ml · R$ 24,90 · 23/10/2026")

    def test_variable_weight_uses_the_weighed_quantity(self):
        texto = comparison.paid_text({
            "store_id": "s1", "last_purchase": {
                "date": "2026-10-23", "quantity": 0.380, "unit_price": 17.99,
                "paid_total": 6.84, "sale_unit": "KG", "content_kind": "VARIABLE",
            },
        })
        self.assertIn("0,38 kg", texto)
        self.assertIn("R$ 6,84", texto)

    def test_large_quantities_use_the_unit_people_say(self):
        def rotulo(quantidade, unidade):
            return comparison._human_quantity(quantidade, unidade)

        self.assertEqual(rotulo(1000, "ML"), "1 L")
        self.assertEqual(rotulo(1500, "ML"), "1,5 L")
        self.assertEqual(rotulo(500, "ML"), "500 ml")
        self.assertEqual(rotulo(1000, "G"), "1 kg")
        self.assertEqual(rotulo(2500, "G"), "2,5 kg")
        self.assertEqual(rotulo(380, "G"), "380 g")
        self.assertEqual(rotulo(1, "UN"), "1 un")

    def test_absence_is_empty_and_never_zero(self):
        self.assertEqual(comparison.paid_text({"store_id": "s1"}), "")
        self.assertEqual(comparison.paid_text({"last_purchase": None}), "")

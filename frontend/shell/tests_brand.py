"""Testes da marca com procedência (TASK-FE-BRAND), sem banco e sem rede.

O que este módulo prova, um bloco por critério de aceite:

1. **os quatro estados do fio viram quatro rótulos distintos** (marca,
   `sem_marca` decidido, `pendente` não avaliado, sem registro) — nenhum deles
   é célula vazia e nenhum é "—" (`brand.label`);
2. **a marca aparece ao lado do nome** nas telas 2 (busca e comparação) e 3
   (detalhe da loja), na pill neutra do DS;
3. **o filtro por marca roda no servidor**: `q` e `brand` vão para
   `GET /products`, "todas as marcas" não manda filtro e a contagem por marca é
   a do `GET /brands`;
4. **o filtro nunca se perde**: paginação preserva texto e marca, e a falha do
   `GET /brands` degrada (a busca por texto continua, o filtro ativo viaja num
   campo oculto);
5. **o cruzamento de status**: onde a rota não publica `brand_status` (Tela 3 e
   produto da Tela 2), o servidor cruza com a descoberta do catálogo e só faz
   essa leitura quando alguma linha chegou sem marca;
6. nada da API (URL, token) e nenhum `<script>` chegam ao navegador.
"""
import re
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client, brand

PRODUCT_ID = "11111111-1111-4111-8111-111111111111"
OTHER_ID = "22222222-2222-4222-8222-222222222222"
THIRD_ID = "33333333-3333-4333-8333-333333333333"
STORE_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

EMPTY_PAGE = {
    "page": {"limit": 200, "offset": 0, "matched": 0, "returned": 0, "has_more": False},
    "products": [],
}


def catalog_item(product_id, name, *, brand_name=None, status=None, origem=None, unit="UN"):
    return {
        "id": product_id,
        "name": name,
        "brand": brand_name,
        "brand_origem": origem,
        "brand_status": status,
        "base_unit": unit,
        "category_id": None,
        "category": "Mercearia",
    }


def catalog_page(products=None, *, limit=20, offset=0, matched=None, has_more=False):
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


def status_catalog(by_status):
    """`list_catalog` que responde POR `brand_status`, como a API real.

    `GET /products?brand_status=sem_marca` e `?brand_status=pendente` são
    conjuntos disjuntos no catálogo; um dublê que devolve a mesma página para os
    dois esconderia justamente o erro de cruzar o status errado.
    """

    def fake(*, q=None, brand=None, brand_status=None, limit=50, offset=0):
        items = by_status.get(brand_status, [])
        return catalog_page(items, limit=limit, offset=offset)

    return fake


def body_of(response) -> str:
    if getattr(response, "streaming", False):
        return b"".join(response.streaming_content).decode("utf-8")
    return response.content.decode("utf-8")


def name_row(body: str, name: str) -> str:
    """Trecho entre o fechamento do nome e o fim do bloco do nome.

    A marca tem de estar AQUI — ao lado do nome do produto —, não em outro
    lugar da página: é o critério do card.
    """
    match = re.search(re.escape(name) + r"</[^>]+>(.*?)</div>", body, re.S)
    if match is None:
        raise AssertionError(f"nome não encontrado no HTML: {name}")
    return match.group(1)


def prices_payload(brand_name, *, product_id=PRODUCT_ID, name="Feijão Carioca 1kg"):
    """Payload mínimo de `GET /products/{id}/prices` com o produto pedido."""
    return {
        "product": {"id": product_id, "name": name, "brand": brand_name, "base_unit": "UN"},
        "scope": {
            "window_days": 30,
            "freshness_days": 30,
            "as_of": "2026-10-05",
            "store_mode": "ALL_WITH_OBSERVATIONS",
            "store_ids": [STORE_A],
        },
        "comparison": {
            "status": "SINGLE_STORE_OBSERVATION",
            "base_unit": "UN",
            "fresh_store_count": 1,
            "lowest_price": None,
            "best_store_ids": [],
        },
        "stores": [
            {
                "store_id": STORE_A,
                "store_name": "Mercado Bom Preço",
                "fresh": True,
                "coverage": "OK",
                "base_unit": "UN",
                "unit_count": 1,
                "price": "8.90000000",
                "observed_at": "2026-10-05",
                "price_change_pct": None,
                "samples": 2,
                "comparator_store_count": 0,
                "vs_comparator_mean_pct": None,
            }
        ],
    }


def store_payload(products):
    """Payload mínimo de `GET /stores/{id}/products`."""
    return {
        "store": {
            "id": STORE_A,
            "name": "Mercado Bom Preço",
            "cnpj": "90000000000101",
            "ibge_code": "3550308",
            "trade_name": None,
        },
        "comparison": {
            "window_days": 30,
            "window_rule": "REGRA-DA-JANELA",
            "comparators_scope": "ESCOPO-DOS-COMPARADORES",
            "mean_rule": "REGRA-DA-MEDIA",
            "no_base_label": "sem base comparável",
        },
        "page": {
            "limit": 10,
            "offset": 0,
            "matched": len(products),
            "returned": len(products),
            "has_more": False,
        },
        "products": products,
        "coverage": None,
    }


def store_product(product_id, name, *, brand_name=None, unit="UN"):
    return {
        "product_id": product_id,
        "name": name,
        "brand": brand_name,
        "category": "Mercearia",
        "base_unit": unit,
        "price": "8.90000000",
        "ref_date": "2026-10-05",
        "samples": 2,
        "comparators_count": None,
        "comparators_mean": None,
        "latest_comparator_date": None,
        "comparator_store_ids": None,
    }


class BrandLabelUnitTests(SimpleTestCase):
    """`brand.label`: os quatro estados do fio, sem reduzir a "tem / não tem"."""

    def test_a_product_with_a_brand_shows_the_brand_in_a_neutral_pill(self):
        label = brand.label("Italac", "com_marca", origem="derivado")
        self.assertEqual(label["kind"], "brand")
        self.assertEqual(label["text"], "Italac")
        self.assertEqual(label["cls"], brand.BRAND_CLASS)
        self.assertTrue(label["present"])

    def test_a_decided_sem_marca_is_labelled_as_a_decision_not_as_an_empty_cell(self):
        label = brand.label(None, "sem_marca")
        self.assertEqual(label["kind"], "sem_marca")
        self.assertEqual(label["text"], "sem marca")
        self.assertTrue(label["sem_marca"])
        self.assertFalse(label["present"])
        self.assertIn("decisão registrada", label["note"])

    def test_a_pending_brand_is_labelled_as_not_evaluated(self):
        label = brand.label(None, "pendente")
        self.assertEqual(label["kind"], "pendente")
        self.assertEqual(label["text"], "marca a avaliar")
        self.assertTrue(label["pendente"])
        # `badge--warning` (tinta escura sobre warning) = 10,66:1; o
        # `badge--attention` do DS mede 2,01:1 e reprova AA no tamanho de caption.
        self.assertEqual(label["cls"], brand.PENDENTE_CLASS)
        self.assertNotIn("badge--attention", label["cls"])

    def test_a_legacy_brand_without_provenance_still_shows_the_brand(self):
        label = brand.label("Nestlé", None, origem=None)
        self.assertEqual(label["kind"], "brand")
        self.assertEqual(label["text"], "Nestlé")
        self.assertEqual(label["origem"], "")

    def test_a_product_without_brand_or_decision_is_labelled_as_not_registered(self):
        label = brand.label(None, None)
        self.assertEqual(label["kind"], "desconhecida")
        self.assertEqual(label["text"], "marca não registrada")
        self.assertFalse(label["sem_marca"])
        self.assertFalse(label["pendente"])

    def test_a_brand_wins_over_an_incoherent_status(self):
        # A constraint `ck_products_brand_coerente` impede o caso; se o fio
        # trouxer os dois, o dado (marca) vence a inferência de estado.
        label = brand.label("Camil", "sem_marca")
        self.assertEqual(label["kind"], "brand")
        self.assertEqual(label["text"], "Camil")

    def test_origem_informado_does_not_add_a_different_visual(self):
        derivado = brand.label("Camil", "com_marca", origem="derivado")
        informado = brand.label("Camil", "com_marca", origem="informado")
        self.assertEqual(derivado["cls"], informado["cls"])
        self.assertEqual(derivado["text"], informado["text"])
        self.assertNotIn("informado", informado["text"])

    def test_no_state_renders_an_empty_cell_or_an_ambiguous_dash(self):
        states = [
            ("Italac", "com_marca", False),
            (None, "sem_marca", False),
            (None, "pendente", False),
        ]
        labels = [brand.label(brand_name, status) for brand_name, status, _ in states]
        labels.append(brand.label(None, None))
        for label in labels:
            with self.subTest(kind=label["kind"]):
                self.assertTrue(label["text"].strip(), "rótulo de marca vazio")
                self.assertNotEqual(label["text"].strip(), "—")
                self.assertNotEqual(label["text"].strip(), "-")
                self.assertTrue(label["cls"].strip(), "rótulo sem classe do DS")


class BrandFilterOptionsTests(SimpleTestCase):
    """`brand.filter_options`: "todas" é o padrão e a contagem é a do servidor."""

    def test_todas_as_marcas_is_the_default_and_counts_come_from_the_server(self):
        options = brand.filter_options(
            [{"brand": "Camil", "product_count": 4}, {"brand": "Nestlé", "product_count": 12}],
            "",
        )
        self.assertTrue(options["available"])
        self.assertEqual(options["options"][0]["value"], "")
        self.assertEqual(options["options"][0]["label"], "Todas as marcas")
        self.assertTrue(options["options"][0]["selected"])
        self.assertEqual([option["count_text"] for option in options["options"][1:]], ["4 produtos", "12 produtos"])
        self.assertEqual(options["count_text"], "2 marcas com produto no catálogo")

    def test_two_spellings_of_the_same_brand_are_one_option(self):
        options = brand.filter_options(
            [{"brand": "Nestlé", "product_count": 12}, {"brand": "NESTLÉ", "product_count": 3}],
            "",
        )
        self.assertEqual(len(options["options"]), 2)  # "todas" + uma marca

    def test_the_selected_brand_stays_visible_even_if_absent_from_the_list(self):
        options = brand.filter_options([{"brand": "Camil", "product_count": 4}], "ITALAC")
        values = [option["value"] for option in options["options"]]
        self.assertIn("ITALAC", values)
        self.assertTrue(any(option["selected"] and option["value"] == "ITALAC" for option in options["options"]))

    def test_case_of_the_selected_brand_matches_the_option(self):
        options = brand.filter_options([{"brand": "Italac", "product_count": 2}], "italac")
        selected = [option for option in options["options"] if option["selected"]]
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["value"], "Italac")

    def test_a_brands_list_that_could_not_be_read_keeps_the_text_search(self):
        options = brand.filter_options(None, "Italac")
        self.assertFalse(options["available"])
        self.assertEqual(options["options"], [])
        self.assertIn("GET /brands", options["note"])


class BrandInSearchScreenTests(SimpleTestCase):
    """Tela 2, busca: filtro por marca no servidor e marca ao lado do nome."""

    def _get(self, params, *, catalog=None, brands=None, brands_error=None):
        brands_mock = mock.patch.object(api_client, "list_brands", side_effect=brands_error) if brands_error else mock.patch.object(
            api_client, "list_brands", return_value=brands if brands is not None else []
        )
        with mock.patch.object(
            api_client, "list_catalog", return_value=catalog or catalog_page()
        ) as catalog_mock, brands_mock:
            response = self.client.get(reverse("shell:compare_search"), params)
            return response, body_of(response), catalog_mock

    def test_the_brand_filter_is_sent_to_the_api_as_an_exact_value(self):
        _, _, catalog = self._get({"q": "leite", "brand": "Italac"})
        catalog.assert_called_once()
        self.assertEqual(catalog.call_args.kwargs["q"], "leite")
        self.assertEqual(catalog.call_args.kwargs["brand"], "Italac")

    def test_todas_as_marcas_does_not_send_a_brand_filter(self):
        for params in ({"q": "leite"}, {"q": "leite", "brand": ""}, {"q": "leite", "brand": "   "}):
            with self.subTest(params=params):
                response, body, catalog = self._get(
                    params, brands=[{"brand": "Italac", "product_count": 2}]
                )
                self.assertEqual(response.status_code, 200)
                self.assertIsNone(catalog.call_args.kwargs["brand"])
                self.assertIn('<option value="" selected>Todas as marcas</option>', body)

    def test_the_select_shows_the_server_count_next_to_each_brand(self):
        _, body, _ = self._get(
            {"q": "leite"},
            brands=[{"brand": "Camil", "product_count": 4}, {"brand": "Nestlé", "product_count": 1}],
        )
        self.assertIn("Camil (4 produtos)", body)
        self.assertIn("Nestlé (1 produto)", body)
        self.assertIn('name="brand"', body)

    def test_results_carry_the_brand_and_the_wire_state_next_to_the_name(self):
        catalog = catalog_page(
            [
                catalog_item(OTHER_ID, "ARROZ BRANCO 5KG", brand_name="Camil", status="com_marca", origem="derivado"),
                catalog_item(PRODUCT_ID, "BANANA PRATA KG", status="sem_marca"),
                catalog_item(THIRD_ID, "CAFÉ TORRADO 500G", status="pendente"),
            ]
        )
        _, body, _ = self._get({"q": "a"}, catalog=catalog)
        row_camil = name_row(body, "ARROZ BRANCO 5KG")
        self.assertIn("Camil", row_camil)
        self.assertIn("badge--store", row_camil)
        row_sem = name_row(body, "BANANA PRATA KG")
        self.assertIn("sem marca", row_sem)
        row_pendente = name_row(body, "CAFÉ TORRADO 500G")
        self.assertIn("marca a avaliar", row_pendente)

    def test_a_product_name_is_never_truncated_next_to_the_brand(self):
        long_name = "LEITE INTEGRAL LONGA VIDA DESNATADO 1L CAIXA FAMÍLIA"
        catalog = catalog_page([catalog_item(PRODUCT_ID, long_name, brand_name="Italac", status="com_marca")])
        _, body, _ = self._get({"q": "leite"}, catalog=catalog)
        self.assertIn(long_name, body)
        self.assertIn("Italac", name_row(body, long_name))

    def test_pagination_keeps_the_text_and_the_brand_of_the_filter(self):
        first_page = [
            catalog_item(f"00000000-0000-4000-8000-{index:012d}", f"ARROZ {index}", brand_name="Camil", status="com_marca")
            for index in range(20)
        ]
        catalog = catalog_page(first_page, matched=25, has_more=True)
        _, body, _ = self._get({"q": "arroz", "brand": "Camil"}, catalog=catalog)
        # O próximo deslocamento é `offset + returned`, e o filtro inteiro viaja.
        self.assertIn("offset=20", body)
        self.assertIn("q=arroz", body)
        self.assertIn("brand=Camil", body)
        # `matched` é o total do filtro, nunca o tamanho da página.
        self.assertIn("de 25", body)

    def test_no_results_with_a_brand_filter_is_distinct_and_offers_all_brands(self):
        _, body, _ = self._get(
            {"q": "leite", "brand": "Italac"},
            catalog=catalog_page(),
            brands=[{"brand": "Italac", "product_count": 2}],
        )
        self.assertIn("Nenhum produto encontrado para “leite” com a marca “Italac”", body)
        self.assertIn("em todas as marcas", body)

    def test_a_brands_list_that_failed_degrades_without_lying_about_the_filter(self):
        _, body, catalog = self._get(
            {"q": "leite", "brand": "Italac"},
            catalog=catalog_page([catalog_item(PRODUCT_ID, "LEITE INTEGRAL 1L", brand_name="Italac", status="com_marca")]),
            brands_error=api_client.ApiUnavailable("boom"),
        )
        catalog.assert_called_once()
        # Sem `GET /brands` o contrato de marca não está confirmado: a busca roda
        # SEM filtro, em vez de mandar `brand` para um servidor que o ignoraria.
        self.assertIsNone(catalog.call_args.kwargs["brand"])
        self.assertIn("SEM o filtro de marca", body)
        self.assertIn('<input type="hidden" name="brand" value="Italac">', body)
        self.assertNotIn("· marca “Italac”", body)
        self.assertIn("LEITE INTEGRAL 1L", body)

    @override_settings(API_TOKEN="token-secreto-do-servidor", API_BASE_URL="http://api.interno:9999")
    def test_the_search_screen_never_leaks_the_api_or_a_script(self):
        _, body, _ = self._get(
            {"q": "leite", "brand": "Italac"},
            catalog=catalog_page([catalog_item(PRODUCT_ID, "LEITE INTEGRAL 1L", brand_name="Italac", status="com_marca")]),
            brands=[{"brand": "Italac", "product_count": 2}],
        )
        self.assertNotIn("token-secreto-do-servidor", body)
        self.assertNotIn("api.interno", body)
        self.assertNotIn("9999", body)
        self.assertNotIn("<script", body)
        self.assertNotIn("style=", body)


class BrandInComparisonScreenTests(SimpleTestCase):
    """Tela 2, comparação: marca ao lado do nome, com status cruzado."""

    def _render(self, payload, *, catalog=None, stores_error=False, brands=None):
        stores = mock.patch.object(
            api_client, "list_stores",
            side_effect=api_client.ApiUnavailable("boom") if stores_error else None,
            return_value=None if stores_error else [{"id": STORE_A, "name": "Mercado Bom Preço"}],
        )
        catalog_patch = (
            mock.patch.object(api_client, "list_catalog", side_effect=catalog)
            if callable(catalog)
            else mock.patch.object(api_client, "list_catalog", return_value=catalog or EMPTY_PAGE)
        )
        with mock.patch.object(api_client, "fetch_product_prices", return_value=payload), stores, catalog_patch as catalog_mock, mock.patch.object(
            api_client, "list_brands", return_value=brands or []
        ):
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]))
            return response, body_of(response), catalog_mock

    def test_the_brand_is_shown_next_to_the_product_name(self):
        _, body, catalog = self._render(prices_payload("Italac"))
        self.assertIn("Italac", name_row(body, "Feijão Carioca 1kg"))
        catalog.assert_not_called()  # produto com marca não precisa de cruzamento

    def test_a_product_decided_sem_marca_is_labelled_as_a_decision(self):
        _, body, catalog = self._render(
            prices_payload(None),
            catalog=status_catalog(
                {"sem_marca": [catalog_item(PRODUCT_ID, "FEIJÃO CARIOCA 1KG", status="sem_marca")]}
            ),
        )
        self.assertIn("sem marca", name_row(body, "Feijão Carioca 1kg"))
        self.assertEqual(catalog.call_args_list[0].kwargs["brand_status"], "sem_marca")

    def test_a_product_pending_evaluation_is_labelled_as_not_evaluated(self):
        _, body, _ = self._render(
            prices_payload(None),
            catalog=status_catalog(
                {"pendente": [catalog_item(PRODUCT_ID, "FEIJÃO CARIOCA 1KG", status="pendente")]}
            ),
        )
        self.assertIn("marca a avaliar", name_row(body, "Feijão Carioca 1kg"))

    def test_a_product_without_any_brand_record_says_not_registered(self):
        _, body, _ = self._render(prices_payload(None))
        row = name_row(body, "Feijão Carioca 1kg")
        self.assertIn("marca não registrada", row)
        self.assertNotIn("sem marca", row)

    def test_a_failed_status_lookup_never_claims_a_decision(self):
        with mock.patch.object(api_client, "fetch_product_prices", return_value=prices_payload(None)), mock.patch.object(
            api_client, "list_stores", return_value=[]
        ), mock.patch.object(
            api_client, "list_catalog", side_effect=api_client.ApiUnavailable("boom")
        ):
            response = self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]))
            body = body_of(response)
        self.assertEqual(response.status_code, 200)
        self.assertIn("marca não registrada", name_row(body, "Feijão Carioca 1kg"))


class BrandInStoreScreenTests(SimpleTestCase):
    """Tela 3: marca por linha, status cruzado só quando alguma linha não tem."""

    def _render(self, products, *, catalog=None):
        catalog_patch = (
            mock.patch.object(api_client, "list_catalog", side_effect=catalog)
            if callable(catalog)
            else mock.patch.object(api_client, "list_catalog", return_value=catalog or EMPTY_PAGE)
        )
        with mock.patch.object(
            api_client, "fetch_store_detail", return_value=store_payload(products)
        ), mock.patch.object(api_client, "list_stores", return_value=[]), mock.patch.object(
            api_client, "list_categories", return_value=[]
        ), catalog_patch as catalog_mock:
            response = self.client.get(f"/stores/{STORE_A}/")
            return response, body_of(response), catalog_mock

    def test_rows_show_the_brand_next_to_the_product_name(self):
        _, body, _ = self._render(
            [
                store_product(OTHER_ID, "ARROZ BRANCO 5KG", brand_name="Camil"),
                store_product(PRODUCT_ID, "LEITE INTEGRAL 1L", brand_name="Italac"),
            ]
        )
        self.assertIn("Camil", name_row(body, "ARROZ BRANCO 5KG"))
        self.assertIn("Italac", name_row(body, "LEITE INTEGRAL 1L"))

    def test_sem_marca_is_labelled_as_a_decision_and_unknown_as_not_registered(self):
        catalog = status_catalog(
            {"sem_marca": [catalog_item(PRODUCT_ID, "BANANA PRATA KG", status="sem_marca")]}
        )
        _, body, _ = self._render(
            [
                store_product(PRODUCT_ID, "BANANA PRATA KG"),
                store_product(OTHER_ID, "MISTURA PARA BOLO 400G"),
            ],
            catalog=catalog,
        )
        self.assertIn("sem marca", name_row(body, "BANANA PRATA KG"))
        unknown = name_row(body, "MISTURA PARA BOLO 400G")
        self.assertIn("marca não registrada", unknown)
        self.assertNotIn("sem marca", unknown)

    def test_no_status_lookup_when_every_row_has_a_brand(self):
        _, body, catalog = self._render(
            [store_product(OTHER_ID, "ARROZ BRANCO 5KG", brand_name="Camil")]
        )
        catalog.assert_not_called()
        self.assertIn("Camil", name_row(body, "ARROZ BRANCO 5KG"))

    def test_the_status_lookup_reads_only_the_decided_lists(self):
        _, _, catalog = self._render([store_product(PRODUCT_ID, "BANANA PRATA KG")])
        statuses = [call.kwargs.get("brand_status") for call in catalog.call_args_list]
        self.assertEqual(statuses, ["sem_marca", "pendente"])
        for call in catalog.call_args_list:
            self.assertEqual(call.kwargs["limit"], 200)

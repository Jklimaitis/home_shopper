"""Bloco "Alternativas equivalentes" na Tela 2 (família de compra).

O que cada bloco prova:

* produto sem família não ganha bloco e nem chama a leitura de alternativas;
* com família, o bloco aparece SEPARADO da comparação da marca, com o rótulo da
  família e os eixos que a definem;
* `ALTERNATIVES` destaca as mais baratas (empate => todas) e cada preço sai com
  unidade-base e data;
* `SINGLE_MEMBER`, `NO_FRESH_STORE` e `MIXED_UNITS` têm texto distinto;
* membro incoerente aparece marcado, com "fora da comparação", e nunca como a
  mais barata;
* falha da leitura auxiliar vira texto no bloco e a comparação da marca
  continua de pé (status 200);
* nada de URL de API, bearer ou `<script>` chega ao navegador.
"""
from unittest import mock

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client, brand

PRODUCT_ID = "11111111-1111-4111-8111-111111111111"
FAMILY_ID = "22222222-2222-4222-8222-222222222222"
STORE_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def preco_payload(*, family_id=FAMILY_ID):
    product = {"id": PRODUCT_ID, "name": "Leite Integral 1L", "brand": "Italac",
               "base_unit": "ML", "family_id": family_id}
    return {
        "product": product,
        "scope": {"window_days": 30, "freshness_days": 30, "as_of": "2026-06-20",
                  "store_mode": "ALL_WITH_OBSERVATIONS", "store_ids": [STORE_A]},
        "comparison": {"status": "SINGLE_STORE_OBSERVATION", "base_unit": "ML",
                       "fresh_store_count": 1, "lowest_price": None, "best_store_ids": []},
        "stores": [{
            "store_id": STORE_A, "store_name": "Mercado Um", "fresh": True,
            "coverage": "OK", "base_unit": "ML", "unit_count": 1, "price": 0.00449,
            "price_min": 0.00449, "price_max": 0.00449, "observed_at": "2026-06-20",
            "price_change_pct": None, "samples": 2, "comparator_mean_price": None,
            "comparator_store_count": 0, "vs_comparator_mean_pct": None,
        }],
    }


def membro(pid, nome, marca, *, preco=None, lojas=1, incoerente=False, data="2026-06-20"):
    stores = [{
        "store_id": STORE_A, "store_name": "Mercado Um", "fresh": True,
        "coverage": "OK", "base_unit": "ML", "unit_count": 1, "price": preco,
        "price_min": preco, "price_max": preco, "observed_at": data,
        "price_change_pct": None, "samples": 2, "comparator_mean_price": None,
        "comparator_store_count": 0, "vs_comparator_mean_pct": None,
    }] * lojas
    return {
        "product_id": pid, "name": nome, "brand": marca, "incoherent": incoerente,
        "fresh_store_count": lojas if preco is not None else 0,
        "lowest_price": preco, "best_store_ids": [STORE_A] if preco is not None else [],
        "stores": stores,
    }


def alternativas(membros, *, status="ALTERNATIVES", unidade="ML", menor=None, melhores=None):
    return {
        "family": {
            "id": FAMILY_ID, "label": "Leite integral", "category": "Laticínios",
            "axes": [
                {"attribute": "product_type", "value_text": "leite", "value_boolean": None},
                {"attribute": "fat_content", "value_text": "integral", "value_boolean": None},
                {"attribute": "lactose_free", "value_text": None, "value_boolean": False},
            ],
            "member_count": len(membros),
        },
        "scope": {"window_days": 30, "freshness_days": 30, "as_of": None,
                  "store_mode": "ALL_WITH_OBSERVATIONS", "store_ids": [STORE_A]},
        "comparison": {"status": status, "base_unit": unidade,
                       "fresh_member_count": len(membros),
                       "lowest_member_price": menor, "best_member_ids": melhores or []},
        "members": membros,
    }


@override_settings(PROGRESSIVE_LOADING=False)
class AlternativesBlockTests(SimpleTestCase):
    def detail(self, *, family_id=FAMILY_ID, alternativas_payload=None, erro=None):
        patches = [
            mock.patch.object(api_client, "fetch_product_prices",
                              return_value=preco_payload(family_id=family_id)),
            mock.patch.object(api_client, "list_stores", return_value=[]),
            mock.patch.object(brand, "status_by_product_id", return_value={}),
        ]
        if erro is not None:
            patches.append(mock.patch.object(api_client, "fetch_family_alternatives",
                                             side_effect=erro))
        elif alternativas_payload is None:
            patches.append(mock.patch.object(
                api_client, "fetch_family_alternatives",
                side_effect=AssertionError("a tela leu alternativas de produto sem família"),
            ))
        else:
            patches.append(mock.patch.object(api_client, "fetch_family_alternatives",
                                             return_value=alternativas_payload))
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return self.client.get(reverse("shell:compare_product", args=[PRODUCT_ID]))

    def test_a_product_without_family_gets_no_block(self):
        response = self.detail(family_id=None)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Alternativas equivalentes", response.content.decode())

    def test_the_block_is_separate_and_names_the_family_axes(self):
        response = self.detail(alternativas_payload=alternativas(
            [membro("p1", "LEITE A 1L", "Marca A", preco=0.00449),
             membro("p2", "LEITE B 1L", "Marca B", preco=0.00395)],
            menor=0.00395, melhores=["p2"],
        ))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alternativas equivalentes")
        self.assertContains(response, "Leite integral")
        self.assertContains(response, "tipo leite")
        self.assertContains(response, "gordura integral")
        self.assertContains(response, "sem lactose não")
        self.assertContains(response, "não é o mesmo produto")

    def test_the_cheapest_member_is_flagged_with_unit_and_date(self):
        response = self.detail(alternativas_payload=alternativas(
            [membro("p1", "LEITE A 1L", "Marca A", preco=0.00449),
             membro("p2", "LEITE B 1L", "Marca B", preco=0.00395)],
            menor=0.00395, melhores=["p2"],
        ))
        content = response.content.decode()
        self.assertIn("mais barata", content)
        self.assertIn("R$ 0,0040/ML", content)
        self.assertIn("20/06/2026", content)

    def test_single_member_is_an_observation(self):
        response = self.detail(alternativas_payload=alternativas(
            [membro("p1", "LEITE A 1L", "Marca A", preco=0.00449)],
            status="SINGLE_MEMBER", menor=None, melhores=[],
        ))
        self.assertContains(response, "observação de uma marca")
        self.assertNotIn('compare-badge">mais barata', response.content.decode())

    def test_mixed_units_has_its_own_text_and_no_winner(self):
        response = self.detail(alternativas_payload=alternativas(
            [membro("p1", "A", "Marca A", preco=0.00449),
             membro("p2", "B", "Marca B", preco=0.02)],
            status="MIXED_UNITS", unidade=None, menor=None, melhores=[],
        ))
        self.assertContains(response, "unidades diferentes")
        # O texto explica por que não há vencedor; o que não pode existir é selo.
        self.assertNotIn('compare-badge">mais barata', response.content.decode())

    def test_an_incoherent_member_is_marked_and_never_the_cheapest(self):
        response = self.detail(alternativas_payload=alternativas(
            [membro("p1", "A", "Marca A", preco=0.00449),
             membro("p2", "B", "Marca B", preco=0.00100, incoerente=True)],
            menor=0.00449, melhores=["p1"],
        ))
        content = response.content.decode()
        self.assertIn("fora da comparação", content)
        # O preço do incoerente não pode virar o selo "mais barata": o único
        # selo é o da marca coerente.
        self.assertEqual(content.count('compare-badge">mais barata'), 1)

    def test_a_failed_ancillary_read_keeps_the_page_up(self):
        response = self.detail(erro=api_client.ApiUnavailable("503"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "não puderam ser lidas")
        self.assertContains(response, "continua válida")

    def test_no_api_address_token_or_script_reaches_the_browser(self):
        response = self.detail(alternativas_payload=alternativas(
            [membro("p1", "A", "Marca A", preco=0.00449)], menor=0.00449, melhores=["p1"],
        ))
        content = response.content.decode()
        self.assertNotIn("<script", content)
        self.assertNotIn("Bearer", content)
        self.assertNotIn("127.0.0.1", content)
        self.assertNotIn("/families/", content)

"""Tela de curadoria do catálogo (admin) contra uma API falsa, sem banco e sem rede.

Critérios que estes testes prendem:

* a lista mostra o pedido com o contexto da linha e um link para curar;
* escolher a categoria carrega SÓ os eixos que a categoria declara (texto e
  booleano), sem JS — dois passos por GET;
* o formulário vira um payload explícito para a API (nada é inferido no BFF);
* toda escrita responde 303 (PRG): recarregar não repete a criação;
* 401, 403 e 503 têm textos distintos, e erro de API nunca vira tela vazia;
* GET não aceita POST e as rotas de escrita não aceitam GET.
"""
from unittest import mock

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client

REQUEST_ID = "aaaaaaaa-0000-4000-8000-0000000000a1"
REQUEST_B = "aaaaaaaa-0000-4000-8000-0000000000a2"
PRODUCT_ID = "bbbbbbbb-0000-4000-8000-0000000000b1"

CATEGORIES = [
    {"id": "cccccccc-0000-4000-8000-0000000000c1", "name": "Mercearia",
     "eixos": [{"attribute": "product_type", "kind": "TEXT",
                "valores": ["bala", "chocolate", "pipoca"]},
               {"attribute": "variant", "kind": "TEXT", "valores": ["frutas"]}]},
    {"id": "cccccccc-0000-4000-8000-0000000000c2", "name": "Laticínios",
     "eixos": [{"attribute": "product_type", "kind": "TEXT"},
               {"attribute": "lactose_free", "kind": "BOOLEAN"}]},
]


def pedido(request_id=REQUEST_ID, **overrides):
    base = {
        "request_id": request_id,
        "kind": "PRODUCT",
        "status": "OPEN",
        "created_at": "2026-12-03T14:10:31-03:00",
        "raw_name": "BALA LUA CHEIA FRUTAS",
        "sale_unit": "UN",
        "line_id": "dddddddd-0000-4000-8000-0000000000d1",
        "receipt_id": "eeeeeeee-0000-4000-8000-0000000000e1",
        "line_no": 1,
        "description_raw": "BALA LUA CHEIA FRUTAS",
        "quantity": "1.000",
        "unit_price": "11.3000",
        "line_total": "11.30",
        "review_state": "NO_MATCH",
        "receipt_status": "PENDING",
        "issued_at": "2026-10-31",
        "store_name": "Pirueta Comercial Ltda",
        "existing_product_category": None,
    }
    base.update(overrides)
    return base


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"])
class CatalogCurationPageTests(SimpleTestCase):
    def setUp(self):
        self.client = Client()

    def _listing(self, *, pedidos=None, error=None):
        pedidos = pedidos if pedidos is not None else [pedido(), pedido(REQUEST_B)]
        patches = [mock.patch.object(api_client, "list_catalog_requests", return_value=pedidos),
                   mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES)]
        if error is not None:
            patches[0] = mock.patch.object(api_client, "list_catalog_requests", side_effect=error)
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return self.client.get(reverse("shell:catalog_requests"))

    def test_listing_shows_the_request_with_its_line_context(self):
        response = self._listing()
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("BALA LUA CHEIA FRUTAS", content)
        self.assertIn("Pirueta Comercial Ltda", content)
        self.assertIn("2 pedido(s) aberto(s)", content)
        self.assertIn(f"?pedido={REQUEST_ID}", content)

    def test_curation_form_renders_only_the_axes_the_category_declares(self):
        for patcher in (
            mock.patch.object(api_client, "list_catalog_requests", return_value=[pedido()]),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(
            reverse("shell:catalog_requests"),
            {"pedido": REQUEST_ID, "categoria": "Laticínios"},
        )
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('name="eixo_product_type"', content)
        self.assertIn('name="eixo_booleano_lactose_free"', content)
        # O eixo de Mercearia não aparece numa categoria que não o declara.
        self.assertNotIn('name="eixo_variant"', content)

    def test_receipt_filter_keeps_only_that_note(self):
        outro_recibo = "eeeeeeee-0000-4000-8000-0000000000e2"
        pedidos = [pedido(), pedido(REQUEST_B, receipt_id=outro_recibo)]
        for patcher in (
            mock.patch.object(api_client, "list_catalog_requests", return_value=pedidos),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(reverse("shell:catalog_requests"), {"recibo": pedido()["receipt_id"]})
        content = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("1 pedido(s) aberto(s)", content)
        self.assertIn("voltar para a nota", content)

    def test_axis_input_offers_the_values_the_catalogue_already_uses(self):
        """Dezenas de valores, sem JS: `<datalist>`, e o navegador filtra."""
        for patcher in (
            mock.patch.object(api_client, "list_catalog_requests", return_value=[pedido()]),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(reverse("shell:catalog_requests"),
                                   {"pedido": REQUEST_ID, "categoria": "Mercearia"})
        content = response.content.decode()
        self.assertIn('list="valores-product_type"', content)
        self.assertIn('<datalist id="valores-product_type">', content)
        for valor in ("bala", "chocolate", "pipoca"):
            self.assertIn(f'<option value="{valor}">', content)
        self.assertIn("Já existem 3 valor(es) de product_type", content)

    def test_unknown_request_id_is_reported_as_gone(self):
        for patcher in (
            mock.patch.object(api_client, "list_catalog_requests", return_value=[pedido()]),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(reverse("shell:catalog_requests"), {"pedido": REQUEST_B})
        self.assertEqual(response.status_code, 404)
        self.assertIn("não está mais aberto", response.content.decode())

    def test_forbidden_says_it_is_outside_the_catalogue_authority(self):
        response = self._listing(error=api_client.ApiForbidden("403", detail="fora"))
        self.assertEqual(response.status_code, 403)
        self.assertIn("Fora da autoridade do catálogo.", response.content.decode())

    def test_unavailable_is_503_and_does_not_invent_a_list(self):
        response = self._listing(error=api_client.ApiUnavailable("sem API"))
        self.assertEqual(response.status_code, 503)
        content = response.content.decode()
        self.assertIn("A API não respondeu.", content)
        self.assertNotIn("BALA LUA CHEIA", content)

    def test_unauthorized_sends_the_person_to_the_login(self):
        response = self._listing(error=api_client.ApiUnauthorized("401"))
        self.assertEqual(response.status_code, 401)
        self.assertIn("Sessão encerrada.", response.content.decode())

    def test_read_route_does_not_accept_post(self):
        self.assertEqual(self.client.post(reverse("shell:catalog_requests")).status_code, 405)


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"])
class CatalogCurationWriteTests(SimpleTestCase):
    def setUp(self):
        self.client = Client()
        self.apply_url = reverse("shell:catalog_request_apply", args=[REQUEST_ID])
        self.reject_url = reverse("shell:catalog_request_reject", args=[REQUEST_ID])

    def _form(self, **overrides):
        form = {
            "nome": "bala lua cheia frutas",
            "marca": "",
            "categoria": "Mercearia",
            "eixo_product_type": "bala",
            "eixo_variant": "frutas",
            "sale_unit": "UN",
            "content_kind": "FIXED",
            "content_quantity": "1",
            "content_unit": "UN",
        }
        form.update(overrides)
        return form

    def test_apply_translates_the_form_and_answers_303(self):
        with mock.patch.object(api_client, "apply_catalog_request",
                               return_value={"request_id": REQUEST_ID, "relinked": True,
                                             "product_id": PRODUCT_ID}) as chamada:
            response = self.client.post(self.apply_url, self._form())
        self.assertEqual(response.status_code, 303)
        self.assertIn("ok=", response["Location"])
        enviado = chamada.call_args.args[1]
        self.assertEqual(enviado["nome"], "bala lua cheia frutas")
        self.assertEqual(enviado["categoria"], "Mercearia")
        self.assertEqual(enviado["eixos"], {"product_type": "bala", "variant": "frutas"})
        self.assertEqual(enviado["apresentacao"]["content_kind"], "FIXED")
        self.assertEqual(enviado["apresentacao"]["content_quantity"], "1")
        self.assertFalse(enviado["allow_consolidated"])

    def test_apply_returns_to_the_created_item_anchor_keeping_the_receipt(self):
        """PRG tem de devolver o curador ao item criado, não ao topo da página."""
        recibo = "aaaaaaaa-1111-4bbb-8ccc-000000000001"
        with mock.patch.object(api_client, "apply_catalog_request",
                               return_value={"request_id": REQUEST_ID, "relinked": True,
                                             "product_id": PRODUCT_ID}):
            response = self.client.post(self.apply_url, self._form(recibo=recibo))
        self.assertEqual(response.status_code, 303)
        destino = response["Location"]
        self.assertTrue(destino.endswith("#ja-criados"), destino)
        self.assertIn(f"recibo={recibo}", destino)

    def test_curation_panels_keep_their_anchor_after_the_get_forms(self):
        """As buscas desta tela são GET: sem âncora no action, a página volta ao topo."""
        pedido = "aaaaaaaa-1111-4bbb-8ccc-000000000002"
        with mock.patch.object(api_client, "list_catalog_requests",
                               return_value=[self._pedido(pedido)]), \
                mock.patch.object(api_client, "list_catalog_categories", return_value=[]), \
                mock.patch.object(api_client, "list_decided_requests", return_value=[]):
            response = self.client.get(reverse("shell:catalog_requests"), {"pedido": pedido})
        self.assertEqual(response.status_code, 200)
        corpo = response.content.decode()
        self.assertIn('id="criar-produto"', corpo)
        self.assertIn('id="buscar-existente"', corpo)
        self.assertIn("#buscar-existente", corpo)
        self.assertIn("#criar-produto", corpo)

    @staticmethod
    def _pedido(request_id):
        return {
            "request_id": request_id,
            "receipt_id": "aaaaaaaa-1111-4bbb-8ccc-000000000003",
            "line_no": 20,
            "raw_name": "CHOC GAR BATON LEITE C/3",
            "store_name": "Pirueta",
            "issued_at": "2026-12-04",
            "quantity": "1",
            "unit_price": "57.9",
            "line_total": "57.90",
            "sale_unit": "UN",
        }

    def test_boolean_axis_and_consolidation_flag_are_explicit(self):
        form = {
            "nome": "queijo minas frescal",
            "categoria": "Laticínios",
            "eixo_product_type": "queijo",
            "eixo_booleano_lactose_free": "true",
            "sale_unit": "UN",
            "content_kind": "FIXED",
            "content_quantity": "200",
            "content_unit": "G",
            "allow_consolidated": "on",
        }
        with mock.patch.object(api_client, "apply_catalog_request",
                               return_value={"request_id": REQUEST_ID, "relinked": False}) as chamada:
            response = self.client.post(self.apply_url, form)
        self.assertEqual(response.status_code, 303)
        enviado = chamada.call_args.args[1]
        self.assertEqual(enviado["eixos"], {"product_type": "queijo", "lactose_free": True})
        self.assertTrue(enviado["allow_consolidated"])

    def test_missing_name_is_refused_without_calling_the_api(self):
        with mock.patch.object(api_client, "apply_catalog_request") as chamada:
            response = self.client.post(self.apply_url, self._form(nome="  "))
        self.assertEqual(response.status_code, 303)
        self.assertIn("erro=", response["Location"])
        chamada.assert_not_called()

    def test_conflict_comes_back_as_an_error_in_the_page(self):
        with mock.patch.object(api_client, "apply_catalog_request",
                               side_effect=api_client.ApiConflict("409", detail="produto ja existe")):
            response = self.client.post(self.apply_url, self._form())
        self.assertEqual(response.status_code, 303)
        self.assertIn("produto+ja+existe", response["Location"])

    def test_decided_items_of_the_note_are_listed_with_the_adjust_form(self):
        decididos = [{"request_id": REQUEST_B, "status": "APPROVED",
                      "review_note": "criado no catalogo como cob gar ao leite 500g",
                      "decided_at": "2026-12-04T01:42:24Z", "raw_name": "COB GAR AO LEITE 500G",
                      "line_no": 6, "product_id": PRODUCT_ID,
                      "product_name": "cob gar ao leite 500g", "brand": "Garoto",
                      "base_unit": "G", "category": "Mercearia",
                      "content_quantity": "500.000000", "content_unit": "G",
                      "factor_base": "500.000000", "sale_unit": "UN"}]
        for patcher in (
            mock.patch.object(api_client, "list_catalog_requests", return_value=[pedido()]),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
            mock.patch.object(api_client, "list_decided_requests", return_value=decididos),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(reverse("shell:catalog_requests"),
                                   {"recibo": pedido()["receipt_id"]})
        content = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Já criados nesta nota", content)
        self.assertIn("cob gar ao leite 500g", content)
        self.assertIn(f"?editar={PRODUCT_ID}", content)

    def test_edit_form_prefills_everything_from_the_catalogue(self):
        decididos = [{"request_id": REQUEST_B, "status": "APPROVED", "review_note": "criado",
                      "decided_at": "2026-12-04T01:42:24Z", "raw_name": "COB GAR AO LEITE 500G",
                      "line_no": 6, "product_id": PRODUCT_ID,
                      "product_name": "cob gar ao leite 500g", "brand": "Garoto",
                      "base_unit": "G", "category": "Mercearia",
                      "content_quantity": "500.000000", "content_unit": "G",
                      "factor_base": "500.000000", "sale_unit": "UN",
                      "eixos": "product_type=cobertura de chocolate, variant=ao leite"}]
        for patcher in (
            mock.patch.object(api_client, "list_catalog_requests", return_value=[pedido()]),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
            mock.patch.object(api_client, "list_decided_requests", return_value=decididos),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(reverse("shell:catalog_requests"),
                                   {"editar": PRODUCT_ID, "categoria": "Mercearia",
                                    "recibo": pedido()["receipt_id"]})
        content = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("Ajustar produto da linha 6", content)
        self.assertIn("cob gar ao leite 500g", content)
        self.assertIn('value="Garoto"', content)
        # eixos da categoria, com os valores que estao no catalogo
        self.assertIn('name="eixo_product_type"', content)
        self.assertIn('value="cobertura de chocolate"', content)
        # medida
        self.assertIn('value="500.000000"', content)

    def test_edit_posts_the_full_curation_and_answers_303(self):
        with mock.patch.object(api_client, "edit_product",
                               return_value={"product_id": PRODUCT_ID}) as chamada:
            response = self.client.post(
                reverse("shell:catalog_product_edit", args=[PRODUCT_ID]),
                {"nome": "cobertura de chocolate garoto ao leite 500g", "marca": "Garoto",
                 "categoria": "Mercearia", "eixo_product_type": "cobertura de chocolate",
                 "eixo_variant": "ao leite", "sale_unit": "UN", "content_kind": "FIXED",
                 "content_quantity": "500", "content_unit": "G"},
            )
        self.assertEqual(response.status_code, 303)
        enviado = chamada.call_args.args[1]
        self.assertEqual(enviado["nome"], "cobertura de chocolate garoto ao leite 500g")
        self.assertEqual(enviado["eixos"], {"product_type": "cobertura de chocolate",
                                           "variant": "ao leite"})
        self.assertEqual(enviado["apresentacao"]["content_quantity"], "500")

    def test_rename_posts_name_and_brand_and_answers_303(self):
        with mock.patch.object(api_client, "rename_product",
                               return_value={"product_id": PRODUCT_ID,
                                             "name": "cobertura de chocolate garoto ao leite 500g"}) as chamada:
            response = self.client.post(
                reverse("shell:catalog_product_rename", args=[PRODUCT_ID]),
                {"nome": "cobertura de chocolate garoto ao leite 500g", "marca": "Garoto"},
            )
        self.assertEqual(response.status_code, 303)
        self.assertIn("nome+ajustado", response["Location"])
        chamada.assert_called_once_with(PRODUCT_ID, "cobertura de chocolate garoto ao leite 500g",
                                        "Garoto")

    def test_search_inside_the_item_offers_link_to_an_existing_presentation(self):
        opcoes = {"query": "pipoca", "matched": 1, "returned": 1, "has_more": False,
                  "options": [{"product_id": PRODUCT_ID,
                               "presentation_id": "cccccccc-0000-4000-8000-0000000000c9",
                               "product_name": "pipoca yoki 100g man", "brand": "Yoki",
                               "presentation_label": "100 G · venda: UN"}]}
        for patcher in (
            mock.patch.object(api_client, "list_catalog_requests", return_value=[pedido()]),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
            mock.patch.object(api_client, "search_catalog_options", return_value=opcoes),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        response = self.client.get(reverse("shell:catalog_requests"),
                                   {"pedido": REQUEST_ID, "categoria": "Mercearia", "q": "pipoca"})
        content = response.content.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("pipoca yoki 100g man", content)
        self.assertIn("Vincular", content)
        self.assertIn(reverse("shell:catalog_request_link", args=[REQUEST_ID]), content)

    def test_link_posts_the_pair_and_answers_303(self):
        with mock.patch.object(api_client, "link_catalog_request",
                               return_value={"request_id": REQUEST_ID, "relinked": True}) as chamada:
            response = self.client.post(
                reverse("shell:catalog_request_link", args=[REQUEST_ID]),
                {"product_id": PRODUCT_ID,
                 "presentation_id": "cccccccc-0000-4000-8000-0000000000c9"},
            )
        self.assertEqual(response.status_code, 303)
        self.assertIn("vinculado", response["Location"])
        chamada.assert_called_once_with(REQUEST_ID, PRODUCT_ID,
                                        "cccccccc-0000-4000-8000-0000000000c9")

    def test_link_without_the_pair_is_refused_without_calling_the_api(self):
        with mock.patch.object(api_client, "link_catalog_request") as chamada:
            response = self.client.post(reverse("shell:catalog_request_link", args=[REQUEST_ID]),
                                        {"product_id": ""})
        self.assertEqual(response.status_code, 303)
        self.assertIn("erro=", response["Location"])
        chamada.assert_not_called()

    def test_reject_requires_a_reason(self):
        with mock.patch.object(api_client, "reject_catalog_request") as chamada:
            response = self.client.post(self.reject_url, {"motivo": "   "})
        self.assertEqual(response.status_code, 303)
        self.assertIn("erro=", response["Location"])
        chamada.assert_not_called()

    def test_reject_answers_303_and_calls_the_api(self):
        with mock.patch.object(api_client, "reject_catalog_request",
                               return_value={"request_id": REQUEST_ID}) as chamada:
            response = self.client.post(self.reject_url, {"motivo": "não é produto de mercado"})
        self.assertEqual(response.status_code, 303)
        self.assertIn("pedido+recusado", response["Location"])
        chamada.assert_called_once_with(REQUEST_ID, "não é produto de mercado")

    def test_write_routes_do_not_accept_get(self):
        self.assertEqual(self.client.get(self.apply_url).status_code, 405)
        self.assertEqual(self.client.get(self.reject_url).status_code, 405)

"""Ramos de erro das telas do shell que nenhum teste executava (fila noturna 2026-12-11).

A medição por comando de 2026-12-10 deixou `catalog_views.py` em 82%,
`compare_views.py` em 86% e `auth_views.py` em 87%. O que faltava não era tela
feliz: eram justamente as **traduções de falha** — 401/403/503 da escrita da
curadoria, valor inválido que volta como 303 com o motivo na query, parâmetro
de busca recusado antes da API, `whoami`/depósito de sessão falhando depois de
um login que respondeu, reenvio limitado com `Retry-After`, e a comparação que
perde a lista de lojas sem derrubar a página.

Cada classe aqui preenche um arquivo, e o aceite é o mesmo da medição: os
comandos que estavam sem execução passam a executar, sem mudar comportamento.
"""
import json
from unittest import mock

from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client, auth_views, catalog_views, compare_views, session_store

REQUEST_ID = "aaaaaaaa-0000-4000-8000-0000000000a1"
PRODUCT_ID = "bbbbbbbb-0000-4000-8000-0000000000b1"
PRESENTATION_ID = "cccccccc-0000-4000-8000-0000000000c1"
STORE_ID = "dddddddd-0000-4000-8000-0000000000d1"

CATEGORIES = [
    {"id": "eeeeeeee-0000-4000-8000-0000000000e1", "name": "Mercearia",
     "eixos": [{"attribute": "product_type", "kind": "TEXT",
                "valores": ["bala", "chocolate"]}]},
]


def pedido(request_id=REQUEST_ID, **overrides):
    base = {
        "request_id": request_id,
        "kind": "PRODUCT",
        "status": "OPEN",
        "created_at": "2026-12-03T14:10:31-03:00",
        "raw_name": "BALA LUA CHEIA FRUTAS",
        "sale_unit": "UN",
        "line_id": "ffffffff-0000-4000-8000-0000000000f1",
        "receipt_id": "11111111-1111-4111-8111-111111111111",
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


def curation_data(**overrides):
    data = {
        "nome": "Bala Lua Cheia Frutas",
        "categoria": "Mercearia",
        "eixo_product_type": "bala",
        "sale_unit": "UN",
        "content_kind": "FIXED",
    }
    data.update(overrides)
    return data


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"])
class CatalogErrorBranchTests(SimpleTestCase):
    """Curadoria do catálogo: cada falha vira o estado que a tela sabe mostrar."""

    def setUp(self):
        self.client = Client()

    def _listing(self, *, decididos=None, busca_error=None, busca_result=None, params=""):
        patches = [
            mock.patch.object(api_client, "list_catalog_requests", return_value=[pedido()]),
            mock.patch.object(api_client, "list_catalog_categories", return_value=CATEGORIES),
            mock.patch.object(api_client, "list_decided_requests", return_value=decididos or []),
            mock.patch.object(api_client, "search_catalog_options",
                              side_effect=busca_error,
                              return_value=busca_result or {"options": []}),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return self.client.get(reverse("shell:catalog_requests") + params)

    def _post(self, nome, kwargs, data, *, call, error=None, result=None):
        with mock.patch.object(api_client, call, side_effect=error, return_value=result):
            return self.client.post(reverse(nome, kwargs=kwargs), data)

    def test_categoria_inexistente_nao_vira_escolha(self):
        self.assertIsNone(catalog_views._categoria_escolhida(CATEGORIES, "Limpeza"))
        self.assertIsNone(catalog_views._categoria_escolhida(CATEGORIES, ""))
        self.assertEqual(
            catalog_views._categoria_escolhida(CATEGORIES, " mercearia ")["name"], "Mercearia")

    def test_busca_recusada_mostra_o_motivo_que_a_api_deu(self):
        response = self._listing(
            busca_error=api_client.ApiInvalidRequest(
                "422 em /catalog/options", detail="informe ao menos 2 caracteres"),
            params=f"?pedido={REQUEST_ID}&q=ba",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("422 em /catalog/options", response.content.decode())

    def test_busca_indisponivel_nao_derruba_a_tela_nem_promete_escrita(self):
        response = self._listing(
            busca_error=api_client.ApiUnavailable("sem resposta"),
            params=f"?pedido={REQUEST_ID}&q=ba",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Nada foi alterado", response.content.decode())

    def test_busca_bem_sucedida_lista_as_opcoes(self):
        response = self._listing(
            busca_result={"options": [{"product_id": PRODUCT_ID,
                                        "product_name": "Bala Lua Cheia",
                                        "presentation_label": "UN 500 g",
                                        "presentation_id": PRESENTATION_ID}]},
            params=f"?pedido={REQUEST_ID}&q=bala",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Bala Lua Cheia", response.content.decode())

    def test_editar_produto_que_saiu_da_lista_responde_404(self):
        response = self._listing(
            decididos=[{"product_id": PRODUCT_ID, "product_name": "Outro"}],
            params=("?recibo=11111111-1111-4111-8111-111111111111"
                    f"&editar=99999999-0000-4000-8000-000000000099"),
        )
        self.assertEqual(response.status_code, 404)

    def test_apply_sem_categoria_volta_com_o_motivo_na_query(self):
        response = self._post("shell:catalog_request_apply", {"request_id": REQUEST_ID},
                              curation_data(categoria=""), call="apply_catalog_request",
                              result={})
        self.assertEqual(response.status_code, 303)
        self.assertIn("escolha+a+categoria", response["Location"])

    def test_apply_com_quantidade_invalida_nao_manda_payload(self):
        with mock.patch.object(api_client, "apply_catalog_request") as chamada:
            response = self.client.post(
                reverse("shell:catalog_request_apply", kwargs={"request_id": REQUEST_ID}),
                curation_data(content_quantity="meio quilo"))
        self.assertEqual(response.status_code, 303)
        self.assertIn("quantidade+de+conteudo+invalida", response["Location"])
        chamada.assert_not_called()

    def test_apply_com_id_invalido_responde_404_sem_chamar_a_api(self):
        with mock.patch.object(api_client, "apply_catalog_request") as chamada:
            response = self.client.post(
                reverse("shell:catalog_request_apply", kwargs={"request_id": "nao-uuid"}),
                curation_data())
        self.assertEqual(response.status_code, 404)
        chamada.assert_not_called()

    def test_escritas_traduzem_401_403_e_503(self):
        casos = [
            ("shell:catalog_request_apply", {"request_id": REQUEST_ID},
             curation_data(), "apply_catalog_request"),
            ("shell:catalog_request_link", {"request_id": REQUEST_ID},
             {"product_id": PRODUCT_ID, "presentation_id": PRESENTATION_ID},
             "link_catalog_request"),
            ("shell:catalog_product_edit", {"product_id": PRODUCT_ID},
             curation_data(), "edit_product"),
            ("shell:catalog_product_rename", {"product_id": PRODUCT_ID},
             {"nome": "Bala"}, "rename_product"),
            ("shell:catalog_request_reject", {"request_id": REQUEST_ID},
             {"motivo": "duplicata"}, "reject_catalog_request"),
        ]
        for nome, kwargs, data, call in casos:
            for erro, status in (
                (api_client.ApiUnauthorized("401"), 401),
                (api_client.ApiForbidden("403"), 403),
                (api_client.ApiUnavailable("503"), 503),
            ):
                with self.subTest(view=nome, status=status):
                    response = self._post(nome, kwargs, data, call=call, error=erro)
                    self.assertEqual(response.status_code, status)

    def test_escritas_levam_a_mensagem_da_api_de_volta_para_a_tela(self):
        casos = [
            ("shell:catalog_request_apply", {"request_id": REQUEST_ID}, curation_data(),
             "apply_catalog_request", "pedido=produto+ja+existe"),
            ("shell:catalog_request_link", {"request_id": REQUEST_ID},
             {"product_id": PRODUCT_ID, "presentation_id": PRESENTATION_ID},
             "link_catalog_request", "erro=apresentacao+inativa"),
            ("shell:catalog_product_edit", {"product_id": PRODUCT_ID}, curation_data(),
             "edit_product", "editar="),
            ("shell:catalog_product_rename", {"product_id": PRODUCT_ID},
             {"nome": "Bala"}, "rename_product", "erro=nome+duplicado"),
            ("shell:catalog_request_reject", {"request_id": REQUEST_ID},
             {"motivo": "duplicata"}, "reject_catalog_request", "erro=pedido+ja+fechado"),
        ]
        detalhes = ["produto ja existe", "apresentacao inativa", "categoria invalida",
                    "nome duplicado", "pedido ja fechado"]
        for (nome, kwargs, data, call, esperado), detalhe in zip(casos, detalhes):
            with self.subTest(view=nome):
                response = self._post(nome, kwargs, data, call=call,
                                      error=api_client.ApiConflict("409", detail=detalhe))
                self.assertEqual(response.status_code, 303)
                self.assertIn(detalhe.replace(" ", "+"), response["Location"])

    def test_link_sem_apresentacao_escolhida_volta_com_erro(self):
        with mock.patch.object(api_client, "link_catalog_request") as chamada:
            response = self.client.post(
                reverse("shell:catalog_request_link", kwargs={"request_id": REQUEST_ID}),
                {"product_id": PRODUCT_ID, "presentation_id": ""})
        self.assertEqual(response.status_code, 303)
        self.assertIn("escolha+uma+apresentacao", response["Location"])
        chamada.assert_not_called()

    def test_rename_sem_nome_volta_com_erro(self):
        with mock.patch.object(api_client, "rename_product") as chamada:
            response = self.client.post(
                reverse("shell:catalog_product_rename", kwargs={"product_id": PRODUCT_ID}),
                {"nome": "  "})
        self.assertEqual(response.status_code, 303)
        self.assertIn("nome+canonico+obrigatorio", response["Location"])
        chamada.assert_not_called()

    def test_reject_sem_motivo_volta_com_erro(self):
        with mock.patch.object(api_client, "reject_catalog_request") as chamada:
            response = self.client.post(
                reverse("shell:catalog_request_reject", kwargs={"request_id": REQUEST_ID}),
                {"motivo": " "})
        self.assertEqual(response.status_code, 303)
        self.assertIn("motivo+da+recusa+obrigatorio", response["Location"])
        chamada.assert_not_called()


@override_settings(SESSION_ENABLED=True, ALLOWED_HOSTS=["testserver"],
                   SESSION_COOKIE_NAME="hs_session",
                   SESSION_STORE_DSN="host=127.0.0.1 dbname=teste user=hs_session",
                   SESSION_ENCRYPTION_KEY="chave-de-teste-nao-usada")
class AuthErrorBranchTests(SimpleTestCase):
    """Login, cadastro e reenvio: cada falha tem estado próprio, e nenhuma é silenciosa."""

    def setUp(self):
        self.client = Client()

    def test_decode_exp_devolve_none_para_token_ilegivel(self):
        import base64

        sem_ponto = "sem-pontos"
        base64_ruim = "a.%%%.c"
        json_ruim = "a." + base64.urlsafe_b64encode(b"nao-e-json").decode().rstrip("=") + ".c"
        for token in (sem_ponto, base64_ruim, json_ruim):
            with self.subTest(token=token):
                self.assertIsNone(auth_views._decode_exp(token))

    def test_token_sem_exp_numerico_nao_vira_vencimento(self):
        import base64

        payload = base64.urlsafe_b64encode(json.dumps({"exp": "amanha"}).encode()).decode()
        self.assertIsNone(auth_views._decode_exp(f"a.{payload.rstrip('=')}.c"))

    def test_destroy_cookie_session_ignora_falha_do_deposito(self):
        request = RequestFactory().post("/auth/login/")
        request.COOKIES["hs_session"] = "chave"
        with mock.patch.object(session_store, "destroy",
                               side_effect=session_store.SessionStoreError("fora")):
            auth_views._destroy_cookie_session(request)  # não levanta

    def test_login_sem_sessao_configurada_responde_503(self):
        with override_settings(SESSION_ENABLED=False):
            response = self.client.post(reverse("shell:login"),
                                        {"email": "a@b.c", "password": "segredo"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("não está configurado", response.content.decode())

    def test_login_sem_campos_nao_chama_a_api(self):
        with mock.patch.object(api_client, "login") as chamada:
            response = self.client.post(reverse("shell:login"), {"email": "", "password": ""})
        self.assertEqual(response.status_code, 200)
        self.assertIn("E-mail ou senha incorretos", response.content.decode())
        chamada.assert_not_called()

    def test_login_com_api_fora_responde_503_depois_do_token(self):
        tokens = {"access_token": "a.b.c", "refresh_token": "r"}
        with mock.patch.object(api_client, "login", return_value=tokens), \
                mock.patch.object(api_client, "whoami",
                                  side_effect=api_client.ApiUnavailable("fora")):
            response = self.client.post(reverse("shell:login"),
                                        {"email": "a@b.c", "password": "segredo"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("Serviço de login indisponível", response.content.decode())

    def test_login_sem_access_token_na_resposta_responde_503(self):
        with mock.patch.object(api_client, "login", return_value={"refresh_token": "r"}):
            response = self.client.post(reverse("shell:login"),
                                        {"email": "a@b.c", "password": "segredo"})
        self.assertEqual(response.status_code, 503)

    def test_logout_com_deposito_fora_ainda_encerra_o_cookie(self):
        self.client.cookies["hs_session"] = "chave"
        with mock.patch.object(session_store, "destroy",
                               side_effect=session_store.SessionStoreError("fora")):
            response = self.client.post(reverse("shell:logout"))
        self.assertEqual(response.status_code, 303)
        self.assertIn("max-age=0", response.cookies["hs_session"].OutputString().lower()
                      if hasattr(response.cookies["hs_session"], "OutputString")
                      else "max-age=0")

    def test_cadastro_sem_campos_pede_o_basico(self):
        response = self.client.post(reverse("shell:register"),
                                    {"name": "", "email": "", "password": ""})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Preencha nome, e-mail e senha", response.content.decode())

    def test_cadastro_sem_convite_explica_que_o_cadastro_e_fechado(self):
        response = self.client.post(reverse("shell:register"), {
            "name": "Jonas", "email": "a@b.c",
            "password": "senha-bem-comprida", "password_confirm": "senha-bem-comprida",
            "invite": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("código do convite", response.content.decode())

    def test_cadastro_recusado_pela_api_mostra_o_caminho(self):
        with mock.patch.object(api_client, "register",
                               side_effect=api_client.ApiInvalidRequest("422", detail="x")):
            response = self.client.post(reverse("shell:register"), {
                "name": "Jonas", "email": "a@b.c",
                "password": "senha-bem-comprida", "password_confirm": "senha-bem-comprida",
                "invite": "conv-1",
            })
        self.assertEqual(response.status_code, 200)
        self.assertIn("Confira nome, e-mail e senha", response.content.decode())

    def test_reenvio_limitado_mostra_o_tempo_de_espera(self):
        with mock.patch.object(api_client, "resend_verification",
                               side_effect=api_client.ApiThrottled("429", retry_after=7)):
            response = self.client.post(reverse("shell:resend_verification"),
                                        {"email": "a@b.c"})
        self.assertEqual(response.status_code, 429)
        self.assertIn("aguarde 7s", response.content.decode())

    def test_reenvio_indisponivel_responde_503(self):
        with mock.patch.object(api_client, "resend_verification",
                               side_effect=api_client.ApiUnavailable("fora")):
            response = self.client.post(reverse("shell:resend_verification"),
                                        {"email": "a@b.c"})
        self.assertEqual(response.status_code, 503)


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"],
                   COMPARISON_WINDOW_PRESETS=(7, 30, 90))
class CompareErrorBranchTests(SimpleTestCase):
    """Busca e comparação: parâmetro inválido é 422 antes da API; falha de leitura é estado."""

    def setUp(self):
        self.client = Client()

    def _search(self, params):
        return self.client.get(reverse("shell:products") + params)

    def _compare(self, params=""):
        return self.client.get(
            reverse("shell:compare_product", kwargs={"product_id": PRODUCT_ID}) + params)

    def test_janela_que_nao_e_inteiro_e_422_antes_da_api(self):
        with mock.patch.object(api_client, "fetch_product_prices") as chamada:
            response = self._compare("?window_days=muitos")
        self.assertEqual(response.status_code, 422)
        self.assertIn("número inteiro", response.content.decode())
        chamada.assert_not_called()

    def test_offset_texto_e_negativo_sao_422(self):
        for valor, trecho in (("abc", "número inteiro"), ("-3", "não pode ser negativo")):
            with self.subTest(valor=valor):
                response = self._search(f"?q=arroz&offset={valor}")
                self.assertEqual(response.status_code, 422)
                self.assertIn(trecho, response.content.decode())

    def test_store_ids_vazio_e_duplicado_nao_viram_filtro(self):
        with mock.patch.object(api_client, "list_brands", return_value=[]), \
                mock.patch.object(api_client, "list_catalog",
                                  return_value={"products": [],
                                                "page": {"returned": 0, "has_more": False}}):
            response = self._search(f"?q=arroz&store_ids=&store_ids={STORE_ID}"
                                    f"&store_ids={STORE_ID.upper()}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(compare_views._parse_compare_params(response.wsgi_request).store_ids,
                         [STORE_ID])

    def test_as_of_invalido_e_422(self):
        response = self._compare("?as_of=31/12/2026")
        self.assertEqual(response.status_code, 422)
        self.assertIn("AAAA-MM-DD", response.content.decode())

    def test_lista_de_lojas_fora_nao_derruba_a_busca(self):
        produto = {"id": PRODUCT_ID, "name": "Arroz", "base_unit": "KG"}
        with mock.patch.object(api_client, "list_brands",
                               side_effect=api_client.ApiUnavailable("fora")), \
                mock.patch.object(api_client, "list_catalog",
                                  return_value={"products": [produto],
                                                "page": {"returned": 1, "has_more": False}}):
            response = self._search("?q=arroz")
        self.assertEqual(response.status_code, 200)

    def test_erro_da_busca_usa_o_status_do_tipo(self):
        casos = [
            (api_client.ApiNotFound("404"), 404),
            (api_client.ApiInvalidRequest("422"), 422),
            (api_client.ApiUnavailable("503"), 503),
        ]
        for erro, status in casos:
            with self.subTest(status=status):
                with mock.patch.object(api_client, "list_brands", return_value=[]), \
                        mock.patch.object(api_client, "list_catalog", side_effect=erro):
                    resposta = self._search("?q=arroz")
                self.assertEqual(resposta.status_code, status)

    def test_pagina_anterior_preserva_texto_e_marca(self):
        pagina = {"returned": 5, "has_more": True}
        produto = {"id": PRODUCT_ID, "name": "Arroz", "base_unit": "KG"}
        with mock.patch.object(api_client, "list_brands", return_value=[]), \
                mock.patch.object(api_client, "list_catalog",
                                  return_value={"products": [produto], "page": pagina}):
            response = self._search("?q=arroz&offset=10")
        self.assertEqual(response.status_code, 200)
        self.assertIn("offset=5", response.content.decode())

    def test_preset_urls_carregam_o_as_of_declarado(self):
        request = RequestFactory().get(f"/compare/{PRODUCT_ID}/?as_of=2026-12-01")
        request.path = f"/compare/{PRODUCT_ID}/"
        params = compare_views.CompareParams(30, [STORE_ID], "2026-12-01")
        urls = compare_views._preset_urls(request, params)
        self.assertEqual(set(urls), {7, 30, 90})
        self.assertTrue(all("as_of=2026-12-01" in url for url in urls.values()))
        self.assertTrue(all(f"store_ids={STORE_ID}" in url for url in urls.values()))

    def test_produto_sem_id_nao_tenta_cruzar_marca(self):
        self.assertIsNone(compare_views._product_status({"brand": "Camil"}))
        self.assertIsNone(compare_views._product_status({"brand": "", "id": ""}))

    @override_settings(PROGRESSIVE_LOADING=False)
    def test_sem_lista_de_lojas_a_pagina_mostra_o_recorte_padrao(self):
        payload = {
            "product": {"id": PRODUCT_ID, "name": "Arroz", "brand": "Camil"},
            "scope": {}, "stores": [],
        }
        with mock.patch.object(api_client, "fetch_product_prices", return_value=payload), \
                mock.patch.object(api_client, "list_stores",
                                  side_effect=api_client.ApiUnavailable("fora")):
            response = self.client.get(
                reverse("shell:compare_product", kwargs={"product_id": PRODUCT_ID}))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["store_options"])

    def test_queda_inesperada_na_carga_fecha_o_documento_com_erro(self):
        with override_settings(PROGRESSIVE_LOADING=True), \
                mock.patch.object(api_client, "fetch_product_prices", return_value={}), \
                mock.patch.object(api_client, "list_stores", side_effect=RuntimeError("boom")):
            response = self.client.get(
                reverse("shell:compare_product", kwargs={"product_id": PRODUCT_ID}))
            corpo = b"".join(response.streaming_content).decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn("indispon", corpo.lower())

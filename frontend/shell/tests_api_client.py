"""Cobertura do cliente da API do BFF e do depósito de sessão (fila noturna 2026-12-11).

A medição de 2026-12-10 (`medir_cobertura_shell.py`, método por comando com `ast`)
mostrou `api_client.py` em 33% (88/264 comandos) e `session_store.py` em 23%
(12/53): as telas tinham teste de sobra, mas o **caminho até a API** — URL, método,
corpo, credencial e a tradução de cada status HTTP em exceção tipada — só era
exercitado pelos dois ou três casos que alguma view usava.

O que este arquivo prova:

* toda função pública do cliente chama o **método e o caminho** que declara, com os
  parâmetros no formato que a API espera (`store_ids` repetido, filtro vazio
  omitido, `q` só com 2+ caracteres);
* a credencial: bearer da sessão vence o token de ambiente, preview usa o token de
  ambiente e produção sem sessão não manda credencial; `login`/`register`/`verify`
  nunca levam bearer;
* cada status HTTP vira a exceção certa (400/401/403/404/409/410/422/429/5xx),
  com `detail` preservado e `retry_after` lido do header;
* 401 em chamada de sessão pede reautenticação; 403 e 503 não;
* resposta que não é o tipo declarado vira `ApiUnavailable`, nunca `AttributeError`;
* o arquivo de export volta como `(bytes, content_type)`, não passa por JSON;
* o upload monta multipart com nome saneado e timeout próprio;
* o depósito de sessão: DSN ausente, validação de argumento, UUID canônico, linha
  vencida como `None`, `destroy` booleano, `purge_expired` inteiro e erro do driver
  sem vazar DSN.
"""
import io
import json
import urllib.error
import uuid
from email.message import Message
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import psycopg2
from django.test import SimpleTestCase, override_settings

from . import api_client, session_context, session_store

BASE = "http://api.interno:8000"
PRODUCT = "11111111-1111-4111-8111-111111111111"
STORE = "22222222-2222-4222-8222-222222222222"
STORES = [
    "33333333-3333-4333-8333-333333333333",
    "44444444-4444-4444-8444-444444444444",
]
RECEIPT = "55555555-5555-4555-8555-555555555555"
LINE = "66666666-6666-4666-8666-666666666666"
REQUEST = "77777777-7777-4777-8777-777777777777"
ALERT = "88888888-8888-4888-8888-888888888888"
FAMILY = "99999999-9999-4999-8999-999999999999"
USER = "aaaaaaaa-1111-4111-8111-111111111111"
ACCESS = "eyJhbG...este"

BASE_SETTINGS = dict(
    API_BASE_URL=BASE,
    API_TOKEN="token-de-ambiente",
    API_TIMEOUT_SECONDS=5,
    API_UPLOAD_TIMEOUT_SECONDS=30,
    DEBUG=False,
)


class FakeResponse:
    """Resposta HTTP mínima: `read()` do corpo e headers com `get`."""

    def __init__(self, raw: bytes = b"{}", headers: dict | None = None):
        self._raw = raw
        self.headers = {"Content-Type": "application/json"} if headers is None else headers
        self.status = 200

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def json_response(payload) -> FakeResponse:
    return FakeResponse(json.dumps(payload).encode("utf-8"))


def http_error(status: int, detail: str = "erro", headers: dict | None = None):
    message = Message()
    for name, value in (headers or {}).items():
        message[name] = value
    body = json.dumps({"detail": detail}).encode("utf-8")
    return urllib.error.HTTPError("http://api", status, "erro", message, io.BytesIO(body))


class Transport:
    """Substitui `urlopen`: grava a requisição e devolve/levanta o que foi pedido."""

    def __init__(self, respond=None, *, error: Exception | None = None):
        self.calls = []
        self._respond = respond if respond is not None else json_response({})
        self._error = error

    def __call__(self, request, timeout=None):
        self.calls.append({"request": request, "timeout": timeout})
        if self._error is not None:
            raise self._error
        return self._respond

    @property
    def request(self):
        return self.calls[0]["request"]

    @property
    def url(self) -> str:
        return self.calls[0]["request"].full_url

    @property
    def params(self) -> dict:
        return parse_qs(urlsplit(self.url).query)

    @property
    def body(self) -> object:
        raw = self.calls[0]["request"].data
        return json.loads(raw.decode("utf-8")) if raw else None

    @property
    def method(self) -> str:
        return self.calls[0]["request"].get_method()

    def header(self, name: str):
        """Busca o header sem diferenciar caixa: `Request.add_header` grava
        `X-forwarded-for` e `get_header` compara literal, não normalizado."""
        alvo = name.lower()
        for chave, valor in self.calls[0]["request"].header_items():
            if chave.lower() == alvo:
                return valor
        return None


class ClientTestCase(SimpleTestCase):
    def setUp(self):
        session_context.clear()
        self.addCleanup(session_context.clear)
        patcher = override_settings(**BASE_SETTINGS)
        patcher.enable()
        self.addCleanup(patcher.disable)

    def send(self, respond=None, *, error=None) -> Transport:
        transport = Transport(respond, error=error)
        patcher = mock.patch.object(api_client.urllib.request, "urlopen", transport)
        patcher.start()
        self.addCleanup(patcher.stop)
        return transport


# ── GETs: método, caminho e parâmetros declarados ───────────────────────────


class GetRoutingTests(ClientTestCase):
    """Uma linha por leitura: cada função pública tem de chamar o que declara."""

    def test_leitura_simples_por_caminho(self):
        casos = [
            ("list_brands", lambda: api_client.list_brands(), "/brands", []),
            ("list_stores", lambda: api_client.list_stores(), "/stores", []),
            ("list_categories", lambda: api_client.list_categories(), "/categories", []),
            ("fetch_coverage", lambda: api_client.fetch_coverage(), "/coverage", {}),
            (
                "list_staging_receipts",
                lambda: api_client.list_staging_receipts(),
                "/staging/receipts",
                [],
            ),
            (
                "list_catalog_categories",
                lambda: api_client.list_catalog_categories(),
                "/catalog/categories",
                [],
            ),
        ]
        for nome, chamada, caminho, payload in casos:
            with self.subTest(nome):
                transport = self.send(json_response(payload))
                chamada()
                self.assertEqual(transport.method, "GET")
                self.assertEqual(transport.url, f"{BASE}{caminho}")
                self.assertEqual(transport.params, {})

    def test_leituras_com_payload_por_id(self):
        casos = [
            (
                "fetch_store_detail",
                lambda: api_client.fetch_store_detail(STORE),
                f"/stores/{STORE}/products",
                {"limit": ["10"], "offset": ["0"]},
            ),
            (
                "fetch_product_prices",
                lambda: api_client.fetch_product_prices(PRODUCT, 30),
                f"/products/{PRODUCT}/prices",
                {"window_days": ["30"]},
            ),
            (
                "fetch_monthly_spend",
                lambda: api_client.fetch_monthly_spend(6),
                "/spending/monthly",
                {"months": ["6"]},
            ),
            (
                "fetch_price_movements",
                lambda: api_client.fetch_price_movements(30),
                "/price-movements",
                {"window_days": ["30"], "limit": ["50"]},
            ),
            (
                "fetch_price_alerts",
                lambda: api_client.fetch_price_alerts(7),
                "/price-alerts",
                {"limit": ["7"]},
            ),
            (
                "fetch_market_summary",
                lambda: api_client.fetch_market_summary(),
                "/market-summary",
                {"limit": ["50"]},
            ),
            (
                "fetch_family_alternatives",
                lambda: api_client.fetch_family_alternatives(FAMILY, window_days=30),
                f"/families/{FAMILY}/alternatives",
                {"window_days": ["30"]},
            ),
            (
                "fetch_receipt_lines",
                lambda: api_client.fetch_receipt_lines(RECEIPT),
                f"/staging/receipts/{RECEIPT}/lines",
                {},
            ),
            (
                "fetch_consolidation_preview",
                lambda: api_client.fetch_consolidation_preview(RECEIPT),
                f"/staging/receipts/{RECEIPT}/consolidation",
                {},
            ),
            (
                "list_catalog_requests",
                lambda: api_client.list_catalog_requests(),
                "/catalog/requests",
                {"status": ["OPEN"]},
            ),
            (
                "list_decided_requests",
                lambda: api_client.list_decided_requests(RECEIPT),
                "/catalog/requests/decided",
                {"receipt_id": [RECEIPT]},
            ),
        ]
        lista_por_id = {"list_catalog_requests", "list_decided_requests"}
        for nome, chamada, caminho, esperado in casos:
            with self.subTest(nome):
                payload = [] if nome in lista_por_id else {}
                transport = self.send(json_response(payload))
                chamada()
                self.assertEqual(transport.method, "GET")
                self.assertEqual(transport.url.split("?")[0], f"{BASE}{caminho}")
                self.assertEqual(transport.params, esperado)

    def test_list_catalog_monta_filtros_e_omite_vazios(self):
        transport = self.send(json_response({"page": {}, "products": []}))
        api_client.list_catalog(q="  arroz  ", brand="  ", brand_status=None, limit=20, offset=40)
        self.assertEqual(transport.params, {"limit": ["20"], "offset": ["40"], "q": ["arroz"]})

        transport = self.send(json_response({"page": {}, "products": []}))
        api_client.list_catalog(brand="Camil", brand_status="CONFIRMED")
        self.assertEqual(transport.params, {"limit": ["50"], "offset": ["0"],
                                           "brand": ["Camil"], "brand_status": ["CONFIRMED"]})

    def test_store_detail_filtra_so_a_lista(self):
        transport = self.send(json_response({}))
        api_client.fetch_store_detail(STORE, q="leite", category_id="cat-1", limit=5, offset=10)
        self.assertEqual(
            transport.params,
            {"limit": ["5"], "offset": ["10"], "q": ["leite"], "category_id": ["cat-1"]},
        )

    def test_product_prices_repetepar_por_loja(self):
        transport = self.send(json_response({}))
        api_client.fetch_product_prices(PRODUCT, 90, STORES, as_of="2026-12-01")
        self.assertEqual(transport.params["store_ids"], STORES)
        self.assertEqual(transport.params["as_of"], ["2026-12-01"])
        self.assertEqual(transport.params["window_days"], ["90"])

    def test_dashboard_nao_herda_janela_entre_blocos(self):
        transport = self.send(json_response({}))
        api_client.fetch_monthly_spend(3, end_month="2026-09")
        self.assertEqual(transport.params, {"months": ["3"], "end_month": ["2026-09"]})

        transport = self.send(json_response({}))
        api_client.fetch_price_movements(7, limit=10)
        self.assertEqual(transport.params, {"window_days": ["7"], "limit": ["10"]})

    def test_family_alternatives_aceita_as_of(self):
        transport = self.send(json_response({}))
        api_client.fetch_family_alternatives(FAMILY, window_days=15, as_of="2026-11-30")
        self.assertEqual(transport.params, {"window_days": ["15"], "as_of": ["2026-11-30"]})

    def test_search_catalog_options_exige_dois_caracteres(self):
        transport = self.send(json_response({"options": []}))
        with self.assertRaises(api_client.ApiInvalidRequest):
            api_client.search_catalog_options(" a ")
        self.assertEqual(transport.calls, [])

        api_client.search_catalog_options("  arroz  ", limit=5)
        self.assertEqual(transport.params, {"q": ["arroz"], "limit": ["5"]})

    def test_search_catalog_options_recusa_resposta_inesperada(self):
        self.send(json_response(["nao", "e", "dict"]))
        with self.assertRaises(api_client.ApiUnavailable):
            api_client.search_catalog_options("arroz")

    def test_whoami_devolve_o_titular_confirmado(self):
        transport = self.send(json_response([{"id": USER}]))
        self.assertEqual(api_client.whoami(ACCESS), USER)
        self.assertEqual(transport.method, "GET")
        self.assertEqual(transport.url, f"{BASE}/users")
        self.assertEqual(transport.header("Authorization"), f"Bearer {ACCESS}")

    def test_whoami_recusa_lista_vazia_ou_sem_id(self):
        for payload in ([], [{}], ["nao-e-dict"], [{"id": ""}]):
            with self.subTest(payload=payload):
                self.send(json_response(payload))
                with self.assertRaises(api_client.ApiUnavailable):
                    api_client.whoami(ACCESS)

    def test_listas_devolvem_lista_vazia_quando_api_manda_outro_tipo(self):
        for chamada in (
            api_client.list_brands,
            api_client.list_stores,
            api_client.list_categories,
            api_client.list_staging_receipts,
        ):
            with self.subTest(chamada.__name__):
                self.send(json_response({"nao": "lista"}))
                self.assertEqual(chamada(), [])

        for chamada in (
            api_client.list_catalog_categories,
            lambda: api_client.list_catalog_requests(),
            lambda: api_client.list_decided_requests(RECEIPT),
        ):
            with self.subTest("admin"):
                self.send(json_response({"nao": "lista"}))
                with self.assertRaises(api_client.ApiUnavailable):
                    chamada()


# ── Escritas: método, caminho e corpo exato ─────────────────────────────────


class WriteRoutingTests(ClientTestCase):
    def test_escritas_sem_corpo(self):
        casos = [
            ("mark_price_alert_read", lambda: api_client.mark_price_alert_read(ALERT),
             f"/price-alerts/{ALERT}/read"),
            ("reopen_line", lambda: api_client.reopen_line(RECEIPT, LINE),
             f"/staging/receipts/{RECEIPT}/lines/{LINE}/reopen"),
            ("consolidate_receipt", lambda: api_client.consolidate_receipt(RECEIPT),
             f"/staging/receipts/{RECEIPT}/consolidate"),
        ]
        for nome, chamada, caminho in casos:
            with self.subTest(nome):
                transport = self.send(json_response({}))
                chamada()
                self.assertEqual(transport.method, "POST")
                self.assertEqual(transport.url, f"{BASE}{caminho}")
                self.assertIsNone(transport.body)

    def test_decide_line_manda_a_decisao_pronta(self):
        decision = {"decision": "CONFIRMED", "product_id": PRODUCT,
                    "presentation_id": "pres-1"}
        transport = self.send(json_response({}))
        api_client.decide_line(RECEIPT, LINE, decision)
        self.assertEqual(transport.method, "PATCH")
        self.assertEqual(transport.url.split("?")[0],
                         f"{BASE}/staging/receipts/{RECEIPT}/lines/{LINE}")
        self.assertEqual(transport.body, decision)
        self.assertEqual(transport.header("Content-type"), "application/json")

    def test_curadoria_manda_o_corpo_que_recebeu(self):
        curation = {"nome": "Arroz 5kg", "categoria_id": "cat-1"}
        casos = [
            ("apply", lambda: api_client.apply_catalog_request(REQUEST, curation),
             f"/catalog/requests/{REQUEST}/apply", curation),
            ("edit", lambda: api_client.edit_product(PRODUCT, curation),
             f"/products/{PRODUCT}/edit", curation),
            ("rename", lambda: api_client.rename_product(PRODUCT, "Arroz 5kg", None),
             f"/products/{PRODUCT}/curation", {"nome": "Arroz 5kg", "marca": None}),
            ("link", lambda: api_client.link_catalog_request(REQUEST, PRODUCT, "pres-1"),
             f"/catalog/requests/{REQUEST}/link",
             {"product_id": PRODUCT, "presentation_id": "pres-1"}),
            ("reject", lambda: api_client.reject_catalog_request(REQUEST, "duplicata"),
             f"/catalog/requests/{REQUEST}/reject", {"note": "duplicata"}),
        ]
        for nome, chamada, caminho, corpo in casos:
            with self.subTest(nome):
                transport = self.send(json_response({}))
                chamada()
                self.assertEqual(transport.method, "POST")
                self.assertEqual(transport.url, f"{BASE}{caminho}")
                self.assertEqual(transport.body, corpo)

    def test_login_nao_leva_bearer_e_manda_credencial_no_corpo(self):
        transport = self.send(json_response({"access_token": ACCESS}))
        api_client.login(email="a@b.c", password="segredo", client_ip="203.0.113.9")
        self.assertEqual(transport.method, "POST")
        self.assertEqual(transport.url, f"{BASE}/login")
        self.assertEqual(transport.body, {"email": "a@b.c", "password": "segredo"})
        self.assertIsNone(transport.header("Authorization"))
        self.assertEqual(transport.header("X-Forwarded-For"), "203.0.113.9")

    def test_register_inclui_convite_quando_existe(self):
        transport = self.send(json_response({"status": "pending"}))
        api_client.register(name="Jonas", email="a@b.c", password="p", invite="conv-1")
        self.assertEqual(transport.body, {"name": "Jonas", "email": "a@b.c",
                                          "password": "p", "invite": "conv-1"})

        transport = self.send(json_response({"status": "pending"}))
        api_client.register(name="Jonas", email="a@b.c", password="p")
        self.assertNotIn("invite", transport.body)

    def test_resend_e_verify_nao_levam_bearer(self):
        transport = self.send(json_response({"status": "ok"}))
        api_client.resend_verification(email="a@b.c", client_ip="198.51.100.4")
        self.assertEqual(transport.url, f"{BASE}/register/resend")
        self.assertEqual(transport.body, {"email": "a@b.c"})
        self.assertIsNone(transport.header("Authorization"))
        self.assertEqual(transport.header("X-Forwarded-For"), "198.51.100.4")

        transport = self.send(json_response({"status": "ok"}))
        api_client.verify_email(token="tok")
        self.assertEqual(transport.url, f"{BASE}/verify-email")
        self.assertEqual(transport.body, {"token": "tok"})
        self.assertIsNone(transport.header("Authorization"))

    def test_upload_monta_multipart_com_nome_saneado(self):
        transport = self.send(json_response({"receipt_id": RECEIPT}))
        with mock.patch.object(api_client.uuid, "uuid4",
                               return_value=uuid.UUID("12345678123456781234567812345678")):
            api_client.upload_receipt(filename='no"ta\r\n.pdf', content=b"%PDF-1.4")
        self.assertEqual(transport.method, "POST")
        self.assertEqual(transport.url, f"{BASE}/receipts")
        self.assertEqual(
            transport.header("Content-type"),
            "multipart/form-data; boundary=12345678123456781234567812345678",
        )
        body = transport.calls[0]["request"].data
        self.assertIn(b'name="file"; filename="nota.pdf"', body)
        self.assertIn(b"Content-Type: application/pdf", body)
        self.assertIn(b"%PDF-1.4", body)
        self.assertTrue(body.endswith(b"--12345678123456781234567812345678--\r\n"))
        self.assertEqual(transport.calls[0]["timeout"], 30)

    def test_upload_usa_nome_padrao_sem_arquivo(self):
        transport = self.send(json_response({}))
        api_client.upload_receipt(filename="", content=b"x")
        self.assertIn(b'filename="nota.pdf"', transport.calls[0]["request"].data)

    def test_timeout_padrao_vem_da_configuracao(self):
        transport = self.send(json_response([]))
        api_client.list_brands()
        self.assertEqual(transport.calls[0]["timeout"], 5)

    def test_respostas_de_tipo_errado_viram_indisponibilidade(self):
        chamadas = [
            lambda: api_client.list_catalog(),
            lambda: api_client.fetch_store_detail(STORE),
            lambda: api_client.fetch_product_prices(PRODUCT, 30),
            lambda: api_client.fetch_monthly_spend(3),
            lambda: api_client.fetch_price_movements(30),
            lambda: api_client.fetch_price_alerts(),
            lambda: api_client.mark_price_alert_read(ALERT),
            lambda: api_client.fetch_market_summary(),
            lambda: api_client.fetch_coverage(),
            lambda: api_client.fetch_family_alternatives(FAMILY, window_days=30),
            lambda: api_client.fetch_receipt_lines(RECEIPT),
            lambda: api_client.fetch_consolidation_preview(RECEIPT),
            lambda: api_client.decide_line(RECEIPT, LINE, {"decision": "REJECTED"}),
            lambda: api_client.reopen_line(RECEIPT, LINE),
            lambda: api_client.consolidate_receipt(RECEIPT),
            lambda: api_client.login(email="a@b.c", password="p"),
            lambda: api_client.register(name="n", email="a@b.c", password="p"),
            lambda: api_client.resend_verification(email="a@b.c"),
            lambda: api_client.verify_email(token="t"),
            lambda: api_client.upload_receipt(filename="n.pdf", content=b"x"),
            lambda: api_client.apply_catalog_request(REQUEST, {}),
            lambda: api_client.edit_product(PRODUCT, {}),
            lambda: api_client.rename_product(PRODUCT, "n", None),
            lambda: api_client.link_catalog_request(REQUEST, PRODUCT, "p"),
            lambda: api_client.reject_catalog_request(REQUEST, "n"),
        ]
        for chamada in chamadas:
            with self.subTest(chamada=chamada):
                self.send(FakeResponse(b'"texto"'))
                with self.assertRaises(api_client.ApiUnavailable):
                    chamada()


# ── Credencial, headers e tradução de status ────────────────────────────────


class CredentialTests(ClientTestCase):
    def bind_session(self, token=ACCESS):
        from datetime import datetime, timedelta, timezone

        session_context.bind(session_context.BffSession(
            key="k", user_id=USER, token=token,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        ))

    def test_bearer_da_sessao_vence_o_de_ambiente(self):
        self.bind_session()
        transport = self.send(json_response([]))
        api_client.list_brands()
        self.assertEqual(transport.header("Authorization"), f"Bearer {ACCESS}")

    @override_settings(DEBUG=True)
    def test_preview_sem_sessao_usa_token_de_ambiente(self):
        transport = self.send(json_response([]))
        api_client.list_brands()
        self.assertEqual(transport.header("Authorization"), "Bearer token-de-ambiente")

    def test_producao_sem_sessao_nao_manda_credencial(self):
        transport = self.send(json_response([]))
        api_client.list_brands()
        self.assertIsNone(transport.header("Authorization"))

    def test_origem_so_vai_quando_e_ip_valido(self):
        transport = self.send(json_response({}))
        api_client.login(email="a@b.c", password="p", client_ip="203.0.113.9")
        self.assertEqual(transport.header("X-Forwarded-For"), "203.0.113.9")

        transport = self.send(json_response({}))
        api_client.login(email="a@b.c", password="p", client_ip="nao-e-ip")
        self.assertIsNone(transport.header("X-Forwarded-For"))

        transport = self.send(json_response({}))
        api_client.login(email="a@b.c", password="p")
        self.assertIsNone(transport.header("X-Forwarded-For"))

    def test_401_de_sessao_pede_reauth(self):
        self.bind_session()
        self.send(error=http_error(401))
        with self.assertRaises(api_client.ApiUnauthorized):
            api_client.list_brands()
        self.assertTrue(session_context.reauth_requested())

    def test_401_sem_sessao_nao_pede_reauth(self):
        self.send(error=http_error(401))
        with self.assertRaises(api_client.ApiUnauthorized):
            api_client.login(email="a@b.c", password="p")
        self.assertFalse(session_context.reauth_requested())

    def test_403_e_503_nao_encerram_a_sessao(self):
        for erro in (http_error(403), http_error(503), http_error(500)):
            with self.subTest(status=erro.code):
                session_context.clear()
                self.bind_session()
                self.send(error=erro)
                with self.assertRaises(api_client.ApiError):
                    api_client.list_brands()
                self.assertFalse(session_context.reauth_requested())


class ErrorTranslationTests(ClientTestCase):
    def assert_typed(self, status, exc_type, *, detail="motivo", path_call=None, headers=None,
                     retry_after=None):
        self.send(error=http_error(status, detail, headers))
        chamada = path_call or api_client.list_brands
        with self.assertRaises(exc_type) as ctx:
            chamada()
        self.assertEqual(ctx.exception.detail, detail)
        if retry_after is not None:
            self.assertEqual(ctx.exception.retry_after, retry_after)
        return ctx.exception

    def test_mapa_de_status(self):
        casos = [
            (400, api_client.ApiInvalidRequest),
            (401, api_client.ApiUnauthorized),
            (403, api_client.ApiForbidden),
            (404, api_client.ApiNotFound),
            (409, api_client.ApiConflict),
            (410, api_client.ApiExpiredLink),
            (422, api_client.ApiInvalidRequest),
            (429, api_client.ApiThrottled),
            (502, api_client.ApiUnavailable),
        ]
        for status, exc_type in casos:
            with self.subTest(status=status):
                erro = self.assert_typed(status, exc_type)
                self.assertIn(f"{status} em /brands", str(erro))
                self.assertIn("motivo", str(erro))

    def test_403_no_login_e_email_nao_confirmado(self):
        self.assert_typed(403, api_client.ApiEmailUnverified,
                          path_call=lambda: api_client.login(email="a@b.c", password="p"))

    def test_429_le_retry_after_do_header(self):
        self.assert_typed(429, api_client.ApiThrottled, headers={"Retry-After": "7"},
                          retry_after=7)

    def test_retry_after_invalido_fica_none(self):
        self.assert_typed(429, api_client.ApiThrottled, headers={"Retry-After": "logo"},
                          retry_after=None)

    def test_detail_nao_texto_nao_entra_na_mensagem_mas_e_preservado(self):
        message = Message()
        body = json.dumps({"detail": {"message": "bloqueada", "blockers": ["x"]}}).encode()
        erro = urllib.error.HTTPError("http://api", 409, "erro", message, io.BytesIO(body))
        self.send(error=erro)
        with self.assertRaises(api_client.ApiConflict) as ctx:
            api_client.consolidate_receipt(RECEIPT)
        self.assertEqual(ctx.exception.detail, {"message": "bloqueada", "blockers": ["x"]})
        self.assertNotIn("bloqueada", str(ctx.exception))

    def test_corpo_de_erro_nao_json_nao_derruba_a_traducao(self):
        message = Message()
        erro = urllib.error.HTTPError("http://api", 409, "erro", message, io.BytesIO(b"<html>"))
        self.send(error=erro)
        with self.assertRaises(api_client.ApiConflict) as ctx:
            api_client.list_brands()
        self.assertIsNone(ctx.exception.detail)

    def test_falha_de_rede_e_timeout_viram_indisponibilidade(self):
        for erro in (urllib.error.URLError("recusou"), TimeoutError(), OSError("caiu")):
            with self.subTest(erro=type(erro).__name__):
                self.send(error=erro)
                with self.assertRaises(api_client.ApiUnavailable) as ctx:
                    api_client.list_brands()
                self.assertIn(type(erro).__name__, str(ctx.exception))

    def test_resposta_vazia_vira_dict_vazio(self):
        self.send(FakeResponse(b""))
        self.assertEqual(api_client.fetch_coverage(), {})

    def test_resposta_nao_json_em_200_vira_indisponibilidade(self):
        self.send(FakeResponse(b"<html>erro</html>"))
        with self.assertRaises(api_client.ApiUnavailable):
            api_client.fetch_coverage()


# ── Export: arquivo, não JSON ───────────────────────────────────────────────


class ExportPriceRefsTests(ClientTestCase):
    def test_export_devolve_bytes_e_content_type(self):
        transport = self.send(FakeResponse(b"ref_date,produto\n2026-12-01,Arroz\n",
                                           {"Content-Type": "text/csv; charset=utf-8"}))
        corpo, tipo = api_client.export_price_refs("csv", de="2026-11-01", ate="2026-12-01")
        self.assertIn(b"Arroz", corpo)
        self.assertEqual(tipo, "text/csv; charset=utf-8")
        self.assertEqual(transport.method, "GET")
        self.assertEqual(transport.url.split("?")[0], f"{BASE}/export/price-refs")
        self.assertEqual(transport.params, {"formato": ["csv"], "de": ["2026-11-01"],
                                           "ate": ["2026-12-01"]})
        self.assertEqual(transport.header("Accept"), "*/*")

    def test_export_sem_janela_nao_manda_datas(self):
        transport = self.send(FakeResponse(b"{}", {}))
        corpo, tipo = api_client.export_price_refs("json")
        self.assertEqual(corpo, b"{}")
        self.assertEqual(tipo, "application/octet-stream")
        self.assertEqual(transport.params, {"formato": ["json"]})

    def test_export_401_encerra_a_sessao(self):
        from datetime import datetime, timedelta, timezone

        session_context.bind(session_context.BffSession(
            key="k", user_id=USER, token=ACCESS,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        ))
        self.send(error=http_error(401))
        with self.assertRaises(api_client.ApiUnauthorized):
            api_client.export_price_refs()
        self.assertTrue(session_context.reauth_requested())

    def test_export_traduz_erro_e_falha_de_rede(self):
        self.send(error=http_error(409, "sem preco"))
        with self.assertRaises(api_client.ApiConflict) as ctx:
            api_client.export_price_refs()
        self.assertEqual(ctx.exception.detail, "sem preco")

        self.send(error=urllib.error.URLError("recusou"))
        with self.assertRaises(api_client.ApiUnavailable) as ctx:
            api_client.export_price_refs()
        self.assertIn("URLError", str(ctx.exception))

    def test_export_sem_sessao_em_producao_nao_manda_bearer(self):
        transport = self.send(FakeResponse(b"", {}))
        api_client.export_price_refs()
        self.assertIsNone(transport.header("Authorization"))


# ── Depósito de sessão ─────────────────────────────────────────────────────


class FakeCursor:
    def __init__(self, row=None, error: Exception | None = None):
        self.row = row
        self.error = error
        self.sql = None
        self.params = None

    def execute(self, sql, params=None):
        self.sql = sql
        self.params = params
        if self.error is not None:
            raise self.error

    def fetchone(self):
        return self.row

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConnection:
    def __init__(self, cursor: FakeCursor):
        self._cursor = cursor
        self.used = False

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class SessionStoreTests(SimpleTestCase):
    DSN = "host=127.0.0.1 port=5432 dbname=teste user=hs_session"

    def connect(self, row=None, *, error=None):
        cursor = FakeCursor(row, error)
        conn = FakeConnection(cursor)
        patcher = mock.patch.object(session_store.psycopg2, "connect", return_value=conn)
        patched = patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(cursor.__dict__.clear)
        return patched, cursor

    def connect_failing(self, error):
        patcher = mock.patch.object(session_store.psycopg2, "connect", side_effect=error)
        patcher.start()
        self.addCleanup(patcher.stop)

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_create_chama_a_funcao_com_uuid_canonico(self):
        from datetime import datetime, timezone

        connect, cursor = self.connect()
        expires = datetime(2026, 12, 11, 4, 0, tzinfo=timezone.utc)
        session_store.create("chave", USER.upper(), b"cifrado", expires)
        connect.assert_called_once_with(self.DSN, connect_timeout=3)
        self.assertEqual(cursor.sql, "SELECT sess.create(%s, %s, %s, %s)")
        self.assertEqual(cursor.params[0], "chave")
        self.assertEqual(cursor.params[1], USER)
        self.assertEqual(bytes(cursor.params[2].adapted), b"cifrado")
        self.assertEqual(cursor.params[3], expires)

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_create_recusa_sessao_incompleta_sem_conectar(self):
        connect, _ = self.connect()
        for chave, user, cipher in (("", USER, b"x"), ("k", "", b"x"), ("k", USER, b"")):
            with self.subTest(chave=chave, user=user):
                with self.assertRaises(session_store.SessionStoreError):
                    session_store.create(chave, user, cipher, None)
        connect.assert_not_called()

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_create_recusa_user_id_invalido(self):
        connect, _ = self.connect()
        with self.assertRaises(session_store.SessionStoreError):
            session_store.create("k", "nao-e-uuid", b"x", None)
        connect.assert_not_called()

    @override_settings(SESSION_STORE_DSN="")
    def test_dsn_ausente_nao_tenta_conectar(self):
        connect, _ = self.connect()
        with self.assertRaises(session_store.SessionStoreError) as ctx:
            session_store.resolve("k")
        self.assertIn("ausente", str(ctx.exception))
        connect.assert_not_called()

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_erro_do_driver_nao_vaza_dsn(self):
        for funcao, args in (
            (session_store.create, ("k", USER, b"x", None)),
            (session_store.resolve, ("k",)),
            (session_store.destroy, ("k",)),
            (session_store.purge_expired, ()),
        ):
            with self.subTest(funcao.__name__):
                self.connect_failing(psycopg2.OperationalError(
                    f"connection to server falhou {self.DSN}"))
                with self.assertRaises(session_store.SessionStoreError) as ctx:
                    funcao(*args)
                self.assertNotIn("host=", str(ctx.exception))
                self.assertIn("OperationalError", str(ctx.exception))

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_create_traduz_erro_de_execucao(self):
        self.connect(error=psycopg2.IntegrityError("pk duplicada"))
        with self.assertRaises(session_store.SessionStoreError) as ctx:
            session_store.create("k", USER, b"x", None)
        self.assertIn("IntegrityError", str(ctx.exception))

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_resolve_devolve_sessao_viva(self):
        from datetime import datetime, timezone

        expires = datetime(2026, 12, 11, 5, 0, tzinfo=timezone.utc)
        _, cursor = self.connect((USER, memoryview(b"cifrado"), expires))
        sessao = session_store.resolve("chave")
        self.assertIsInstance(sessao, session_store.StoredSession)
        self.assertEqual(sessao.user_id, USER)
        self.assertEqual(sessao.ciphertext, b"cifrado")
        self.assertEqual(sessao.expires_at, expires)
        self.assertEqual(cursor.sql, "SELECT user_id, token_ciphertext, expires_at "
                                     "FROM sess.resolve(%s)")
        self.assertEqual(cursor.params, ("chave",))

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_resolve_devolve_none_para_chave_vazia_ou_linha_ausente(self):
        connect, _ = self.connect(None)
        self.assertIsNone(session_store.resolve(""))
        connect.assert_not_called()
        self.assertIsNone(session_store.resolve("desconhecida"))

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_resolve_traduz_erro(self):
        self.connect(error=psycopg2.InterfaceError("fechou"))
        with self.assertRaises(session_store.SessionStoreError) as ctx:
            session_store.resolve("k")
        self.assertIn("InterfaceError", str(ctx.exception))

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_destroy_responde_booleano(self):
        _, cursor = self.connect((True,))
        self.assertTrue(session_store.destroy("k"))
        self.assertEqual(cursor.sql, "SELECT sess.destroy(%s)")

        _, cursor = self.connect((False,))
        self.assertFalse(session_store.destroy("k"))

        connect, _ = self.connect(None)
        self.assertFalse(session_store.destroy(""))
        connect.assert_not_called()

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_destroy_traduz_erro(self):
        self.connect(error=psycopg2.Error("falhou"))
        with self.assertRaises(session_store.SessionStoreError):
            session_store.destroy("k")

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_purge_expired_devolve_contagem(self):
        _, cursor = self.connect((5,))
        self.assertEqual(session_store.purge_expired(), 5)
        self.assertEqual(cursor.sql, "SELECT sess.purge_expired()")

        self.connect(None)
        self.assertEqual(session_store.purge_expired(), 0)

    @override_settings(SESSION_STORE_DSN=DSN)
    def test_purge_expired_traduz_erro(self):
        self.connect(error=psycopg2.Error("falhou"))
        with self.assertRaises(session_store.SessionStoreError):
            session_store.purge_expired()


class ErrorKindTests(SimpleTestCase):
    """`kind_for` centralizado em api_client (dívida de 2026-12-16)."""

    def test_kind_for_maps_client_errors_to_screen_states(self):
        self.assertEqual("unauthorized",
                         api_client.kind_for(api_client.ApiUnauthorized("x")))
        self.assertEqual("not_found",
                         api_client.kind_for(api_client.ApiNotFound("x")))
        self.assertEqual("invalid",
                         api_client.kind_for(api_client.ApiInvalidRequest("x")))
        self.assertEqual("unavailable",
                         api_client.kind_for(api_client.ApiUnavailable("x")))
        self.assertEqual("unavailable",
                         api_client.kind_for(api_client.ApiError("x")))

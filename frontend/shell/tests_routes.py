"""Tabela de rotas do BFF e guarda de sessão, pinadas (paralelo ao `tests/test_route_table.py` da API).

O defeito que este arquivo fecha é de método: as suítes do shell chamam a view
(`reverse(...)` + `self.client.get`) e as de autenticação usam o `Client`, mas
nenhuma conferia a **tabela** de `shell/urls.py`. Apagar uma `path(...)`, trocar
um nome ou publicar uma tela pessoal sem passar pela guarda de sessão do
`BffSessionMiddleware` deixava a suíte verde — o caso real já existe: o laço de
`ShellTests.test_all_screens_render...` itera `PLACEHOLDER_SCREENS`, que está
vazio desde que as quatro telas foram integradas, e passa sem executar uma
asserção sequer.

O que fica pinado aqui:

* os **25 padrões** de `shell/urls.py`, por (nome, padrão), sem sobra e sem falta;
* o vaivém `reverse` → `resolve` de cada um (nome único, aponta para si mesmo);
* a lista de **prefixos públicos** do middleware (`_PUBLIC_PREFIXES`) — acrescentar
  `/review/` ali tira a guarda de sessão de uma tela pessoal e reprova aqui;
* a guarda: com `SESSION_ENABLED=True`, toda rota privada sem cookie responde
  **303 para o login** com `next` relativo, e nenhuma rota pública cai no login;
* o método: rota de escrita é só `POST` (405 em `GET`), rota de leitura é só
  `GET`/`HEAD` (405 em `POST`) — foi assim que `export_prices` (arquivo do
  titular, sem decorator) foi pega aceitando `POST`;
* o CSRF: todo `POST` sem token responde 403 e nenhuma view é `csrf_exempt`;
* a ordem dos middlewares: `BffSessionMiddleware` antes de `CsrfViewMiddleware`,
  para a tela pessoal ser barrada antes de qualquer leitura da API.
"""
from urllib.parse import quote

from django.conf import settings
from django.test import Client, SimpleTestCase, override_settings
from django.urls import URLPattern, resolve, reverse

from . import urls as shell_urls
from .session_middleware import _PUBLIC_PREFIXES

SESSION_ON = dict(
    SESSION_ENABLED=True,
    SESSION_STORE_DSN="",
    SESSION_ENCRYPTION_KEY="chave-de-teste-nao-usada-sem-cookie",
    LOGIN_PATH="/auth/login/",
)

PRODUCT = "11111111-1111-4111-8111-111111111111"
RECEIPT = "22222222-2222-4222-8222-222222222222"
LINE = "33333333-3333-4333-8333-333333333333"
STORE = "44444444-4444-4444-8444-444444444444"
REQUEST = "55555555-5555-4555-8555-555555555555"
ALERT = "66666666-6666-4666-8666-666666666666"

# (nome, padrão, exemplo concreto, método)
# método: "safe" = GET/HEAD; "post" = só POST; "any" = GET e POST.
ROUTES = (
    ("login", "auth/login/", "/auth/login/", "any", "public"),
    ("logout", "auth/logout/", "/auth/logout/", "post", "public"),
    ("register", "auth/register/", "/auth/register/", "any", "public"),
    ("resend_verification", "auth/register/resend/", "/auth/register/resend/", "any", "public"),
    ("verify_email", "auth/verify/<str:token>/", "/auth/verify/tok/", "safe", "public"),
    ("dashboard", "", "/", "safe", "private"),
    ("alert_read", "alerts/<str:alert_id>/read/", f"/alerts/{ALERT}/read/", "post", "private"),
    ("export_prices", "export/prices/", "/export/prices/", "safe", "private"),
    ("products", "products/", "/products/", "safe", "private"),
    ("stores", "stores/", "/stores/", "safe", "private"),
    ("store_detail", "stores/<str:store_id>/", f"/stores/{STORE}/", "safe", "private"),
    ("catalog_requests", "catalog/requests/", "/catalog/requests/", "safe", "private"),
    ("catalog_request_apply", "catalog/requests/<str:request_id>/apply/",
     f"/catalog/requests/{REQUEST}/apply/", "post", "private"),
    ("catalog_request_reject", "catalog/requests/<str:request_id>/reject/",
     f"/catalog/requests/{REQUEST}/reject/", "post", "private"),
    ("catalog_request_link", "catalog/requests/<str:request_id>/link/",
     f"/catalog/requests/{REQUEST}/link/", "post", "private"),
    ("catalog_product_rename", "catalog/products/<str:product_id>/rename/",
     f"/catalog/products/{PRODUCT}/rename/", "post", "private"),
    ("catalog_product_edit", "catalog/products/<str:product_id>/edit/",
     f"/catalog/products/{PRODUCT}/edit/", "post", "private"),
    ("review", "review/", "/review/", "safe", "private"),
    ("upload", "review/upload/", "/review/upload/", "any", "private"),
    ("review_detail", "review/<str:receipt_id>/", f"/review/{RECEIPT}/", "safe", "private"),
    ("review_decide", "review/<str:receipt_id>/lines/<str:line_id>/decide/",
     f"/review/{RECEIPT}/lines/{LINE}/decide/", "post", "private"),
    ("review_reopen", "review/<str:receipt_id>/lines/<str:line_id>/reopen/",
     f"/review/{RECEIPT}/lines/{LINE}/reopen/", "post", "private"),
    ("review_consolidate", "review/<str:receipt_id>/consolidate/",
     f"/review/{RECEIPT}/consolidate/", "post", "private"),
    ("review_confirm_proposals", "review/<str:receipt_id>/confirm-proposals/",
     f"/review/{RECEIPT}/confirm-proposals/", "post", "private"),
    ("compare_search", "compare/", "/compare/", "safe", "private"),
    ("compare_product", "compare/<uuid:product_id>/", f"/compare/{PRODUCT}/", "safe", "private"),
)

# Argumentos de `reverse` por rota (as amostras acima são o resultado dele).
REVERSE_KWARGS = {
    "verify_email": {"token": "tok"},
    "store_detail": {"store_id": STORE},
    "alert_read": {"alert_id": ALERT},
    "catalog_request_apply": {"request_id": REQUEST},
    "catalog_request_reject": {"request_id": REQUEST},
    "catalog_request_link": {"request_id": REQUEST},
    "catalog_product_rename": {"product_id": PRODUCT},
    "catalog_product_edit": {"product_id": PRODUCT},
    "review_detail": {"receipt_id": RECEIPT},
    "review_decide": {"receipt_id": RECEIPT, "line_id": LINE},
    "review_reopen": {"receipt_id": RECEIPT, "line_id": LINE},
    "review_consolidate": {"receipt_id": RECEIPT},
    "review_confirm_proposals": {"receipt_id": RECEIPT},
    "compare_product": {"product_id": PRODUCT},
}

EXPECTED_PUBLIC_PREFIXES = (
    "/static/",
    "/auth/login/",
    "/auth/logout/",
    "/auth/register/",
    "/auth/verify/",
)


class RouteTableTests(SimpleTestCase):
    def test_url_table_is_pinned(self):
        """Sobra, falta ou renomeação de `path(...)` reprova aqui."""
        actual = {(p.name, str(p.pattern)) for p in shell_urls.urlpatterns}
        expected = {(name, pattern) for name, pattern, _, _, _ in ROUTES}
        self.assertEqual(actual - expected, set(), "rota nova sem revisão")
        self.assertEqual(expected - actual, set(), "rota removida ou renomeada")
        self.assertEqual(len(shell_urls.urlpatterns), len(ROUTES))

    def test_names_are_unique_and_patterns_are_url_patterns(self):
        names = [p.name for p in shell_urls.urlpatterns]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(isinstance(p, URLPattern) for p in shell_urls.urlpatterns))
        self.assertEqual(shell_urls.app_name, "shell")

    def test_every_route_reverses_and_resolves_to_itself(self):
        for name, _, sample, _, _ in ROUTES:
            with self.subTest(route=name):
                self.assertEqual(reverse(f"shell:{name}", kwargs=REVERSE_KWARGS.get(name, {})), sample)
                match = resolve(sample)
                self.assertEqual(match.view_name, f"shell:{name}")

    def test_public_prefixes_are_pinned(self):
        """Acrescentar uma tela pessoal à lista pública muda a guarda — e reprova."""
        self.assertEqual(_PUBLIC_PREFIXES, EXPECTED_PUBLIC_PREFIXES)

    def test_middleware_order_guards_before_csrf_and_common(self):
        order = list(settings.MIDDLEWARE)
        session_at = order.index("shell.session_middleware.BffSessionMiddleware")
        self.assertLess(session_at, order.index("django.middleware.common.CommonMiddleware"))
        self.assertLess(
            session_at, order.index("django.middleware.csrf.CsrfViewMiddleware")
        )


class SessionGuardTests(SimpleTestCase):
    @override_settings(**SESSION_ON)
    def test_private_routes_without_session_go_to_login_with_next(self):
        client = Client(raise_request_exception=False)
        for name, _, sample, _, visibility in ROUTES:
            if visibility != "private":
                continue
            with self.subTest(route=name):
                response = client.get(sample)
                self.assertEqual(response.status_code, 303)
                location = response["Location"]
                self.assertTrue(location.startswith("/auth/login/"), location)
                if sample == "/":
                    self.assertEqual(location, "/auth/login/")
                else:
                    self.assertEqual(location, f"/auth/login/?next={quote(sample, safe='/')}")

    @override_settings(**SESSION_ON)
    def test_private_post_without_session_is_not_executed(self):
        client = Client(raise_request_exception=False)
        for name, _, sample, method, visibility in ROUTES:
            if visibility != "private" or method != "post":
                continue
            with self.subTest(route=name):
                response = client.post(sample, {})
                self.assertEqual(response.status_code, 303)

    @override_settings(**SESSION_ON)
    def test_public_routes_do_not_bounce_to_login(self):
        client = Client(raise_request_exception=False)
        for name, _, sample, _, visibility in ROUTES:
            if visibility != "public":
                continue
            with self.subTest(route=name):
                response = client.get(sample)
                if response.status_code == 303:
                    self.assertFalse(
                        response["Location"].startswith("/auth/login/"),
                        "rota pública empurrada para o login",
                    )


class MethodGuardTests(SimpleTestCase):
    """Sem sessão (preview), o método é decidido pelo decorator da view."""

    @override_settings(SESSION_ENABLED=False)
    def test_post_only_routes_reject_get(self):
        client = Client()
        for name, _, sample, method, _ in ROUTES:
            if method != "post":
                continue
            with self.subTest(route=name):
                self.assertEqual(client.get(sample).status_code, 405)

    @override_settings(SESSION_ENABLED=False)
    def test_safe_routes_reject_post(self):
        client = Client()
        for name, _, sample, method, _ in ROUTES:
            if method != "safe":
                continue
            with self.subTest(route=name):
                self.assertEqual(client.post(sample, {}).status_code, 405)

    @override_settings(SESSION_ENABLED=False)
    def test_every_write_route_is_csrf_protected(self):
        client = Client(enforce_csrf_checks=True)
        for name, _, sample, method, _ in ROUTES:
            if method == "safe":
                continue
            with self.subTest(route=name):
                self.assertEqual(client.post(sample, {}).status_code, 403)

    def test_no_view_is_csrf_exempt(self):
        for pattern in shell_urls.urlpatterns:
            with self.subTest(route=pattern.name):
                self.assertFalse(getattr(pattern.callback, "csrf_exempt", False))

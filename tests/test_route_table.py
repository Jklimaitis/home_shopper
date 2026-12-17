"""Tabela de rotas da API pinada: 41 rotas, 12 públicas, 9 de admin, 20 autenticadas.

Por que existe: as outras suites chamam o *handler* (`main.register(...)`,
`main.list_products(...)`) ou o app por ASGI com `@app.get("/rota")` copiado à
mão. Nenhuma delas prova que a rota declarada no decorador continua existindo:
trocar `@app.get("/price-movements")` por `/price-movement` ou apagar o
decorador de `GET /export/price-refs` deixa a suíte verde, porque o teste que
exercita a função não passa pelo roteador. Foi o que a varredura apontou em
N-03 ("rota sem tela") e o que M-02 corrigiu para duas rotas de `price_refs`.

O que este arquivo pina, lendo o app de verdade (`api/main.py` importado com
env sintético, banco não tocado):

1. o conjunto exato de (método, caminho) — 41 rotas;
2. quais rotas **não** têm dependência de autenticação — 12 públicas, e a
   lista é fechada: rota nova sem `get_current_user_id`/`require_catalog_admin`
   reprova aqui, que é o lugar mais barato de descobrir;
3. quais usam `require_catalog_admin` — 9, porque curadoria de catálogo escreve
   em dado compartilhado;
4. que não existe `PUT`/`DELETE` (D1 removeu as quatro rotas mortas de produto
   em 2026-12-04 e a tabela não deve ganhá-las de volta por acidente) e que a
   rota órfã `GET /price_refs/product/{product_id}` não volta (P7=A,
   2026-12-17: removida por não ter consumidor);
5. que o OpenAPI gera sem `operationId` duplicado — é a checagem de que não há
   duas funções com o mesmo nome registrado.

O pin é intencional: mudar a superfície da API é uma decisão, então o teste
reprova até alguém editar a lista aqui, no mesmo commit da mudança.
"""
from __future__ import annotations

import ast
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}

# (método, caminho) exatamente como o FastAPI registra. Ordem alfabética por
# caminho, depois por método.
PINNED_ROUTES = {
    ("GET", "/"),
    ("GET", "/brands"),
    ("GET", "/catalog/categories"),
    ("GET", "/catalog/options"),
    ("GET", "/catalog/requests"),
    ("GET", "/catalog/requests/decided"),
    ("POST", "/catalog/requests/{request_id}/apply"),
    ("POST", "/catalog/requests/{request_id}/link"),
    ("POST", "/catalog/requests/{request_id}/reject"),
    ("GET", "/categories"),
    ("GET", "/coverage"),
    ("GET", "/export/price-refs"),
    ("GET", "/families/{family_id}/alternatives"),
    ("POST", "/login"),
    ("GET", "/market-summary"),
    ("GET", "/price-alerts"),
    ("POST", "/price-alerts/{alert_id}/read"),
    ("GET", "/price-movements"),
    ("GET", "/price_refs"),
    ("GET", "/products"),
    ("GET", "/products/list"),
    ("GET", "/products/search"),
    ("POST", "/products/{product_id}/curation"),
    ("POST", "/products/{product_id}/edit"),
    ("GET", "/products/{product_id}/prices"),
    ("POST", "/products/{survivor_id}/merge"),
    ("POST", "/receipts"),
    ("POST", "/register"),
    ("POST", "/register/resend"),
    ("GET", "/spending/monthly"),
    ("GET", "/staging/receipts"),
    ("POST", "/staging/receipts/{receipt_id}/confirm-proposals"),
    ("POST", "/staging/receipts/{receipt_id}/consolidate"),
    ("GET", "/staging/receipts/{receipt_id}/consolidation"),
    ("GET", "/staging/receipts/{receipt_id}/lines"),
    ("PATCH", "/staging/receipts/{receipt_id}/lines/{line_id}"),
    ("POST", "/staging/receipts/{receipt_id}/lines/{line_id}/reopen"),
    ("GET", "/stores"),
    ("GET", "/stores/{store_id}/products"),
    ("GET", "/users"),
    ("POST", "/verify-email"),
}

# Rotas sem nenhuma dependência de autenticação. Catálogo público e o fluxo de
# conta (login, cadastro por convite, confirmação de e-mail) — todas leem ou
# criam a própria identidade, nenhuma devolve dado de outro titular.
PUBLIC_ROUTES = {
    ("GET", "/"),
    ("GET", "/brands"),
    ("GET", "/catalog/options"),
    ("GET", "/categories"),
    ("POST", "/login"),
    ("GET", "/products"),
    ("GET", "/products/list"),
    ("GET", "/products/search"),
    ("POST", "/register"),
    ("POST", "/register/resend"),
    ("GET", "/stores"),
    ("POST", "/verify-email"),
}

# Escrevem no catálogo compartilhado: exigem `require_catalog_admin`, não só
# sessão válida.
ADMIN_ROUTES = {
    ("GET", "/catalog/categories"),
    ("GET", "/catalog/requests"),
    ("GET", "/catalog/requests/decided"),
    ("POST", "/catalog/requests/{request_id}/apply"),
    ("POST", "/catalog/requests/{request_id}/link"),
    ("POST", "/catalog/requests/{request_id}/reject"),
    ("POST", "/products/{product_id}/curation"),
    ("POST", "/products/{product_id}/edit"),
    ("POST", "/products/{survivor_id}/merge"),
}

_AUTH_DEPENDENCIES = {"get_current_user_id", "require_catalog_admin"}


def load_app():
    """Importa `api/main.py` como a API sobe, sem abrir conexão.

    `api/database.py` só resolve a configuração na primeira chamada de
    `get_connection`, então importar não toca o banco. As dependências de
    `services/` já entram por `sys.path` — `main.py` e `auth.py` fazem isso
    sozinhos no topo do módulo.
    """
    api_dir = str(ROOT / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)
    # `main` já pode estar carregado por outra suite sob outro nome; este import
    # é próprio e fixa o env, como em test_api_security.py.
    for nome in ("hs_route_table_main",):
        sys.modules.pop(nome, None)
    spec = importlib.util.spec_from_file_location("hs_route_table_main", ROOT / "api" / "main.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hs_route_table_main"] = module
    with patch.dict(os.environ, SETTINGS, clear=False):
        spec.loader.exec_module(module)
    return module


class RouteTableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = load_app()
        from fastapi.routing import APIRoute

        cls.routes = {}
        for rota in cls.module.app.routes:
            if not isinstance(rota, APIRoute):
                continue
            dependencias = set()
            for dep in rota.dependant.dependencies:
                dependencias.add(getattr(dep.call, "__name__", str(dep.call)))
            for metodo in rota.methods:
                cls.routes[(metodo.upper(), rota.path)] = {
                    "endpoint": rota.endpoint.__name__,
                    "dependencies": dependencias,
                }

    def test_route_table_is_exactly_the_pinned_one(self):
        self.assertEqual(PINNED_ROUTES, set(self.routes),
                         "superfície da API mudou sem atualizar o pin")

    def test_orphan_price_refs_product_route_stays_removed(self):
        """P7=A (2026-12-17): a leitura legada por produto saiu da API.

        A leitura por produto é `GET /products/{product_id}/prices`; a crua do
        titular é `GET /price_refs`. Nenhuma das duas pode sumir junto.
        """
        self.assertNotIn(("GET", "/price_refs/product/{product_id}"), self.routes)
        self.assertNotIn("get_price_refs_by_product",
                         {info["endpoint"] for info in self.routes.values()})
        self.assertIn(("GET", "/price_refs"), self.routes)
        self.assertIn(("GET", "/products/{product_id}/prices"), self.routes)
        self.assertEqual(41, len(self.routes))

    def test_every_route_answers_only_get_post_or_patch(self):
        metodos = {metodo for metodo, _ in self.routes}
        self.assertEqual({"GET", "POST", "PATCH"}, metodos)

    def test_public_routes_have_no_auth_dependency(self):
        publicas = {
            chave for chave, info in self.routes.items()
            if not (info["dependencies"] & _AUTH_DEPENDENCIES)
        }
        self.assertEqual(PUBLIC_ROUTES, publicas,
                         "rota sem autenticação fora da lista declarada")

    def test_catalog_writes_require_the_admin_dependency(self):
        admin = {
            chave for chave, info in self.routes.items()
            if "require_catalog_admin" in info["dependencies"]
        }
        self.assertEqual(ADMIN_ROUTES, admin)

    def test_every_authenticated_route_names_one_guarding_dependency(self):
        for chave, info in self.routes.items():
            with self.subTest(rota=chave):
                guardas = info["dependencies"] & _AUTH_DEPENDENCIES
                self.assertLessEqual(len(guardas), 1,
                                     "duas guardas na mesma rota: qual delas roda primeiro?")

    def test_openapi_builds_without_duplicate_operation_ids(self):
        esquema = self.module.app.openapi()
        ids = [
            operacao.get("operationId")
            for caminho in esquema["paths"].values()
            for operacao in caminho.values()
            if isinstance(operacao, dict)
        ]
        self.assertEqual(len(ids), len(set(ids)), "operationId duplicado no OpenAPI")
        self.assertEqual(len(ids), len(self.routes))

    def test_decorators_in_the_source_match_the_pinned_list(self):
        """Lê o arquivo, não o app: prova que o pin não depende de import.

        Serve para o caso em que o teste acima não pode rodar (import quebrado
        por env) e para deixar a lista de rotas legível num diff de código.
        """
        arvore = ast.parse((ROOT / "api" / "main.py").read_text(encoding="utf-8"))
        decoradas = set()
        for no in ast.walk(arvore):
            if not isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in no.decorator_list:
                if not isinstance(dec, ast.Call):
                    continue
                alvo = dec.func
                if not isinstance(alvo, ast.Attribute) or not isinstance(alvo.value, ast.Name):
                    continue
                if alvo.value.id != "app" or alvo.attr.upper() not in {"GET", "POST", "PATCH"}:
                    continue
                if dec.args and isinstance(dec.args[0], ast.Constant):
                    decoradas.add((alvo.attr.upper(), dec.args[0].value))
        self.assertEqual(PINNED_ROUTES, decoradas)


if __name__ == "__main__":
    unittest.main()

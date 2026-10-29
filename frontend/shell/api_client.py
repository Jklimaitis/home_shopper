"""Cliente da API do home_shopper, do lado do servidor (fronteira do BFF).

Nada daqui chega ao navegador: o navegador recebe apenas o HTML já renderizado.
A URL da API e o token Bearer vivem em `config/settings.py`, lidos do ambiente
do servidor, e nunca são interpolados em template, cookie ou resposta.

Os erros são tipados porque cada um vira um estado diferente na tela:
indisponibilidade (503), credencial recusada (401), produto inexistente (404) e
pedido inválido (422). Um erro genérico obrigaria a tela a adivinhar.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

__all__ = [
    "ApiError",
    "ApiInvalidRequest",
    "ApiNotFound",
    "ApiUnauthorized",
    "ApiUnavailable",
    "fetch_product_prices",
    "fetch_store_detail",
    "list_categories",
    "list_stores",
    "search_products",
]


class ApiError(Exception):
    """Base dos erros da API. A mensagem é para log, nunca para a tela."""


class ApiUnavailable(ApiError):
    """A API não respondeu, demorou além do limite ou devolveu 5xx."""


class ApiUnauthorized(ApiError):
    """A API recusou a credencial da sessão (401)."""


class ApiNotFound(ApiError):
    """O recurso pedido não existe no catálogo (404)."""


class ApiInvalidRequest(ApiError):
    """A API recusou os parâmetros (422)."""


def _typed_error(status: int, path: str) -> ApiError:
    if status == 401:
        return ApiUnauthorized(f"401 em {path}")
    if status == 404:
        return ApiNotFound(f"404 em {path}")
    if status == 422:
        return ApiInvalidRequest(f"422 em {path}")
    return ApiUnavailable(f"{status} em {path}")


def _get(path: str, params: dict | None = None) -> object:
    url = f"{settings.API_BASE_URL}{path}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
    headers = {"Accept": "application/json"}
    token = settings.API_TOKEN
    if token:
        # O bearer existe só neste processo. Não é assinado, não vai ao cliente.
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=settings.API_TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        exc.close()
        raise _typed_error(exc.code, path) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ApiUnavailable(f"sem resposta de {path}: {type(exc).__name__}") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ApiUnavailable(f"resposta não-JSON de {path}") from None


def search_products(query: str) -> list[dict]:
    """`GET /products/search?q=` — descoberta por texto (sem filtro de categoria)."""
    payload = _get("/products/search", {"q": query})
    return payload if isinstance(payload, list) else []


def list_stores() -> list[dict]:
    """`GET /stores` — catálogo global, usado pelo recorte explícito de lojas."""
    payload = _get("/stores")
    return payload if isinstance(payload, list) else []


def fetch_store_detail(
    store_id: str,
    *,
    q: str | None = None,
    category_id: str | None = None,
    limit: int = 10,
    offset: int = 0,
) -> dict:
    """`GET /stores/{id}/products` — o contrato da Tela 3 (G10).

    `q` e `category_id` filtram **só** a lista de produtos; os blocos `coverage`
    e `coverage.fiscal` da resposta têm recorte próprio e não herdam estes
    parâmetros (P08 = A).
    """
    params: dict[str, object] = {"limit": limit, "offset": offset}
    if q:
        params["q"] = q
    if category_id:
        params["category_id"] = category_id
    payload = _get(f"/stores/{store_id}/products", params)
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /stores/{id}/products")
    return payload


def list_categories() -> list[dict]:
    """`GET /categories` — as categorias do catálogo, para o filtro da lista."""
    payload = _get("/categories")
    return payload if isinstance(payload, list) else []


def fetch_product_prices(
    product_id: str,
    window_days: int,
    store_ids: list[str] | None = None,
    as_of: str | None = None,
) -> dict:
    """`GET /products/{id}/prices` — o contrato da Tela 2 (G07)."""
    params: dict[str, object] = {"window_days": window_days}
    if store_ids:
        params["store_ids"] = list(store_ids)
    if as_of:
        params["as_of"] = as_of
    payload = _get(f"/products/{product_id}/prices", params)
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /products/{id}/prices")
    return payload

"""Tela 3 — detalhe da loja. O navegador recebe HTML; a API é lida aqui.

Fronteira (P10/P11 + contrato G10):
* o navegador nunca chama a API: nenhuma URL da API, nenhum bearer e nenhum
  `fetch` aparecem no documento. O token é do processo do servidor;
* cada estado é distinto: catálogo vazio, loja sem produtos, resultado filtrado
  vazio, carregando, API indisponível (503), credencial recusada (401), loja
  inexistente (404) e parâmetro inválido (422);
* o carregamento é real: a página é servida em duas partes, e o esqueleto sai
  antes da leitura da API. Sem JavaScript;
* `q`, `category_id`, `limit` e `offset` filtram **só a lista**: os blocos
  `coverage` e `coverage.fiscal` vêm com recorte próprio do servidor e a tela
  diz isso com o texto que a própria resposta declara (P08 = A).
"""
from __future__ import annotations

import uuid
from urllib.parse import urlencode

from django.conf import settings
from django.http import StreamingHttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.views.decorators.http import require_safe

from . import api_client, session_context, session_middleware, brand as brand_mod, store_detail
from .store_detail import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from .views import SCREENS


class InvalidParameters(Exception):
    """Parâmetro de tela recusado antes de qualquer chamada à API (422)."""


class StoreParams:
    """`q`, `category_id`, `limit` e `offset` já validados."""

    def __init__(self, q: str, category_id: str | None, limit: int, offset: int):
        self.q = q
        self.category_id = category_id
        self.limit = limit
        self.offset = offset

    def query(self) -> list[tuple[str, str]]:
        query: list[tuple[str, str]] = [("limit", str(self.limit))]
        if self.q:
            query.append(("q", self.q))
        if self.category_id:
            query.append(("category_id", self.category_id))
        return query


def _base_context(label: str, *, query: str = "", limit: int = DEFAULT_PAGE_SIZE) -> dict:
    return {
        "page": {"label": label},
        "screens": SCREENS,
        "current_screen": "stores",
        "query": query,
        "limit_value": limit,
        "connected": True,
        "nav_hint": "Detalhe da loja lendo a API no servidor",
    }


def _error_state(kind: str, retry_url: str, *, store_name: str = "") -> dict:
    """Um dicionário por estado de erro. Textos distintos, nenhum preço."""
    where = f" de {store_name}" if store_name else ""
    states = {
        "unavailable": {
            "title": "O serviço de preços está indisponível",
            "badge": "API indisponível",
            "badge_class": "badge--warning",
            "message": (
                "A API do home_shopper não respondeu (indisponibilidade 503 ou tempo esgotado). "
                "Nenhum preço é exibido quando o preço não pôde ser lido."
            ),
            "hint": "Tente novamente em alguns instantes. A tela não guarda preço antigo para preencher a lacuna.",
            "retry_label": "Tentar novamente",
        },
        "unauthorized": {
            "title": "Sessão encerrada — é preciso entrar novamente",
            "badge": "401 · sem credencial válida",
            "badge_class": "badge--critical",
            "message": (
                "A API recusou a credencial do servidor (401). Preço só aparece para o titular autenticado, "
                "e a credencial desta sessão não é mais válida."
            ),
            "hint": "Entre novamente para reabrir a sessão do servidor e recarregue esta página.",
            "retry_label": "Já entrei, recarregar",
        },
        "not_found": {
            "title": f"Loja{where} não encontrada",
            "badge": "404",
            "badge_class": "badge--attention",
            "message": (
                "A API não conhece este identificador de loja. Nada é exibido em vez de uma loja inventada, "
                "e nenhum dado de outro titular é revelado por esta resposta."
            ),
            "hint": "Volte à lista de lojas e escolha uma loja do seu catálogo.",
            "retry_label": "Ir para a lista de lojas",
        },
        "invalid": {
            "title": "Pedido inválido para a API",
            "badge": "422",
            "badge_class": "badge--attention",
            "message": "A API recusou os parâmetros enviados pelo servidor (422). Nenhuma leitura de preço foi feita.",
            "hint": "Volte ao filtro padrão desta loja.",
            "retry_label": "Ir para a lista de lojas",
        },
    }
    state = dict(states[kind])
    state["retry_url"] = retry_url
    return state


def _status_for(kind: str) -> int:
    return {
        "unavailable": 503,
        "unauthorized": 401,
        "not_found": 404,
        "invalid": 422,
    }[kind]


def _kind_for(exc: api_client.ApiError) -> str:
    if isinstance(exc, api_client.ApiUnauthorized):
        return "unauthorized"
    if isinstance(exc, api_client.ApiNotFound):
        return "not_found"
    if isinstance(exc, api_client.ApiInvalidRequest):
        return "invalid"
    return "unavailable"


def canonical_store_id(raw: str) -> str | None:
    """UUID canônico ou `None`: id que não é UUID é 404, não 500 nem 422."""
    try:
        return str(uuid.UUID(str(raw)))
    except (AttributeError, TypeError, ValueError):
        return None


def parse_params(request) -> StoreParams:
    q = (request.GET.get("q") or "").strip()
    raw_limit = (request.GET.get("limit") or "").strip()
    raw_offset = (request.GET.get("offset") or "").strip()

    limit = DEFAULT_PAGE_SIZE
    if raw_limit:
        try:
            limit = int(raw_limit)
        except ValueError:
            raise InvalidParameters("limit precisa ser um número inteiro.") from None
        if limit < 1 or limit > MAX_PAGE_SIZE:
            raise InvalidParameters(f"limit precisa estar entre 1 e {MAX_PAGE_SIZE}.")
    offset = 0
    if raw_offset:
        try:
            offset = int(raw_offset)
        except ValueError:
            raise InvalidParameters("offset precisa ser um número inteiro.") from None
        if offset < 0:
            raise InvalidParameters("offset não pode ser negativo.")

    category_id = (request.GET.get("category_id") or "").strip() or None
    if category_id is not None:
        canonical = canonical_store_id(category_id)
        if canonical is None:
            raise InvalidParameters("category_id precisa ser um identificador válido.")
        category_id = canonical
    return StoreParams(q, category_id, limit, offset)


def _page_url(path: str, params: StoreParams, offset: int) -> str:
    query = params.query()
    query.append(("offset", str(offset)))
    return f"{path}?{urlencode(query)}"


def _page_urls(path: str, params: StoreParams, page: dict) -> tuple[str | None, str | None]:
    prev_url = _page_url(path, params, max(0, params.offset - params.limit)) if params.offset > 0 else None
    returned = int(page.get("returned") or 0)
    next_url = (
        _page_url(path, params, params.offset + returned)
        if page.get("has_more") and returned > 0
        else None
    )
    return prev_url, next_url


def _store_names() -> dict[str, str]:
    """Mapa id→nome para nomear as lojas comparadas (P04). Falha → vazio."""
    try:
        stores = api_client.list_stores()
    except api_client.ApiError:
        return {}
    return {
        str(store.get("id")): (store.get("name") or "").strip()
        for store in stores
        if store.get("id")
    }


def _categories() -> list[dict] | None:
    """Categorias para o filtro. Falha → `None` (o filtro de texto continua)."""
    try:
        categories = api_client.list_categories()
    except api_client.ApiError:
        return None
    return [
        {"id": str(category.get("id")), "name": (category.get("name") or "").strip()}
        for category in categories
        if category.get("id")
    ]


def _filter_context(params: StoreParams, path: str) -> dict:
    """Estado do filtro: termo, categoria ativa e chips (links reais).

    Só é chamado **depois** da leitura do detalhe: as categorias são uma segunda
    leitura da API e o esqueleto de carregamento já foi enviado antes dela.
    """
    categories = _categories()
    chips = None
    if categories is not None:
        def url_for(category_id: str | None) -> str:
            query: list[tuple[str, str]] = [("limit", str(params.limit))]
            if params.q:
                query.append(("q", params.q))
            if category_id:
                query.append(("category_id", category_id))
            return f"{path}?{urlencode(query)}"

        chips = [
            {"id": "", "name": "Todas as categorias", "url": url_for(None), "active": not params.category_id}
        ] + [
            {
                "id": category["id"],
                "name": category["name"],
                "url": url_for(category["id"]),
                "active": category["id"] == params.category_id,
            }
            for category in categories
        ]
    return {
        "form_action": path,
        "query": params.q,
        "category_id": params.category_id or "",
        "category_chips": chips,
        "clear_filters_url": f"{path}?{urlencode([('limit', str(params.limit))])}",
        "filtered": bool(params.q or params.category_id),
    }


def _brand_status_map(payload: dict) -> dict[str, str]:
    """`{product_id: brand_status}` para as linhas da loja, quando falta marca.

    Só é lido quando alguma linha chegou SEM marca: produto com marca exibe a
    marca e não precisa de procedência para ser lido. A leitura é uma segunda
    consulta ao catálogo (descoberta), feita no servidor — nunca no navegador.
    """
    rows = payload.get("products") or []
    if not brand_mod.needs_status_lookup([(row or {}).get("brand") for row in rows]):
        return {}
    return brand_mod.status_by_product_id()


def _load(store_id: str, params: StoreParams, path: str):
    """Leitura da API + montagem do contexto. Devolve `(contexto, erro)`."""
    try:
        payload = api_client.fetch_store_detail(
            store_id,
            q=params.q or None,
            category_id=params.category_id,
            limit=params.limit,
            offset=params.offset,
        )
    except api_client.ApiError as exc:
        return None, _kind_for(exc)

    names = _store_names()
    prev_url, next_url = _page_urls(path, params, payload.get("page") or {})
    context = store_detail.build(
        payload,
        store_names=names,
        prev_url=prev_url,
        next_url=next_url,
        brand_status_by_id=_brand_status_map(payload),
    )
    context["filters"] = _filter_context(params, path)
    context["state"] = "result" if context["rows"] else "no_rows"
    return context, None


@require_safe
def index(request):
    """Lista de lojas: `GET /stores` (cabeçalho) — porta de entrada da Tela 3."""
    if settings.PROGRESSIVE_LOADING:
        response = StreamingHttpResponse(
            _stream_index(request), content_type="text/html; charset=utf-8"
        )
        response["Cache-Control"] = "no-store"
        return response

    context = _base_context("Lojas")
    try:
        stores = api_client.list_stores()
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        context.update(state="error", error=_error_state(kind, request.get_full_path()))
        return render(request, "pages/stores_index.html", context, status=_status_for(kind))
    context.update(
        state="results" if stores else "empty",
        stores=[
            {
                "id": str(store.get("id")),
                "name": (store.get("name") or "").strip() or "Loja sem nome no catálogo",
                "trade_name": (store.get("trade_name") or "").strip(),
                "cnpj": store_detail.format_cnpj(store.get("cnpj")),
                "ibge_code": (store.get("ibge_code") or "").strip(),
            }
            for store in stores
        ],
        store_count=len(stores),
    )
    return render(request, "pages/stores_index.html", context)


def _stream_index(request):
    """Esqueleto antes da leitura da API; resultado depois. Sem `<script>`."""
    context = _base_context("Lojas")
    yield render_to_string("components/document_head.html", context, request=request)
    yield render_to_string("components/document_main_open.html", context, request=request)
    yield render_to_string("components/stores_index_intro.html", context, request=request)
    yield render_to_string("components/store_body_open.html", context, request=request)
    yield render_to_string("components/store_loading.html", context, request=request)
    try:
        stores = api_client.list_stores()
        built = {
            "state": "results" if stores else "empty",
            "stores": [
                {
                    "id": str(store.get("id")),
                    "name": (store.get("name") or "").strip() or "Loja sem nome no catálogo",
                    "trade_name": (store.get("trade_name") or "").strip(),
                    "cnpj": store_detail.format_cnpj(store.get("cnpj")),
                    "ibge_code": (store.get("ibge_code") or "").strip(),
                }
                for store in stores
            ],
            "store_count": len(stores),
        }
    except api_client.ApiError as exc:
        built = {"state": "error", "error": _error_state(_kind_for(exc), request.get_full_path())}
    except Exception:  # noqa: BLE001 — a resposta já começou; nunca deixar o documento pela metade
        built = {"state": "error", "error": _error_state("unavailable", request.get_full_path())}
    if session_context.reauth_requested():
        session_middleware.terminate_streaming_session()
    yield render_to_string("components/stores_index_body.html", built, request=request)
    yield render_to_string("components/store_body_close.html", context, request=request)
    yield render_to_string("components/document_main_close.html", context, request=request)


@require_safe
def detail(request, store_id):
    """Produtos de uma loja com preço, unidade-base, data e "vs média" (P04)."""
    canonical = canonical_store_id(store_id)
    if canonical is None:
        context = _base_context("Detalhe da loja")
        context.update(state="error", error=_error_state("not_found", request.path))
        return render(request, "pages/store_detail.html", context, status=404)

    try:
        params = parse_params(request)
    except InvalidParameters as exc:
        context = _base_context("Detalhe da loja", query=request.GET.get("q", ""))
        context.update(state="error", error=_error_state("invalid", request.path))
        context["error"]["message"] = f"{context['error']['message']} ({exc})"
        return render(request, "pages/store_detail.html", context, status=422)

    if settings.PROGRESSIVE_LOADING:
        response = StreamingHttpResponse(
            _stream_detail(request, canonical, params), content_type="text/html; charset=utf-8"
        )
        response["Cache-Control"] = "no-store"
        return response

    context = _base_context("Detalhe da loja", query=params.q, limit=params.limit)
    built, error = _load(canonical, params, request.path)
    if error is not None or built is None:
        kind = error or "unavailable"
        context.update(state="error", error=_error_state(kind, request.get_full_path()))
        return render(request, "pages/store_detail.html", context, status=_status_for(kind))
    context.update(built)
    return render(request, "pages/store_detail.html", context)


def _stream_detail(request, store_id, params):
    """Renderização progressiva da Tela 3 (mesmo padrão da Tela 2)."""
    context = _base_context("Detalhe da loja", query=params.q, limit=params.limit)
    yield render_to_string("components/document_head.html", context, request=request)
    yield render_to_string("components/document_main_open.html", context, request=request)
    yield render_to_string("components/store_detail_intro.html", context, request=request)
    yield render_to_string("components/store_body_open.html", context, request=request)
    yield render_to_string("components/store_loading.html", context, request=request)
    try:
        built, error = _load(store_id, params, request.path)
    except Exception:  # noqa: BLE001 — a resposta já começou; nunca deixar o documento pela metade
        built, error = None, "unavailable"
    # 401 depois do cabeçalho: encerra a sessão no depósito (ver middleware).
    if session_context.reauth_requested():
        session_middleware.terminate_streaming_session()
    if error is not None:
        body = {"error": _error_state(error, request.get_full_path()), "state": "error"}
        yield render_to_string("components/store_error.html", body, request=request)
    else:
        yield render_to_string("components/store_detail_body.html", built, request=request)
    yield render_to_string("components/store_body_close.html", context, request=request)
    yield render_to_string("components/document_main_close.html", context, request=request)

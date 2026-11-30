"""Tela 2 — comparação de produto. O navegador recebe HTML; a API é lida aqui.

Fronteira (P10/P11 + contrato G07):
* o navegador nunca chama a API: nenhuma URL da API, nenhum bearer e nenhum
  `fetch` aparecem no documento. O token de acesso é do processo do servidor;
* cada estado da tela é distinto: vazio, resultado vazio, carregando,
  indisponibilidade da API (503), credencial recusada (401), produto inexistente
  (404) e parâmetro inválido (422);
* o carregamento é real: a comparação é renderizada em fluxo (duas partes), com
  o esqueleto saindo antes da leitura da API. Sem JavaScript.
"""
from __future__ import annotations

import datetime as dt
import uuid
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponse, StreamingHttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.views.decorators.http import require_safe

from . import api_client, comparison, store_detail
from . import brand as brand_mod
from .views import SCREENS

HOURS = 3600

SEARCH_PAGE_SIZE = 20
"""Resultados por página da busca da Tela 2. A API aceita até 200 (contrato G06)."""


class InvalidParameters(Exception):
    """Parâmetro de tela recusado antes de qualquer chamada à API (422)."""


class CompareParams:
    """`window_days`, `store_ids` e `as_of` já validados."""

    def __init__(self, window_days: int, store_ids: list[str], as_of: str | None):
        self.window_days = window_days
        self.store_ids = store_ids
        self.as_of = as_of


def _base_context(request, label: str, query: str = "") -> dict:
    return {
        "page": {"label": label},
        "screens": SCREENS,
        "current_screen": "products",
        "query": query,
        "connected": True,
        "nav_hint": "Comparação lendo a API no servidor",
    }


def _error_state(kind: str, retry_url: str) -> dict:
    """Um dicionário por estado de erro. Textos distintos, nenhum preço."""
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
            "title": "Produto não encontrado no catálogo",
            "badge": "404",
            "badge_class": "badge--attention",
            "message": "A API não conhece este identificador de produto. Nada é exibido em vez de um preço inventado.",
            "hint": "Volte à busca e escolha um produto da lista do catálogo.",
            "retry_label": "Ir para a busca",
        },
        "invalid": {
            "title": "Pedido inválido para a API",
            "badge": "422",
            "badge_class": "badge--attention",
            "message": "A API recusou os parâmetros enviados pelo servidor (422). Nenhuma leitura de preço foi feita.",
            "hint": "Volte ao recorte padrão de 30 dias e sem seleção de lojas.",
            "retry_label": "Ir para a busca",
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


def _parse_compare_params(request) -> CompareParams:
    presets = tuple(settings.COMPARISON_WINDOW_PRESETS)
    raw_window = (request.GET.get("window_days") or "").strip()
    if raw_window == "":
        window_days = 30 if 30 in presets else presets[0]
    else:
        try:
            window_days = int(raw_window)
        except ValueError:
            raise InvalidParameters("window_days precisa ser um número inteiro de dias.") from None
        if window_days not in presets:
            allowed = ", ".join(str(preset) for preset in presets)
            raise InvalidParameters(f"Janela fora dos presets da tela ({allowed} dias).")

    store_ids: list[str] = []
    for raw in request.GET.getlist("store_ids"):
        value = (raw or "").strip()
        if not value:
            continue
        try:
            canonical = str(uuid.UUID(value))
        except (AttributeError, TypeError, ValueError):
            raise InvalidParameters("O recorte de lojas precisa de identificadores válidos.") from None
        if canonical not in store_ids:
            store_ids.append(canonical)

    as_of = (request.GET.get("as_of") or "").strip() or None
    if as_of is not None:
        try:
            dt.date.fromisoformat(as_of)
        except ValueError:
            raise InvalidParameters("as_of precisa ser uma data no formato AAAA-MM-DD.") from None
    return CompareParams(window_days, store_ids, as_of)


def _preset_urls(request, params: CompareParams) -> dict[int, str]:
    urls = {}
    for preset in settings.COMPARISON_WINDOW_PRESETS:
        query: list[tuple[str, str]] = [("window_days", str(preset))]
        query.extend(("store_ids", store_id) for store_id in params.store_ids)
        if params.as_of:
            query.append(("as_of", params.as_of))
        urls[preset] = f"{request.path}?{urlencode(query)}"
    return urls


def _store_mode_label(scope: dict) -> str:
    if scope.get("store_mode") == "EXPLICIT":
        count = len(scope.get("store_ids") or [])
        plural = "loja selecionada" if count == 1 else "lojas selecionadas"
        return f"recorte explícito de {count} {plural}"
    return "todas as lojas com observação deste produto"


@require_safe
def search(request):
    """Descoberta por texto e por marca: `GET /products` + `GET /brands`.

    Trocou `GET /products/search` pela descoberta do catálogo porque só ela
    aceita `brand` no servidor: filtrar no template a lista já truncada seria
    mentir sobre o catálogo. O filtro é opcional e a opção "todas as marcas"
    manda o parâmetro vazio, que a API lê como ausência de filtro.
    """
    query = request.GET.get("q", "")
    brand_requested = (request.GET.get("brand") or "").strip()
    context = _base_context(request, "Comparar produtos", query)
    context["empty_title"] = "Busque um produto para comparar"
    context["empty_description"] = (
        "Digite o nome do produto e veja o preço de cada loja, na unidade-base, dentro de uma janela declarada. "
        "A marca é opcional: o filtro roda no servidor, sobre o catálogo inteiro, e não sobre a lista já devolvida."
    )
    brands = _brands()
    # Sem a lista de marcas a API não confirma o contrato de marca: mandar
    # `brand` para um servidor que ignora o parâmetro devolveria o catálogo
    # inteiro com cara de filtrado. Então a busca roda sem filtro e a tela diz.
    brand_value = brand_requested if brands is not None else ""
    context["brand_filter"] = brand_mod.filter_options(brands, brand_requested)
    context["brand_value"] = brand_value

    try:
        offset = _search_offset(request)
    except InvalidParameters as exc:
        error = _error_state("invalid", request.path)
        error["message"] = f"{error['message']} ({exc})"
        context.update(state="error", error=error)
        return render(request, "pages/compare_search.html", context, status=422)

    if not query.strip():
        context["state"] = "empty"
        return render(request, "pages/compare_search.html", context)

    try:
        payload = api_client.list_catalog(
            q=query, brand=brand_value or None, limit=SEARCH_PAGE_SIZE, offset=offset
        )
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        context.update(state="error", error=_error_state(kind, request.get_full_path()))
        return render(request, "pages/compare_search.html", context, status=_status_for(kind))

    results = [_search_row(item) for item in (payload.get("products") or [])]
    page_in = payload.get("page") or {}
    returned = int(page_in.get("returned") or len(results) or 0)
    prev_url = None
    if offset > 0 and returned:
        prev_url = _search_url(request.path, query=query, brand_value=brand_value, offset=max(0, offset - returned))
    next_url = None
    if page_in.get("has_more") and returned:
        next_url = _search_url(request.path, query=query, brand_value=brand_value, offset=offset + returned)
    context.update(
        state="results" if results else "no_results",
        results=results,
        result_count=len(results),
        page=store_detail.page_block(page_in, prev_url=prev_url, next_url=next_url),
    )
    return render(request, "pages/compare_search.html", context)


def _search_url(path: str, *, query: str, brand_value: str, offset: int) -> str:
    """URL de página da busca: preserva texto e marca (o filtro nunca se perde)."""
    pairs: list[tuple[str, str]] = []
    if query:
        pairs.append(("q", query))
    if brand_value:
        pairs.append(("brand", brand_value))
    if offset > 0:
        pairs.append(("offset", str(offset)))
    return f"{path}?{urlencode(pairs)}" if pairs else path


def _search_offset(request) -> int:
    raw = (request.GET.get("offset") or "").strip()
    if not raw:
        return 0
    try:
        offset = int(raw)
    except ValueError:
        raise InvalidParameters("offset precisa ser um número inteiro.") from None
    if offset < 0:
        raise InvalidParameters("offset não pode ser negativo.")
    return offset


def _brands() -> list[dict] | None:
    """Marcas para o `<select>`. Falha → `None`: a busca por texto continua."""
    try:
        return api_client.list_brands()
    except api_client.ApiError:
        return None


def _search_row(item: dict) -> dict:
    """Linha de resultado: marca ao lado do nome, com o estado do fio."""
    unit = (item.get("base_unit") or "").strip().upper()
    return {
        "id": str(item.get("id")),
        "name": (item.get("name") or "").strip() or "Produto sem nome no catálogo",
        "brand": brand_mod.label(
            item.get("brand"), item.get("brand_status"), origem=item.get("brand_origem")
        ),
        "base_unit": unit,
        "unit_long": comparison.UNIT_LABELS.get(unit, ("", "unidade não declarada"))[1],
        "category": (item.get("category") or "").strip(),
    }


@require_safe
def compare(request, product_id):
    """Comparação de preços por loja, com janela e recorte declarados."""
    try:
        params = _parse_compare_params(request)
    except InvalidParameters as exc:
        context = _base_context(request, "Comparar produtos", request.GET.get("q", ""))
        error = _error_state("invalid", request.path)
        error["message"] = f"{error['message']} ({exc})"
        context.update(state="error", error=error)
        return render(request, "pages/compare_search.html", context, status=422)

    preset_urls = _preset_urls(request, params)
    if settings.PROGRESSIVE_LOADING:
        response = StreamingHttpResponse(
            _stream(request, product_id, params, preset_urls),
            content_type="text/html; charset=utf-8",
        )
        response["Cache-Control"] = "no-store"
        return response

    context = _base_context(request, "Comparar produtos", request.GET.get("q", ""))
    built, error = _load_with_urls(product_id, params, preset_urls, request.path)
    if error is not None:
        context.update(state="error", error=_error_state(error, request.path))
        return render(request, "pages/compare_page.html", context, status=_status_for(error))
    context.update(state="result", **built)
    return render(request, "pages/compare_page.html", context)


def _product_status(product: dict) -> str | None:
    """`brand_status` do produto da Tela 2, quando o fio não o publica.

    `GET /products/{id}/prices` continua devolvendo só `brand` (contrato
    `Product`), então o status é cruzado no servidor com a descoberta do
    catálogo. Produto COM marca não precisa do cruzamento: `com_marca` já é o
    que o rótulo mostra.
    """
    if (product.get("brand") or "").strip():
        return None
    product_id = str(product.get("id") or "").strip()
    if not product_id:
        return None
    return brand_mod.status_by_product_id().get(product_id)


def _load_with_urls(product_id, params, preset_urls, path):
    """`_load` com as URLs dos presets já resolvidas (dependem do caminho)."""
    try:
        payload = api_client.fetch_product_prices(
            product_id, params.window_days, params.store_ids, params.as_of
        )
    except api_client.ApiError as exc:
        return None, _kind_for(exc)
    try:
        stores = api_client.list_stores()
    except api_client.ApiError:
        stores = None
    context = comparison.build(
        payload,
        window_days=params.window_days,
        presets=tuple(settings.COMPARISON_WINDOW_PRESETS),
        preset_urls=preset_urls,
        store_mode_label=_store_mode_label(payload.get("scope") or {}),
        selected_store_ids=params.store_ids,
        product_status=_product_status(payload.get("product") or {}),
    )
    context["store_options"] = None
    if stores is not None:
        selected = set(params.store_ids)
        context["store_options"] = [
            {
                "id": str(store.get("id")),
                "name": store.get("name") or "Loja sem nome",
                "checked": str(store.get("id")) in selected,
            }
            for store in stores
        ]
    context["alternatives"] = _alternatives_block(payload.get("product") or {}, params)
    context["window_days"] = params.window_days
    context["as_of_value"] = params.as_of or ""
    context["form_action"] = path
    context["all_stores_url"] = f"{path}?{urlencode([('window_days', str(params.window_days))])}"
    return context, None


def _alternatives_block(product: dict, params) -> dict | None:
    """Bloco das alternativas da família do produto, quando ele tem família.

    Leitura auxiliar: falhar aqui NÃO derruba a comparação da marca — o bloco
    vira texto de erro e o resto da página continua. Produto sem família não
    ganha bloco nenhum (nulo é "não tem", não "não sei").
    """
    family_id = (product.get("family_id") or "").strip()
    if not family_id:
        return None
    try:
        payload = api_client.fetch_family_alternatives(
            family_id, window_days=params.window_days, as_of=params.as_of
        )
    except api_client.ApiError as exc:
        return {
            "kind": "error",
            "message": (
                "As alternativas desta família não puderam ser lidas "
                f"({type(exc).__name__}). A comparação da marca acima continua válida."
            ),
        }
    return comparison.build_alternatives(payload)


def _stream(request, product_id, params, preset_urls):
    """Renderização progressiva: o esqueleto sai antes da leitura da API.

    O primeiro fragmento abre o documento e mostra o esqueleto; a leitura da API
    acontece entre os dois `yield`, então o navegador já desenhou o estado de
    carregamento quando a espera começa. O segundo fragmento traz o resultado (ou
    o estado de erro) e fecha o documento. Nenhum `<script>` participa disso.
    """
    context = _base_context(request, "Comparar produtos", request.GET.get("q", ""))
    yield render_to_string("components/document_head.html", context, request=request)
    yield render_to_string("components/document_main_open.html", context, request=request)
    yield render_to_string("components/compare_intro.html", context, request=request)
    yield render_to_string("components/compare_body_open.html", context, request=request)
    yield render_to_string("components/compare_loading.html", context, request=request)

    try:
        built, error = _load_with_urls(product_id, params, preset_urls, request.path)
    except Exception:  # noqa: BLE001 — a resposta já começou; nunca deixar o documento pela metade
        built, error = None, "unavailable"

    if error is not None:
        body = {"error": _error_state(error, request.path), "state": "error"}
        yield render_to_string("components/compare_error.html", body, request=request)
    else:
        yield render_to_string("components/compare_result.html", built, request=request)
    yield render_to_string("components/compare_body_close.html", context, request=request)
    yield render_to_string("components/document_main_close.html", context, request=request)

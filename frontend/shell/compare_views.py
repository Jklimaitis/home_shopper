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

from . import api_client, comparison
from .views import SCREENS

HOURS = 3600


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
    """Descoberta por texto. Não há filtro de categoria no servidor (lacuna G06)."""
    query = request.GET.get("q", "")
    context = _base_context(request, "Comparar produtos", query)
    context["empty_title"] = "Busque um produto para comparar"
    context["empty_description"] = (
        "Digite o nome do produto e veja o preço de cada loja, na unidade-base, dentro de uma janela declarada. "
        "A busca é por texto porque a API ainda não aceita filtro de categoria no servidor (lacuna G06)."
    )
    if not query.strip():
        context["state"] = "empty"
        return render(request, "pages/compare_search.html", context)

    try:
        results = api_client.search_products(query)
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        context.update(state="error", error=_error_state(kind, request.get_full_path()))
        return render(request, "pages/compare_search.html", context, status=_status_for(kind))

    context.update(
        state="results" if results else "no_results",
        results=[
            {
                "id": str(item.get("id")),
                "name": item.get("name") or "Produto sem nome",
                "brand": item.get("brand") or "",
                "base_unit": (item.get("base_unit") or "").upper(),
                "unit_long": comparison.UNIT_LABELS.get((item.get("base_unit") or "").upper(), ("", "unidade não declarada"))[1],
            }
            for item in results
        ],
        result_count=len(results),
    )
    return render(request, "pages/compare_search.html", context)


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
    context["window_days"] = params.window_days
    context["as_of_value"] = params.as_of or ""
    context["form_action"] = path
    context["all_stores_url"] = f"{path}?{urlencode([('window_days', str(params.window_days))])}"
    return context, None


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

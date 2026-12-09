"""Tela 1 — Dashboard (homepage). O navegador recebe HTML; a API é lida aqui.

Fronteira (P10/P11):

* o navegador nunca chama a API: nenhuma URL da API, nenhum bearer e nenhum
  `<script>` aparecem no documento. O token é do processo do servidor;
* cinco leituras independentes, uma por bloco, cada uma com o recorte que a
  PRÓPRIA rota declara (P08 = A). `window_days` vai só para `/price-movements`;
  `end_month`/`months` só para `/spending/monthly`; cobertura, alertas e resumo
  de mercado são lidos no recorte padrão do servidor, para que nenhum bloco
  herde filtro de outro;
* cada bloco tem estado próprio: resultado, vazio ou erro com texto próprio
  (401 credencial, 403 autoridade, 404 recorte, 422 pedido, 503
  indisponibilidade). Um bloco não responde → os outros continuam;
* nenhum bloco responde → a página inteira é o estado de erro do primeiro, e o
  status HTTP é o do erro (401 continua 401, 503 continua 503);
* o carregamento é real: a página é servida em duas partes e o esqueleto sai
  antes da primeira leitura da API. Sem JavaScript.

O que a tela não faz: nenhum indicador de economia média (P02), nenhum preço
sem unidade, nenhuma média entre unidades diferentes e nenhum número que a API
não tenha entregado.
"""
from __future__ import annotations

import re
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

from django.conf import settings
from django.http import HttpResponse, StreamingHttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST, require_safe

from . import api_client, dashboard
from .session_middleware import safe_next_path
from .views import SCREENS

DEFAULT_MONTHS = 6
MAX_MONTHS = 24
DEFAULT_WINDOW_DAYS = 30
MAX_WINDOW_DAYS = 365
WINDOW_PRESETS = (7, 30, 90, 180, 365)  # presets de D10, os mesmos da Tela 2
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

# Consequência de cada bloco quando ele não pôde ser lido. O texto do estado diz
# o que deixou de ser exibido -- nunca "algo deu errado".
BLOCKS = ("spending", "movements", "alerts", "market", "coverage")


class InvalidParameters(Exception):
    """Parâmetro de tela recusado antes de qualquer chamada à API (422)."""


def parse_params(request) -> dict:
    """`months`, `end_month` e `window_days` já validados.

    `end_month` aceita estritamente `YYYY-MM`: `date.fromisoformat` engoliria
    `2026-10-01` e mudaria o intervalo, então a forma é checada aqui, antes de
    qualquer requisição.
    """
    raw_months = (request.GET.get("months") or "").strip()
    months = DEFAULT_MONTHS
    if raw_months:
        try:
            months = int(raw_months)
        except ValueError:
            raise InvalidParameters("months precisa ser um número inteiro.") from None
        if months < 1 or months > MAX_MONTHS:
            raise InvalidParameters(f"months precisa estar entre 1 e {MAX_MONTHS}.")

    end_month = (request.GET.get("end_month") or "").strip() or None
    if end_month is not None and not _MONTH_RE.match(end_month):
        raise InvalidParameters("end_month precisa estar no formato AAAA-MM.")

    raw_window = (request.GET.get("window_days") or "").strip()
    window_days = DEFAULT_WINDOW_DAYS
    if raw_window:
        try:
            window_days = int(raw_window)
        except ValueError:
            raise InvalidParameters("window_days precisa ser um número inteiro.") from None
        if window_days < 1 or window_days > MAX_WINDOW_DAYS:
            raise InvalidParameters(
                f"window_days precisa estar entre 1 e {MAX_WINDOW_DAYS}."
            )

    return {"months": months, "end_month": end_month, "window_days": window_days}


def _base_context(label: str = "Visão geral") -> dict:
    return {
        "page": {"label": label},
        "screens": SCREENS,
        "current_screen": "dashboard",
        "query": "",
        "connected": True,
        "nav_hint": "Visão geral lendo a API no servidor",
    }


def _read(params: dict) -> tuple[dict, dict]:
    """As cinco leituras. Devolve `(payloads, errors)` — nenhuma exceção sobe.

    Cada rota é chamada com os parâmetros dela. O laço é explícito de propósito:
    um único erro tipado por bloco, para a tela poder mostrar 401 num bloco e
    503 em outro sem inventar um estado agregado.
    """
    payloads: dict[str, dict] = {}
    errors: dict[str, str] = {}

    calls = {
        "spending": lambda: api_client.fetch_monthly_spend(
            params["months"], params["end_month"]
        ),
        "movements": lambda: api_client.fetch_price_movements(params["window_days"]),
        "alerts": lambda: api_client.fetch_price_alerts(),
        "market": lambda: api_client.fetch_market_summary(),
        "coverage": lambda: api_client.fetch_coverage(),
    }
    for name in BLOCKS:
        try:
            payloads[name] = calls[name]()
        except api_client.ApiError as exc:
            errors[name] = dashboard.error_kind(exc)
        except Exception:  # noqa: BLE001 — um bloco quebrado não derruba a página
            errors[name] = "unavailable"
    return payloads, errors


def _preset_urls(params: dict) -> dict[int, str]:
    """URL de cada preset de janela preservando o seletor do bloco de gasto.

    O seletor de período é do bloco de gasto e a janela é da lista de variação:
    trocar um não pode reescrever o outro em silêncio.
    """
    urls: dict[int, str] = {}
    for days in WINDOW_PRESETS:
        query: list[tuple[str, str]] = [("window_days", str(days))]
        if params["end_month"]:
            query.append(("end_month", params["end_month"]))
        if params["months"] != DEFAULT_MONTHS:
            query.append(("months", str(params["months"])))
        # `reverse` respeita o prefixo de montagem (`FORCE_SCRIPT_NAME`); "/"
        # fixo apontava para a raiz do host quando o app vive sob um path.
        urls[days] = reverse("shell:dashboard") + "?" + urlencode(query)
    return urls


def _flash_from_query(request) -> dict | None:
    """Aviso da leitura de alerta, lido da query do redirect (PRG).

    `lido=1` é escrita desta chamada; `lido=0` é a API dizendo `changed=false`
    (já estava lido). `falha=<estado>` só aceita os estados que a própria tela
    conhece — query inventada não vira aviso.
    """
    lido = (request.GET.get("lido") or "").strip()
    falha = (request.GET.get("falha") or "").strip()
    if lido == "1":
        return dashboard.ALERT_READ_FLASH["read"]
    if lido == "0":
        return dashboard.ALERT_READ_FLASH["already"]
    if falha in dashboard.ALERT_READ_FAILURES:
        return dashboard.ALERT_READ_FAILURES[falha]
    return None


def _entry_url(request) -> str:
    """Caminho atual SEM os avisos da leitura (`lido`/`falha`).

    É o destino que vai no campo `retorno` do formulário: quem marca um segundo
    alerta e depois um terceiro não pode arrastar o aviso anterior na URL. Os
    filtros (`months`, `end_month`, `window_days`) ficam, porque voltar à mesma
    visão é o ponto do PRG.
    """
    parts = urlsplit(request.get_full_path())
    query = parse_qs(parts.query, keep_blank_values=True)
    for key in ("lido", "falha"):
        query.pop(key, None)
    encoded = urlencode(query, doseq=True)
    return f"{parts.path}?{encoded}" if encoded else (parts.path or "/")


def _build(request, params: dict, payloads: dict, errors: dict) -> dict:
    return dashboard.build(
        payloads=payloads,
        errors=errors,
        months=params["months"],
        end_month=params["end_month"],
        window_days=params["window_days"],
        retry_url=request.get_full_path(),
        window_presets=WINDOW_PRESETS,
        preset_urls=_preset_urls(params),
        flash=_flash_from_query(request),
        return_url=_entry_url(request),
    )


def _status_for(built: dict) -> int:
    """200 quando algum bloco respondeu; senão o status do primeiro erro."""
    if built["state"] != "error":
        return 200
    status = int((built.get("page_error") or {}).get("status") or 503)
    return status


@require_safe
def index(request):
    """Visão geral: gasto, variação, alertas, comparações e cobertura."""
    try:
        params = parse_params(request)
    except InvalidParameters as exc:
        context = _base_context()
        context.update(
            state="error",
            page_error=dashboard.error_state(
                "invalid", f"({exc}) Nenhuma leitura foi feita.", request.get_full_path()
            ),
        )
        return render(request, "pages/dashboard.html", context, status=422)

    if settings.PROGRESSIVE_LOADING:
        response = StreamingHttpResponse(
            _stream(request, params), content_type="text/html; charset=utf-8"
        )
        response["Cache-Control"] = "no-store"
        return response

    context = _base_context()
    payloads, errors = _read(params)
    built = _build(request, params, payloads, errors)
    context.update(built)
    return render(request, "pages/dashboard.html", context, status=_status_for(built))


def _stream(request, params: dict):
    """Esqueleto antes da leitura da API; resultado (ou erro) depois."""
    context = _base_context()
    yield render_to_string("components/document_head.html", context, request=request)
    yield render_to_string("components/document_main_open.html", context, request=request)
    yield render_to_string("components/dashboard_intro.html", context, request=request)
    yield render_to_string("components/dashboard_body_open.html", context, request=request)
    yield render_to_string("components/dashboard_loading.html", context, request=request)
    try:
        payloads, errors = _read(params)
        built = _build(request, params, payloads, errors)
    except Exception:  # noqa: BLE001 — a resposta já começou; nunca deixar o documento pela metade
        built = dashboard.build(
            payloads={},
            errors={name: "unavailable" for name in BLOCKS},
            months=params["months"],
            end_month=params["end_month"],
            window_days=params["window_days"],
            retry_url=request.get_full_path(),
            window_presets=WINDOW_PRESETS,
            preset_urls=_preset_urls(params),
            flash=_flash_from_query(request),
        )
    yield render_to_string("components/dashboard_body.html", built, request=request)
    yield render_to_string("components/dashboard_body_close.html", context, request=request)
    yield render_to_string("components/document_main_close.html", context, request=request)


def _back(destination: str, params: dict[str, str], *, anchor: str | None = None):
    """303 de volta à visão de origem, com o aviso na query e a linha ancorada.

    `urllib.parse.urlsplit` + merge preservam os filtros que a pessoa tinha
    (`months`, `end_month`, `window_days`); só as chaves do aviso são
    substituídas. O destino já passou por `safe_next_path`, então é caminho
    relativo deste host — nunca um redirecionador aberto.
    """
    parts = urlsplit(destination)
    query = parse_qs(parts.query, keep_blank_values=True)
    # Aviso anterior nunca sobrevive a uma nova escrita: `lido` e `falha` são
    # reescritos por esta chamada, não acumulados na query.
    for key in ("lido", "falha"):
        query.pop(key, None)
    for key, value in params.items():
        query[key] = [value]
    target = parts.path or "/"
    merged = urlencode(query, doseq=True)
    if merged:
        target = f"{target}?{merged}"
    if anchor:
        target = f"{target}#{anchor}"
    response = redirect(target)
    # 303 See Other: o navegador troca o POST por um GET, e um F5 não repete a
    # escrita. `redirect()` sozinho devolve 302, que alguns clientes mantêm
    # como POST.
    response.status_code = 303
    return response


@require_POST
def mark_alert_read(request, alert_id):
    """Marca UM alerta do titular como lido — escrita por formulário SSR (CSRF).

    O identificador é validado aqui antes de qualquer chamada: alerta que não é
    UUID não vira requisição à API. `retorno` é o caminho de origem, limitado
    por `safe_next_path` ao próprio host. A resposta é sempre 303 (PRG), com
    `lido=1`/`lido=0` derivado do `changed` da API ou `falha=<estado>` quando a
    escrita não aconteceu — a tela nunca anuncia leitura que a API não gravou.
    """
    destination = safe_next_path(request.POST.get("retorno"))
    try:
        canonical = str(uuid.UUID(alert_id))
    except (AttributeError, TypeError, ValueError):
        return _back(destination, {"falha": "invalid"})
    try:
        result = api_client.mark_price_alert_read(canonical)
    except api_client.ApiError as exc:
        return _back(
            destination,
            {"falha": dashboard.error_kind(exc)},
            anchor=f"alerta-{canonical}",
        )
    changed = bool(result.get("changed"))
    return _back(
        destination,
        {"lido": "1" if changed else "0"},
        anchor=f"alerta-{canonical}",
    )


def _export_unavailable():
    """Falha da leitura não vira arquivo vazio: o titular precisa saber."""
    return HttpResponse(
        "A exportação não pôde ser gerada agora. Nenhum arquivo parcial foi "
        "entregue; tente de novo em alguns instantes.",
        status=503, content_type="text/plain; charset=utf-8",
    )


@require_safe
def export_prices(request):
    """Entrega o arquivo de exportação do titular (LGPD art. 18, V).

    O BFF não monta o arquivo: pede à API com o bearer da sessão e devolve os
    bytes com `Content-Disposition: attachment`. Nada de link público, nada de
    URL assinada — o arquivo sai na sessão de quem pediu.
    """
    import datetime as _dt

    formato = request.GET.get("formato", "csv")
    if formato not in ("csv", "json", "ndjson"):
        formato = "csv"
    try:
        conteudo, tipo = api_client.export_price_refs(
            formato, request.GET.get("de"), request.GET.get("ate"))
    except api_client.ApiUnauthorized:
        return redirect("shell:login")
    except api_client.ApiUnavailable:
        return _export_unavailable()
    except api_client.ApiError:
        return _export_unavailable()

    resposta = HttpResponse(conteudo, content_type=tipo)
    dia = _dt.date.today().isoformat()
    resposta["Content-Disposition"] = (
        f'attachment; filename="home-shopper-precos-{dia}.{formato}"')
    resposta["Cache-Control"] = "no-store"
    return resposta

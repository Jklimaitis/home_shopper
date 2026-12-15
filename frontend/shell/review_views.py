"""Tela 4 — fila de revisão (staging). O navegador recebe HTML; a API é lida aqui.

Fronteira (P10/P11 + contrato G13):

* o navegador nunca chama a API: nenhuma URL da API, nenhum bearer e nenhum
  `fetch` aparecem no documento. O token é do processo do servidor;
* a decisão e a consolidação são **formulários SSR com CSRF**. Nenhum JS novo:
  o botão escolhido vira o campo `decision` do formulário, e o BFF traduz para
  o `PATCH`/`POST` da API. Sem JS novo, sem `fetch`, sem ação em massa;
* a fila é renderizada na ordem que o servidor entrega. O cabeçalho da nota
  (loja, totais, divergência) vem da **fila**, nunca do detalhe;
* os bloqueios da consolidação vêm de `GET .../consolidation`. Esta view não
  reimplementa `header_blockers`: se o resumo não puder ser lido, o CTA fica
  desabilitado e a tela diz por quê;
* cada estado é distinto: fila vazia, carregando, API indisponível (503),
  credencial recusada (401 → novo login), nota de outro titular (403 opaco),
  nota/linha inexistente (404), estado não revisável (409) e payload inválido
  (422). Nenhum erro de API vira tela vazia.
"""
from __future__ import annotations

import uuid
from urllib.parse import urlencode

from django.conf import settings
from django.http import StreamingHttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe

from . import api_client, review_queue, session_context, session_middleware
from .views import SCREENS

DECISIONS = ("CONFIRMED", "NO_MATCH", "SKIPPED")
MAX_REASON = 1000


class InvalidDecision(Exception):
    """Payload do formulário recusado antes de qualquer escrita (422)."""


def _base_context(label: str) -> dict:
    return {
        "page": {"label": label},
        "screens": SCREENS,
        "current_screen": "review",
        "query": "",
        "connected": True,
        "nav_hint": "Revisão de notas lendo a API no servidor",
    }


def _error_state(kind: str, retry_url: str) -> dict:
    """Um dicionário por estado de erro. Textos distintos, nenhum dado inventado."""
    states = {
        "unavailable": {
            "title": "A revisão está indisponível",
            "badge": "API indisponível",
            "badge_class": "review-state--attention",
            "message": (
                "A API do home_shopper não respondeu (indisponibilidade 503 ou tempo esgotado). "
                "Nenhuma nota é exibida quando a fila não pôde ser lida."
            ),
            "hint": "Tente novamente em alguns instantes. A tela não guarda fila antiga para preencher a lacuna.",
            "retry_label": "Tentar novamente",
        },
        "unauthorized": {
            "title": "Sessão encerrada — é preciso entrar novamente",
            "badge": "401 · sem credencial válida",
            "badge_class": "review-state--critical",
            "message": (
                "A API recusou a credencial do servidor (401). A fila de revisão é do titular autenticado, "
                "e a credencial desta sessão não é mais válida."
            ),
            "hint": "Entre novamente para reabrir a sessão do servidor e recarregue esta página.",
            "retry_label": "Já entrei, recarregar",
        },
        "forbidden": {
            "title": "Esta nota não está disponível para você",
            "badge": "403 · fora da autoridade do titular",
            "badge_class": "review-state--critical",
            "message": (
                "A API respondeu 403: a nota não existe para este titular **ou** pertence a outro. "
                "O corpo é o mesmo nos dois casos de propósito — a tela não tenta adivinhar qual é."
            ),
            "hint": "Volte à fila do seu titular. Nenhuma decisão foi gravada.",
            "retry_label": "Voltar à fila",
        },
        "not_found": {
            "title": "Nota ou linha não encontrada",
            "badge": "404",
            "badge_class": "review-state--attention",
            "message": (
                "A API não conhece este identificador de nota (ou a linha não pertence a esta nota). "
                "Nada é exibido em vez de uma nota inventada."
            ),
            "hint": "Volte à fila e abra uma nota que esteja em revisão.",
            "retry_label": "Voltar à fila",
        },
        "conflict": {
            "title": "A nota não aceita esta operação agora",
            "badge": "409 · estado não revisável",
            "badge_class": "review-state--attention",
            "message": (
                "A API recusou a operação pelo estado atual da nota: linha já decidida, linha descartada, "
                "nota fora da revisão, vínculo incoerente ou consolidação bloqueada."
            ),
            "hint": "Recarregue a nota para ver o estado atual antes de decidir de novo.",
            "retry_label": "Recarregar a nota",
        },
        "invalid": {
            "title": "Pedido inválido para a API",
            "badge": "422",
            "badge_class": "review-state--attention",
            "message": "A API recusou o payload enviado pelo servidor (422). Nenhuma decisão foi gravada.",
            "hint": "Volte à nota e refaça a decisão pelos campos do formulário.",
            "retry_label": "Voltar à nota",
        },
    }
    state = dict(states[kind])
    state["retry_url"] = retry_url
    return state


def _status_for(kind: str) -> int:
    return {
        "unavailable": 503,
        "unauthorized": 401,
        "forbidden": 403,
        "not_found": 404,
        "conflict": 409,
        "invalid": 422,
    }[kind]


def _kind_for(exc: api_client.ApiError) -> str:
    if isinstance(exc, api_client.ApiUnauthorized):
        return "unauthorized"
    if isinstance(exc, api_client.ApiForbidden):
        return "forbidden"
    if isinstance(exc, api_client.ApiNotFound):
        return "not_found"
    if isinstance(exc, api_client.ApiConflict):
        return "conflict"
    if isinstance(exc, api_client.ApiInvalidRequest):
        return "invalid"
    return "unavailable"


def canonical_uuid(raw: str) -> str | None:
    """UUID canônico ou `None`: id que não é UUID é 404, não 500 nem 422."""
    try:
        return str(uuid.UUID(str(raw)))
    except (AttributeError, TypeError, ValueError):
        return None


def detail_url(receipt_id: str) -> str:
    return f"/review/{receipt_id}/"


def _queue_url() -> str:
    return "/review/"


def _queue_payload() -> list[dict]:
    return api_client.list_staging_receipts()


def _header_of(receipts: list[dict], receipt_id: str) -> dict | None:
    """A linha da fila desta nota — a fonte do cabeçalho (nunca o detalhe)."""
    for receipt in receipts:
        if str(receipt.get("staging_receipt_id")) == str(receipt_id):
            rows = review_queue.queue_rows([receipt])
            return rows[0]
    return None


def _preview_or_error(receipt_id: str) -> tuple[dict | None, str]:
    """Resumo da consolidação. Falha aqui NÃO apaga a tela: vira estado parcial."""
    try:
        return api_client.fetch_consolidation_preview(receipt_id), ""
    except api_client.ApiError as exc:
        return None, (
            "O resumo da consolidação não pôde ser lido "
            f"({type(exc).__name__}). Sem ele a tela não sabe o que bloqueia a nota e "
            "por isso não habilita o CTA."
        )


def _detail_context(
    *,
    receipt: dict | None,
    receipt_id: str,
    lines_payload: dict | None,
    preview: dict | None,
    preview_error: str = "",
    banner: dict | None = None,
    form_error: str = "",
    out_of_queue: bool = False,
) -> dict:
    payload = lines_payload if isinstance(lines_payload, dict) else {}
    linhas = payload.get("lines") or []
    receipt_ok = not out_of_queue and receipt is not None
    # Linha "não é nenhum" é o que a curadoria resolve: sem ela, a nota não tem
    # item aprovado e o CTA de consolidar fica desabilitado. O número abaixo é
    # o que liga esta nota à tela de curadoria.
    sem_correspondencia = sum(
        1 for linha in linhas if str(linha.get("review_state") or "") == "NO_MATCH"
    )
    return {
        "receipt": receipt,
        "receipt_id": receipt_id,
        "progress": review_queue.progress_block(payload.get("progress")),
        "no_match_lines": sem_correspondencia,
        "lines": review_queue.line_rows(
            linhas, receipt_in_review=receipt_ok
        ),
        "bulk_confirm": review_queue.bulk_confirm_block(
            linhas, receipt_in_review=receipt_ok
        ),
        "consolidation": review_queue.consolidation_block(preview, error_text=preview_error),
        "banner": banner,
        "form_error": form_error,
        "out_of_queue": out_of_queue,
    }


# ── Fila ────────────────────────────────────────────────────────────────────


@require_safe
def queue(request):
    """`GET /staging/receipts` — a fila já ordenada pelo servidor."""
    if settings.PROGRESSIVE_LOADING:
        response = StreamingHttpResponse(
            _stream_queue(request), content_type="text/html; charset=utf-8"
        )
        response["Cache-Control"] = "no-store"
        return response

    context = _base_context("Revisão de notas")
    try:
        receipts = _queue_payload()
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        context.update(state="error", error=_error_state(kind, request.get_full_path()))
        return render(request, "pages/review_queue.html", context, status=_status_for(kind))
    context.update(
        state="results" if receipts else "empty",
        rows=review_queue.queue_rows(receipts),
        receipt_count=len(receipts),
    )
    return render(request, "pages/review_queue.html", context)


def _queue_body() -> dict:
    try:
        receipts = _queue_payload()
    except api_client.ApiError as exc:
        return {
            "state": "error",
            "error": _error_state(_kind_for(exc), _queue_url()),
        }
    return {
        "state": "results" if receipts else "empty",
        "rows": review_queue.queue_rows(receipts),
        "receipt_count": len(receipts),
    }


def _stream_queue(request):
    """Esqueleto antes da leitura da API; fila depois. Sem `<script>`."""
    context = _base_context("Revisão de notas")
    yield render_to_string("components/document_head.html", context, request=request)
    yield render_to_string("components/document_main_open.html", context, request=request)
    yield render_to_string("components/review_queue_intro.html", context, request=request)
    yield render_to_string("components/review_body_open.html", context, request=request)
    yield render_to_string("components/review_loading.html", context, request=request)
    try:
        body = _queue_body()
    except Exception:  # noqa: BLE001 — a resposta já começou; nunca deixar o documento pela metade
        body = {"state": "error", "error": _error_state("unavailable", _queue_url())}
    yield render_to_string("components/review_queue_body.html", body, request=request)
    yield render_to_string("components/review_body_close.html", context, request=request)
    yield render_to_string("components/document_main_close.html", context, request=request)


# ── Detalhe da nota (revisão + etapa de confirmação) ────────────────────────


def _search_panel_for(request, line: dict) -> dict | None:
    """Painel de busca do catálogo nesta linha, quando `?buscar=<uuid>` pediu.

    O termo vem de `?q=`; abaixo do mínimo a tela explica em vez de chamar a
    API. Falha de leitura vira painel em erro — a linha continua pendente e o
    resto da página continua de pé.
    """
    term = (request.GET.get("q") or "").strip()[:80]
    if len(term) < review_queue.SEARCH_MIN_CHARS:
        return review_queue.search_panel(None, term=term)
    try:
        payload = api_client.search_catalog_options(term)
    except api_client.ApiError as exc:
        return review_queue.search_panel(
            None,
            term=term,
            error=(
                "A busca do catálogo não pôde ser lida "
                f"({type(exc).__name__}). Nada foi alterado: a linha continua pendente."
            ),
        )
    return review_queue.search_panel(payload, term=term)


def attach_search(request, built: dict) -> None:
    """Abre a busca do catálogo na linha pedida por `?buscar=<uuid>`.

    Só uma linha abre por vez — o formulário de decisão continua sendo de uma
    linha por vez, e dois formulários abertos na mesma página confundiriam qual
    vínculo está em jogo.
    """
    for line in built["lines"]:
        line["search"] = None
    raw_line = (request.GET.get("buscar") or "").strip()
    if not raw_line:
        return
    line_id = canonical_uuid(raw_line)
    if line_id is None:
        return
    for line in built["lines"]:
        if line["id"] == line_id:
            # Linha que não aceita decisão não abre busca: a API recusaria o
            # `PATCH`, e oferecer o que o servidor nega é o que a tela evita.
            if line["decidable"]:
                line["search"] = _search_panel_for(request, line)
            return


@require_safe
def detail(request, receipt_id):
    """Linhas da nota (revisão) + resumo da consolidação (confirmação)."""
    canonical = canonical_uuid(receipt_id)
    if canonical is None:
        context = _base_context("Revisão da nota")
        context.update(state="error", error=_error_state("not_found", _queue_url()))
        return render(request, "pages/review_detail.html", context, status=404)

    # O token é pedido ANTES de a resposta começar: na renderização progressiva
    # o corpo é gerado depois que o `process_response` do CSRF já rodou, e o
    # cookie só é enviado se o token já foi materializado. Sem isto, o formulário
    # sairia com um token que o navegador não tem — e todo POST seria 403.
    get_token(request)

    if settings.PROGRESSIVE_LOADING:
        response = StreamingHttpResponse(
            _stream_detail(request, canonical), content_type="text/html; charset=utf-8"
        )
        response["Cache-Control"] = "no-store"
        return response

    context = _base_context("Revisão da nota")
    built, kind = _load_detail(canonical)
    if built is None:
        context.update(state="error", error=_error_state(kind or "unavailable", _queue_url()))
        return render(request, "pages/review_detail.html", context, status=_status_for(kind or "unavailable"))
    attach_search(request, built)
    built["banner"] = _success_banner_from_query(request)
    context.update(built)
    return render(request, "pages/review_detail.html", context)


def _load_detail(receipt_id: str) -> tuple[dict | None, str | None]:
    """Lê fila (cabeçalho), linhas e resumo. Devolve `(contexto, erro)`."""
    try:
        receipts = _queue_payload()
    except api_client.ApiError as exc:
        return None, _kind_for(exc)

    header = _header_of(receipts, receipt_id)
    try:
        lines_payload = api_client.fetch_receipt_lines(receipt_id)
    except api_client.ApiError as exc:
        return None, _kind_for(exc)

    preview, preview_error = _preview_or_error(receipt_id)
    return (
        _detail_context(
            receipt=header,
            receipt_id=receipt_id,
            lines_payload=lines_payload,
            preview=preview,
            preview_error=preview_error,
            out_of_queue=header is None,
        ),
        None,
    )


def _stream_detail(request, receipt_id):
    context = _base_context("Revisão da nota")
    yield render_to_string("components/document_head.html", context, request=request)
    yield render_to_string("components/document_main_open.html", context, request=request)
    yield render_to_string("components/review_detail_intro.html", context, request=request)
    yield render_to_string("components/review_body_open.html", context, request=request)
    yield render_to_string("components/review_loading.html", context, request=request)
    try:
        built, kind = _load_detail(receipt_id)
    except Exception:  # noqa: BLE001 — a resposta já começou; nunca deixar o documento pela metade
        built, kind = None, "unavailable"
    # O 401 pode chegar depois de o cabeçalho ter saído: encerra a sessão no
    # depósito para a próxima requisição pedir login em vez de repetir a falha.
    if session_context.reauth_requested():
        session_middleware.terminate_streaming_session()
    if built is None:
        body = {"state": "error", "error": _error_state(kind or "unavailable", _queue_url())}
        yield render_to_string("components/review_error.html", body, request=request)
    else:
        built["state"] = "result"
        attach_search(request, built)
        built["banner"] = _success_banner_from_query(request)
        yield render_to_string("components/review_detail_body.html", built, request=request)
    yield render_to_string("components/review_body_close.html", context, request=request)
    yield render_to_string("components/document_main_close.html", context, request=request)


# ── Decisão por linha (formulário SSR → PATCH na API) ───────────────────────


def _parse_uuid_field(raw: str, field_label: str) -> str:
    canonical = canonical_uuid((raw or "").strip())
    if canonical is None:
        raise InvalidDecision(
            f"{field_label} precisa ser um identificador válido (UUID) para vincular a linha."
        )
    return canonical


def _decision_payload(request) -> dict:
    """Traduz o formulário em um payload discriminado — sem completar nada.

    O navegador manda `decision` (o botão clicado) e, conforme a decisão, o
    candidato escolhido, os ids digitados ou o motivo. Nenhum campo ausente é
    preenchido aqui: ou a pessoa informou, ou a API recusa (422/409).
    """
    decision = (request.POST.get("decision") or "").strip()
    if decision not in DECISIONS:
        raise InvalidDecision(
            "Escolha uma das três decisões: confirmar a seleção, não é nenhum, ou pular."
        )

    if decision == "SKIPPED":
        return {"decision": "SKIPPED"}

    if decision == "NO_MATCH":
        reason = (request.POST.get("reason") or "").strip()
        if not reason:
            raise InvalidDecision(
                "“Não é nenhum” precisa de um motivo: é o que separa a decisão de uma linha nunca revisada."
            )
        if len(reason) > MAX_REASON:
            raise InvalidDecision(f"O motivo pode ter no máximo {MAX_REASON} caracteres.")
        return {"decision": "NO_MATCH", "reason": reason}

    # CONFIRMED: o candidato escolhido (par de ids da resposta) ou o par digitado.
    candidate = (request.POST.get("candidate") or "").strip()
    if candidate:
        product_raw, _, presentation_raw = candidate.partition("|")
        product_id = _parse_uuid_field(product_raw, "O produto do candidato")
        presentation_id = _parse_uuid_field(presentation_raw, "A apresentação do candidato")
        return {
            "decision": "CONFIRMED",
            "product_id": product_id,
            "presentation_id": presentation_id,
        }

    product_raw = (request.POST.get("product_id") or "").strip()
    presentation_raw = (request.POST.get("presentation_id") or "").strip()
    if not product_raw and not presentation_raw:
        raise InvalidDecision(
            "Confirme com um candidato selecionado ou informe produto e apresentação. "
            "A tela não escolhe um vínculo por você."
        )
    return {
        "decision": "CONFIRMED",
        "product_id": _parse_uuid_field(product_raw, "O produto"),
        "presentation_id": _parse_uuid_field(presentation_raw, "A apresentação"),
    }


def _decision_result(
    *, receipt_id: str, lines_payload: dict, banner: dict, form_error: str = ""
) -> dict:
    """Contexto do detalhe renderizado a partir da RESPOSTA da escrita.

    `progress`/`lines` vêm do corpo do `PATCH`: a tela não recalcula contador
    nenhum. O resumo da consolidação é a leitura da etapa de confirmação e por
    isso é lido de novo (os bloqueios podem ter mudado com a decisão).
    """
    try:
        receipts = _queue_payload()
        header = _header_of(receipts, receipt_id)
        header_error = None
    except api_client.ApiError:
        header, header_error = None, True
    preview, preview_error = _preview_or_error(receipt_id)
    built = _detail_context(
        receipt=header,
        receipt_id=receipt_id,
        lines_payload=lines_payload,
        preview=preview,
        preview_error=preview_error,
        banner=banner,
        form_error=form_error,
        out_of_queue=header is None and not header_error,
    )
    return built


def _render_detail(request, built: dict, *, status: int = 200):
    context = _base_context("Revisão da nota")
    context.update(built)
    return render(request, "pages/review_detail.html", context, status=status)


def _error_page(request, kind: str, retry_url: str):
    context = _base_context("Revisão da nota")
    context.update(state="error", error=_error_state(kind, retry_url))
    return render(request, "pages/review_detail.html", context, status=_status_for(kind))


@require_POST
def decide(request, receipt_id, line_id):
    """Uma decisão explícita por linha; a resposta da API substitui o estado."""
    canonical_receipt = canonical_uuid(receipt_id)
    canonical_line = canonical_uuid(line_id)
    if canonical_receipt is None or canonical_line is None:
        return _error_page(request, "not_found", _queue_url())

    try:
        payload = _decision_payload(request)
    except InvalidDecision as exc:
        # Erro de formulário: a nota é lida de novo e o aviso aparece junto ao
        # card da linha — nada é enviado à API.
        built, kind = _load_detail(canonical_receipt)
        if built is None:
            return _error_page(request, kind or "unavailable", _queue_url())
        built["form_error"] = str(exc)
        built["error_line_id"] = canonical_line
        return _render_detail(request, built, status=422)

    try:
        lines_payload = api_client.decide_line(canonical_receipt, canonical_line, payload)
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        built, load_error = _load_detail(canonical_receipt)
        if built is None:
            return _error_page(request, load_error or "unavailable", _queue_url())
        built["banner"] = _refusal_banner(kind, exc)
        return _render_detail(request, built, status=_status_for(kind))

    # POST -> redirect -> GET (PRG). A resposta do PATCH já confirmou a
    # gravação; recarregar a página na URL da nota é o que impede o F5 de
    # reenviar a decisão e o que devolve a pessoa à linha, não ao topo.
    destination = reverse("shell:review_detail", args=[canonical_receipt])
    query = urlencode({"ok": str(payload.get("decision") or "")})
    response = redirect(f"{destination}?{query}#linha-{canonical_line}")
    # 303 See Other: o cliente troca o POST por um GET. `redirect()` sozinho
    # devolve 302, que alguns clientes reaproveitam como POST.
    response.status_code = 303
    return response


def _success_banner_from_query(request) -> dict | None:
    """Aviso de decisão gravada, lido de `?ok=<decisão>`.

    Depois de decidir, a resposta é um **redirect** para o detalhe (PRG): assim
    a página volta com a URL da nota — e não a da escrita —, o navegador fica na
    linha decidida (`#linha-<id>`) em vez do topo, e um F5 não reenvia o POST.
    O texto do aviso é derivado da decisão, o mesmo texto que o corpo do PATCH
    produzia.
    """
    decision = (request.GET.get("ok") or "").strip().upper()
    if decision == "REOPENED":
        return {
            "kind": "success",
            "state_class": "success",
            "state_label": "reaberta",
            "title": "Decisão desfeita",
            "message": (
                "A linha voltou a dever decisão. O vínculo anterior foi removido, o texto da "
                "decisão desfeita ficou registrado e a solicitação de catálogo, se existia, "
                "foi encerrada."
            ),
            "blockers": [],
        }
    if decision not in DECISIONS:
        return None
    return {
        "kind": "success",
        "state_class": "success",
        "state_label": "gravada",
        "title": "Decisão gravada",
        "message": _decision_message({"decision": decision}),
        "blockers": [],
    }


@require_POST
def reopen(request, receipt_id, line_id):
    """Desfaz UMA decisão de linha — ação do titular, com PRG igual à decisão."""
    canonical_receipt = canonical_uuid(receipt_id)
    canonical_line = canonical_uuid(line_id)
    if canonical_receipt is None or canonical_line is None:
        return _error_page(request, "not_found", _queue_url())

    try:
        api_client.reopen_line(canonical_receipt, canonical_line)
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        built, load_error = _load_detail(canonical_receipt)
        if built is None:
            return _error_page(request, load_error or "unavailable", _queue_url())
        built["banner"] = _refusal_banner(kind, exc)
        return _render_detail(request, built, status=_status_for(kind))

    destination = reverse("shell:review_detail", args=[canonical_receipt])
    response = redirect(f"{destination}?ok=REOPENED#linha-{canonical_line}")
    response.status_code = 303
    return response


def _banner_state(kind: str) -> tuple[str, str]:
    """Classe e rótulo curtos do aviso — texto escuro sobre fundo claro (AA)."""
    mapping = {
        "success": ("success", "gravada"),
        "unauthorized": ("critical", "401"),
        "forbidden": ("critical", "403"),
        "not_found": ("attention", "404"),
        "conflict": ("attention", "409"),
        "invalid": ("attention", "422"),
        "unavailable": ("attention", "503"),
    }
    return mapping.get(kind, ("neutral", kind))


def _decision_message(payload: dict) -> str:
    if payload["decision"] == "CONFIRMED":
        return (
            "A linha foi vinculada ao produto e à apresentação escolhidos e não deve mais decisão. "
            "O vínculo vale para esta nota; nada foi criado ou alterado no catálogo."
        )
    if payload["decision"] == "NO_MATCH":
        return (
            "A linha foi marcada como “não é nenhum”, com o motivo registrado. A API abre uma "
            "solicitação de catálogo — publicar é um ato de aprovação, fora desta tela."
        )
    return (
        "A linha foi adiada (SKIPPED). Pular grava e NÃO encerra a pendência: a linha continua "
        "devendo decisão e reaparece na próxima abertura da nota."
    )


def _refusal_banner(kind: str, exc: api_client.ApiError) -> dict:
    """A recusa do servidor, exibida como veio (texto e `blockers`)."""
    detail = exc.detail
    message = ""
    blockers: list[str] = []
    state_class, state_label = _banner_state(kind)
    if isinstance(detail, dict):
        message = str(detail.get("message") or "")
        raw_blockers = detail.get("blockers")
        if isinstance(raw_blockers, list):
            blockers = [str(item) for item in raw_blockers]
    elif isinstance(detail, str):
        message = detail
    titles = {
        "unauthorized": "Sessão encerrada — é preciso entrar novamente",
        "forbidden": "A nota não está sob a autoridade deste titular",
        "not_found": "Linha não encontrada nesta nota",
        "conflict": "A decisão foi recusada pelo estado atual",
        "invalid": "O servidor recusou o payload da decisão",
        "unavailable": "A API não respondeu",
    }
    return {
        "kind": kind,
        "title": titles.get(kind, "A decisão não foi gravada"),
        "message": message or "O servidor recusou a operação e não devolveu detalhe.",
        "blockers": blockers,
        "state_class": state_class,
        "state_label": state_label,
    }


@require_POST
def consolidate(request, receipt_id):
    """Consolidação da nota: etapa separada, com a recusa do servidor visível."""
    canonical_receipt = canonical_uuid(receipt_id)
    if canonical_receipt is None:
        return _error_page(request, "not_found", _queue_url())

    try:
        result = api_client.consolidate_receipt(canonical_receipt)
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        built, load_error = _load_detail(canonical_receipt)
        if built is None:
            return _error_page(request, load_error or "unavailable", _queue_url())
        built["banner"] = _refusal_banner(kind, exc)
        return _render_detail(request, built, status=_status_for(kind))

    # A resposta da consolidação é o fato; a leitura seguinte só atualiza
    # linhas/resumo (o detalhe é a fonte de `progress` e dos bloqueios).
    built, load_error = _load_detail(canonical_receipt)
    if built is None:
        return _error_page(request, load_error or "unavailable", _queue_url())
    built["banner"] = {
        "kind": "success",
        "state_class": "success",
        "state_label": "gravada",
        "title": "Consolidação concluída" if result.get("complete") else "Consolidação parcial gravada",
        "message": _consolidation_message(result),
        "blockers": [],
        "result": {
            "written": bool(result.get("written")),
            "status": result.get("status") or "",
            "consolidated_lines": result.get("consolidated_lines"),
            "pending_lines": result.get("pending_lines"),
            "complete": bool(result.get("complete")),
            "purchase_note_id": result.get("purchase_note_id") or "",
        },
    }
    return _render_detail(request, built)


@require_POST
def confirm_proposals(request, receipt_id):
    """Confirma em lote as sugestões do matcher (ação explícita do titular)."""
    canonical_receipt = canonical_uuid(receipt_id)
    if canonical_receipt is None:
        return _error_page(request, "not_found", _queue_url())

    try:
        result = api_client.confirm_proposals(canonical_receipt)
    except api_client.ApiError as exc:
        kind = _kind_for(exc)
        built, load_error = _load_detail(canonical_receipt)
        if built is None:
            return _error_page(request, load_error or "unavailable", _queue_url())
        built["banner"] = _refusal_banner(kind, exc)
        return _render_detail(request, built, status=_status_for(kind))

    built, load_error = _load_detail(canonical_receipt)
    if built is None:
        return _error_page(request, load_error or "unavailable", _queue_url())
    built["banner"] = {
        "kind": "success",
        "state_class": "success",
        "state_label": "gravada",
        "title": "Sugestões confirmadas",
        "message": _bulk_confirm_message(result),
        "blockers": [],
    }
    return _render_detail(request, built)


def _bulk_confirm_message(result: dict) -> str:
    confirmed = result.get("confirmed_lines")
    conflicts = result.get("conflict_lines") or 0
    remaining = result.get("remaining_pending_lines")
    parts = [
        f"{confirmed} linha(s) com sugestão do matcher foram confirmadas e deixaram de dever decisão."
        if confirmed else "Nenhuma linha foi confirmada."
    ]
    if conflicts:
        parts.append(
            f"{conflicts} linha(s) ficaram para revisão individual: a validação de medida não "
            "permitiu confirmar automaticamente."
        )
    if isinstance(remaining, int):
        parts.append(
            "Nenhuma linha segue pendente nesta nota."
            if remaining == 0
            else f"{remaining} linha(s) continuam pendentes (sem sugestão ou recusadas pela validação)."
        )
    parts.append("Nada foi criado ou alterado no catálogo; o vínculo pode ser reaberto.")
    return " ".join(parts)


def _consolidation_message(result: dict) -> str:
    consolidated = result.get("consolidated_lines")
    pending = result.get("pending_lines")
    note = result.get("purchase_note_id") or ""
    status = result.get("status") or ""
    parts = [
        f"Linhas na camada confiável desta nota: {consolidated}.",
        f"Linhas ainda devendo decisão: {pending}.",
        f"Status da nota: {status}.",
    ]
    if note:
        parts.append(f"Nota consolidada: {note}.")
    if not result.get("complete"):
        parts.append(
            "A nota NÃO é apresentada como concluída: só entra o que estava aprovado, e o resto "
            "continua em staging (ADR-0002, consolidação parcial)."
        )
    parts.append("Nada foi criado ou alterado no catálogo global.")
    return " ".join(parts)


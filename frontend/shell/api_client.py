"""Cliente da API do home_shopper, do lado do servidor (fronteira do BFF).

Nada daqui chega ao navegador: o navegador recebe apenas o HTML já renderizado.
A URL da API e o token Bearer vivem em `config/settings.py`, lidos do ambiente
do servidor, e nunca são interpolados em template, cookie ou resposta.

Os erros são tipados porque cada um vira um estado diferente na tela:
indisponibilidade (503), credencial recusada (401), recurso inexistente (404),
pedido inválido (422), fora da autoridade do titular (403) e conflito de estado
(409). Um erro genérico obrigaria a tela a adivinhar — e, na revisão, a
diferença entre 403 (não é sua nota) e 409 (a nota não aceita mais decisão) é
justamente o que a pessoa precisa ler.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid

from django.conf import settings

from . import session_context
from .client_origin import normalized_ip

__all__ = [
    "kind_for",
    "edit_product",
    "list_decided_requests",
    "rename_product",
    "link_catalog_request",
    "reject_catalog_request",
    "list_catalog_requests",
    "list_catalog_categories",
    "apply_catalog_request",
    "ApiConflict",
    "ApiEmailUnverified",
    "ApiError",
    "ApiExpiredLink",
    "ApiForbidden",
    "ApiInvalidRequest",
    "ApiNotFound",
    "ApiThrottled",
    "ApiUnauthorized",
    "ApiUnavailable",
    "consolidate_receipt",
    "decide_line",
    "reopen_line",
    "fetch_consolidation_preview",
    "fetch_family_alternatives",
    "fetch_coverage",
    "fetch_market_summary",
    "fetch_monthly_spend",
    "fetch_price_alerts",
    "fetch_price_movements",
    "fetch_product_prices",
    "fetch_receipt_lines",
    "fetch_store_detail",
    "list_brands",
    "list_catalog",
    "list_categories",
    "list_staging_receipts",
    "list_stores",
    "login",
    "mark_price_alert_read",
    "search_catalog_options",
    "upload_receipt",
    "whoami",
]


class ApiError(Exception):
    """Base dos erros da API. A mensagem é para log, nunca para a tela.

    `detail` guarda o campo `detail` do corpo do erro quando a API manda um
    (texto, ou objeto com `message`/`blockers`). A tela mostra esse conteúdo,
    não uma paráfrase: a recusa do servidor chega como o servidor escreveu.
    """

    def __init__(self, message: str, *, detail: object = None) -> None:
        super().__init__(message)
        self.detail = detail


class ApiUnavailable(ApiError):
    """A API não respondeu, demorou além do limite ou devolveu 5xx."""


class ApiUnauthorized(ApiError):
    """A API recusou a credencial da sessão (401)."""


class ApiForbidden(ApiError):
    """A nota não está sob a autoridade do titular (403).

    O corpo é opaco de propósito (contrato §2): o mesmo texto vale para "não
    existe" e para "é de outro titular". A tela não tenta adivinhar qual é.
    """


class ApiNotFound(ApiError):
    """O recurso pedido não existe (404)."""


class ApiConflict(ApiError):
    """O estado atual recusa a operação (409).

    Na revisão é o mais informativo dos erros: linha já decidida, linha
    descartada, nota fora da revisão, vínculo incoerente ou consolidação
    bloqueada. `detail` traz `blockers` quando o servidor os manda.
    """


class ApiInvalidRequest(ApiError):
    """A API recusou o payload (422 ou 400)."""


class ApiExpiredLink(ApiError):
    """Link de confirmação vencido (410). A conta continua sem confirmar."""


class ApiEmailUnverified(ApiForbidden):
    """Credencial correta, e-mail ainda não confirmado (403 em `/login`, db/031)."""


class ApiThrottled(ApiError):
    """O login foi limitado por tentativas (429). `retry_after` vem do header."""

    def __init__(self, message: str, *, detail: object = None, retry_after: int | None = None) -> None:
        super().__init__(message, detail=detail)
        self.retry_after = retry_after


def kind_for(exc: "ApiError") -> str:
    if isinstance(exc, ApiUnauthorized):
        return "unauthorized"
    if isinstance(exc, ApiNotFound):
        return "not_found"
    if isinstance(exc, ApiInvalidRequest):
        return "invalid"
    return "unavailable"


def _detail_of(raw: bytes) -> object:
    """O campo `detail` do corpo de erro, quando o corpo é JSON."""
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return payload.get("detail") if isinstance(payload, dict) else None


def _typed_error(status: int, path: str, detail: object = None, retry_after: int | None = None) -> ApiError:
    suffix = f" — {detail}" if isinstance(detail, str) and detail else ""
    if status == 400:
        return ApiInvalidRequest(f"400 em {path}{suffix}", detail=detail)
    if status == 401:
        return ApiUnauthorized(f"401 em {path}{suffix}", detail=detail)
    if status == 403:
        # O único 403 de credencial é o login de conta com e-mail não confirmado;
        # nos demais caminhos 403 continua sendo autoridade do titular.
        if path == "/login":
            return ApiEmailUnverified(f"403 em {path}{suffix}", detail=detail)
        return ApiForbidden(f"403 em {path}{suffix}", detail=detail)
    if status == 404:
        return ApiNotFound(f"404 em {path}{suffix}", detail=detail)
    if status == 409:
        return ApiConflict(f"409 em {path}{suffix}", detail=detail)
    if status == 410:
        return ApiExpiredLink(f"410 em {path}{suffix}", detail=detail)
    if status == 422:
        return ApiInvalidRequest(f"422 em {path}{suffix}", detail=detail)
    if status == 429:
        return ApiThrottled(f"429 em {path}{suffix}", detail=detail, retry_after=retry_after)
    return ApiUnavailable(f"{status} em {path}{suffix}", detail=detail)


# Sentinela para distinguir "não informado" (usa a sessão da requisição) de
# `None` explícito (chamada sem credencial, como o próprio login).
_UNSET = object()


def _request(
    method: str,
    path: str,
    *,
    params: dict | None = None,
    payload: dict | None = None,
    raw_body: bytes | None = None,
    content_type: str | None = None,
    timeout: float | None = None,
    token: object = _UNSET,
    client_ip: str | None = None,
) -> object:
    """Uma requisição à API. GET, PATCH e POST passam por aqui.

    A credencial padrão é o access token da sessão resolvida pelo middleware
    (contrato §4: o bearer vive só no processo do BFF). No preview sem sessão,
    cai no `API_TOKEN` de ambiente; em produção, sem sessão, vai sem credencial
    e a API responde 401 — o middleware já barra a tela antes disso.
    """
    url = f"{settings.API_BASE_URL}{path}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
    headers = {"Accept": "application/json"}
    origin = normalized_ip(client_ip)
    if origin is not None:
        headers["X-Forwarded-For"] = origin
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if raw_body is not None:
        body = raw_body
        headers["Content-Type"] = content_type or "application/octet-stream"
    used_session_token = False
    if token is _UNSET:
        token = session_context.current_token()
        used_session_token = bool(token)
        if not token:
            token = settings.API_TOKEN if settings.DEBUG else ""
    if token:
        # O bearer existe só neste processo. Não é assinado, não vai ao cliente.
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(
            request, timeout=timeout or settings.API_TIMEOUT_SECONDS
        ) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = _detail_of(exc.read())
        retry_after = None
        try:
            retry_after = int(exc.headers.get("Retry-After", ""))
        except (TypeError, ValueError):
            retry_after = None
        status = exc.code
        exc.close()
        if status == 401 and used_session_token:
            # Token vencido/inválido encerra a sessão; o middleware remove a
            # linha e o cookie e pede novo login (contrato §6).
            session_context.request_reauth()
        raise _typed_error(status, path, detail, retry_after) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ApiUnavailable(f"sem resposta de {path}: {type(exc).__name__}") from None
    if not raw:
        return {}
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ApiUnavailable(f"resposta não-JSON de {path}") from None


def _get(path: str, params: dict | None = None) -> object:
    return _request("GET", path, params=params)


def export_price_refs(formato: str = "csv", de: str | None = None,
                      ate: str | None = None) -> tuple[bytes, str]:
    """`GET /export/price-refs` — o arquivo do titular, cru.

    Não passa por `_request`: a resposta é arquivo, não JSON. O bearer continua
    sendo o da sessão resolvida pelo middleware; sem sessão, a API responde 401.
    """
    params = {"formato": formato}
    if de:
        params["de"] = de
    if ate:
        params["ate"] = ate
    url = f"{settings.API_BASE_URL}/export/price-refs?{urllib.parse.urlencode(params)}"
    token = session_context.current_token() or (settings.API_TOKEN if settings.DEBUG else "")
    headers = {"Accept": "*/*"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=settings.API_TIMEOUT_SECONDS) as resposta:
            tipo = resposta.headers.get("Content-Type", "application/octet-stream")
            return resposta.read(), tipo
    except urllib.error.HTTPError as exc:
        detail = _detail_of(exc.read())
        status = exc.code
        exc.close()
        if status == 401:
            session_context.request_reauth()
        raise _typed_error(status, "/export/price-refs", detail, None) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ApiUnavailable(f"sem resposta de /export/price-refs: {type(exc).__name__}") from None


def search_catalog_options(q: str, *, limit: int = 20) -> dict:
    """`GET /catalog/options` — pares produto+apresentação para o vínculo manual.

    A revisão decide `CONFIRMED` com dois identificadores; esta é a única
    leitura que devolve o par pronto, com nome, marca e o conteúdo declarado.
    Sem `q` de 2 caracteres ou mais a API recusa 422 — por isso a tela só chama
    a partir desse tamanho e mostra o que veio, sem completar nada.
    """
    text = (q or "").strip()
    if len(text) < 2:
        raise ApiInvalidRequest("A busca do catálogo exige ao menos 2 caracteres.")
    payload = _get("/catalog/options", {"q": text, "limit": limit})
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /catalog/options")
    return payload


def list_catalog(
    *,
    q: str | None = None,
    brand: str | None = None,
    brand_status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    """`GET /products` — descoberta do catálogo: `{page, products}`.

    Substitui `GET /products/search` na busca da Tela 2 porque só a descoberta
    aceita `brand` e `brand_status` no servidor: filtrar a lista já devolvida no
    template seria mentir sobre o catálogo. `brand` é igualdade exata sem
    diferenciar caixa (contrato `docs/api/2026-11-01-product-brand-contract.md`);
    `brand` vazio ou só com espaços é ausência de filtro — é assim que a opção
    "todas as marcas" chega —, então nada é enviado à API nesse caso.
    """
    params: dict[str, object] = {"limit": limit, "offset": offset}
    for key, value in (("q", q), ("brand", brand), ("brand_status", brand_status)):
        text = (value or "").strip()
        if text:
            params[key] = text
    payload = _get("/products", params)
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /products")
    return payload


def list_brands() -> list[dict]:
    """`GET /brands` — marcas distintas do catálogo com contagem de produtos.

    Lista crua (`{brand, product_count}`), já agrupada por grafia e ordenada pelo
    servidor: a tela não reordena nem reagrupa. Produto `sem_marca`/`pendente`
    não vira opção de filtro, porque não tem marca para filtrar.
    """
    payload = _get("/brands")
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


# ── Dashboard (Tela 1, contratos G03/G02/MOV/MKT/G11) ───────────────────────
# Cinco leituras independentes, cada uma com recorte PRÓPRIO declarado no corpo
# da resposta (P08 = A). O cliente não mistura parâmetro de um bloco no outro:
# `window_days` só vai para `/price-movements`; `end_month`/`months` só para
# `/spending/monthly`. Cobertura, alertas e resumo de mercado são lidos com o
# recorte padrão do servidor de propósito -- herdar a janela da lista de
# variação faria o bloco de limite mentir sobre o que contou.


def fetch_monthly_spend(months: int, end_month: str | None = None) -> dict:
    """`GET /spending/monthly` — gasto do titular por mês (G03).

    Sem `end_month`, o mês final é o da **última compra** do titular; nunca o
    mês corrente (P08 = A). `scope.anchor_source` diz qual dos dois valeu.
    """
    params: dict[str, object] = {"months": months}
    if end_month:
        params["end_month"] = end_month
    payload = _get("/spending/monthly", params)
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /spending/monthly")
    return payload


def fetch_price_movements(window_days: int, limit: int = 50) -> dict:
    """`GET /price-movements` — variação exata por (produto, loja, unidade) (MOV).

    A rota não classifica queda/alta/estável (P06 = A): entrega `var_pct` exato
    e declara a faixa em `scope.threshold_pct`. Quem classifica é a tela.
    """
    payload = _get("/price-movements", {"window_days": window_days, "limit": limit})
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /price-movements")
    return payload


def fetch_price_alerts(limit: int = 50) -> dict:
    """`GET /price-alerts` — alertas com loja, preço, unidade e data (G02)."""
    payload = _get("/price-alerts", {"limit": limit})
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /price-alerts")
    return payload


def mark_price_alert_read(alert_id: str) -> dict:
    """`POST /price-alerts/{id}/read` — o titular marca UM alerta como lido.

    A API é idempotente: chamar de novo devolve `200` com `changed = false` e
    nenhum efeito novo. Quem chama precisa olhar `changed` para não anunciar
    uma escrita que não aconteceu. `404` é opaco (alerta inexistente ou de
    outro titular) e `delivered_at` nunca é tocado — entrega e leitura são
    fatos diferentes (db/023 §5.4).
    """
    payload = _request("POST", f"/price-alerts/{alert_id}/read")
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada da leitura de alerta")
    return payload


def fetch_market_summary(limit: int = 50) -> dict:
    """`GET /market-summary` — preços por loja do mesmo produto/unidade (MKT).

    `median_price`/`min_price` só existem em `COMPARABLE`; fora disso vêm nulos
    (nunca zero) e a tela mostra o rótulo que a própria resposta declara.
    """
    payload = _get("/market-summary", {"limit": limit})
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /market-summary")
    return payload


def fetch_coverage() -> dict:
    """`GET /coverage` — cobertura de preço do recorte, em contadores (G11).

    É texto de limite (P02): conta quanto do recorte tem preço. Não é indicador
    de economia e não vem como percentual.
    """
    payload = _get("/coverage")
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /coverage")
    return payload


def fetch_family_alternatives(family_id: str, *, window_days: int,
                              as_of: str | None = None) -> dict:
    """`GET /families/{id}/alternatives` — alternativas de compra da família.

    Responde outra pergunta que a comparação por produto: "quais marcas
    equivalentes estão mais baratas". A família NÃO é o mesmo produto (a spec de
    equivalência mantém marca como identidade) e a tela diz isso.
    """
    params: dict[str, object] = {"window_days": window_days}
    if as_of:
        params["as_of"] = as_of
    payload = _get(f"/families/{family_id}/alternatives", params)
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /families/{id}/alternatives")
    return payload


# ── Revisão de notas (Tela 4, contrato G13) ─────────────────────────────────
# Leitura da fila e do detalhe, decisão por linha e consolidação da nota. A
# ordem da fila NÃO é reordenada aqui: o `ORDER BY` é do servidor
# (`abs(divergence_cents) DESC NULLS LAST, unmatched_lines DESC, issued_at DESC
# NULLS LAST`) e a tela herda exatamente o que recebe.


def list_staging_receipts() -> list[dict]:
    """`GET /staging/receipts` — a fila de revisão deste titular, já ordenada."""
    payload = _get("/staging/receipts")
    return payload if isinstance(payload, list) else []


def fetch_receipt_lines(receipt_id: str) -> dict:
    """`GET /staging/receipts/{id}/lines` — `progress` + `lines` da nota."""
    payload = _get(f"/staging/receipts/{receipt_id}/lines")
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /staging/receipts/{id}/lines")
    return payload


def fetch_consolidation_preview(receipt_id: str) -> dict:
    """`GET /staging/receipts/{id}/consolidation` — resumo e bloqueios REAIS.

    É a única fonte dos bloqueios (contrato §3.2): os mesmos que a consolidação
    aplica. A tela não reimplementa `header_blockers`.
    """
    payload = _get(f"/staging/receipts/{receipt_id}/consolidation")
    if not isinstance(payload, dict):
        raise ApiUnavailable(
            "resposta inesperada de /staging/receipts/{id}/consolidation"
        )
    return payload


def decide_line(receipt_id: str, line_id: str, decision: dict) -> dict:
    """`PATCH /staging/receipts/{id}/lines/{line_id}` — UMA decisão explícita.

    O payload é discriminado por `decision` e vem pronto do formulário; o
    cliente não completa campo nenhum por conta própria (nada de "as de
    confiança", nada de decisão inferida). A resposta é o detalhe inteiro.
    """
    payload = _request(
        "PATCH", f"/staging/receipts/{receipt_id}/lines/{line_id}", payload=decision
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada da decisão de linha")
    return payload


def reopen_line(receipt_id: str, line_id: str) -> dict:
    """`POST /staging/receipts/{id}/lines/{line}/reopen` — desfaz UMA decisão.

    Devolve o mesmo corpo de `GET .../lines`: a tela troca o estado que tem pelo
    que o servidor devolve. Recusa vem como 409 com o motivo (linha consolidada,
    sem decisão, nota fora da revisão).
    """
    payload = _request(
        "POST", f"/staging/receipts/{receipt_id}/lines/{line_id}/reopen"
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada da reabertura de linha")
    return payload


def consolidate_receipt(receipt_id: str) -> dict:
    """`POST /staging/receipts/{id}/consolidate` — etapa separada da decisão."""
    payload = _request("POST", f"/staging/receipts/{receipt_id}/consolidate")
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada da consolidação")
    return payload


def confirm_proposals(receipt_id: str) -> dict:
    """`POST /staging/receipts/{id}/confirm-proposals` — confirma em lote as
    sugestões do matcher (ação explícita do titular; linha sem sugestão fica).
    """
    payload = _request("POST", f"/staging/receipts/{receipt_id}/confirm-proposals")
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada da confirmação em lote")
    return payload


# ── Autenticação (contrato P10 §§3–4) ────────────────────────────────────────
# Só o login do BFF usa estas duas: `login` não carrega credencial de sessão e
# `whoami` é a confirmação do titular do access token recém-emitido.


def login(*, email: str, password: str, client_ip: str | None = None) -> dict:
    """`POST /login` — troca e-mail/senha pelos tokens. Nunca loga a senha."""
    payload = _request(
        "POST",
        "/login",
        payload={"email": email, "password": password},
        token=None,          # login não leva bearer de sessão
        client_ip=client_ip,
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /login")
    return payload


def register(*, name: str, email: str, password: str, invite: str | None = None,
             client_ip: str | None = None) -> dict:
    """`POST /register` — cria a conta pendente de confirmação (202).

    A resposta é a mesma exista ou não conta com esse e-mail: a tela não é
    oráculo de cadastro (db/031). Senha não é logada nem guardada aqui.

    `invite` é o código do convite (db/032). Sem ele a API responde 403 — o
    cadastro é fechado.
    """
    body = {"name": name, "email": email, "password": password}
    if invite:
        body["invite"] = invite
    payload = _request(
        "POST",
        "/register",
        payload=body,
        token=None,
        client_ip=client_ip,
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /register")
    return payload


def resend_verification(*, email: str, client_ip: str | None = None) -> dict:
    """`POST /register/resend` — novo link de confirmação (202, resposta opaca)."""
    payload = _request(
        "POST",
        "/register/resend",
        payload={"email": email},
        token=None,
        client_ip=client_ip,
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /register/resend")
    return payload


def verify_email(*, token: str) -> dict:
    """`POST /verify-email` — consome o token do link e confirma a conta."""
    payload = _request(
        "POST",
        "/verify-email",
        payload={"token": token},
        token=None,
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /verify-email")
    return payload


def upload_receipt(*, filename: str, content: bytes) -> dict:
    """`POST /receipts` — envia o PDF da consulta da SEFAZ como multipart.

    O corpo é montado aqui porque o projeto não usa biblioteca HTTP de
    terceiros: boundary aleatório, um campo (`file`) e o nome saneado (aspa e
    quebra de linha fora). O navegador nunca fala com a API; o bearer vem da
    sessão.

    Devolve `{receipt_id, store_name, issued_at, total_gross, ..., checks,
    warnings}`. `422` traz no `detail` a razão exata da recusa (por exemplo,
    soma das linhas que não fecha) — a tela mostra esse texto.
    """
    boundary = uuid.uuid4().hex
    safe_name = (filename or "nota.pdf").replace('"', "").replace("\r", "").replace("\n", "")
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    payload = _request(
        "POST",
        "/receipts",
        raw_body=head + content + tail,
        content_type=f"multipart/form-data; boundary={boundary}",
        timeout=settings.API_UPLOAD_TIMEOUT_SECONDS,
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada de /receipts")
    return payload


def whoami(token: str) -> str:
    """`GET /users` — o `user_id` que a API reconhece para este access token.

    A API devolve a lista com o próprio titular (`WHERE id = sub`). O BFF não
    decodifica `sub` para decidir identidade: quem confirma é a API, e o valor
    confirmado é o que vai para `sess.bff_session.user_id`.
    """
    payload = _request("GET", "/users", token=token)
    if not isinstance(payload, list) or not payload:
        raise ApiUnavailable("GET /users não devolveu o titular")
    first = payload[0]
    user_id = first.get("id") if isinstance(first, dict) else None
    if not isinstance(user_id, str) or not user_id:
        raise ApiUnavailable("GET /users devolveu titular sem id")
    return user_id

# ─── Curadoria do catálogo (tela de admin) ─────────────────────────────────
#
# Estas quatro chamadas só existem para o admin do catálogo. A autoridade é
# decidida na API (`require_catalog_admin`): o BFF não guarda lista de admin,
# senão haveria duas verdades sobre quem pode escrever no catálogo.

def list_catalog_requests(status: str = "OPEN") -> list:
    """`GET /catalog/requests` — pedidos abertos com a linha que os originou."""
    payload = _request("GET", "/catalog/requests", params={"status": status})
    if not isinstance(payload, list):
        raise ApiUnavailable("GET /catalog/requests não devolveu lista")
    return payload


def list_catalog_categories() -> list:
    """`GET /catalog/categories` — categorias e os eixos que cada uma declara."""
    payload = _request("GET", "/catalog/categories")
    if not isinstance(payload, list):
        raise ApiUnavailable("GET /catalog/categories não devolveu lista")
    return payload


def apply_catalog_request(request_id: str, curation: dict) -> dict:
    """`POST /catalog/requests/{id}/apply` — cria o produto e religa a linha."""
    payload = _request("POST", f"/catalog/requests/{request_id}/apply", payload=curation)
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada da curadoria")
    return payload


def list_decided_requests(receipt_id: str) -> list:
    """`GET /catalog/requests/decided` — o que a curadoria já aprovou nesta nota."""
    payload = _request("GET", "/catalog/requests/decided", params={"receipt_id": receipt_id})
    if not isinstance(payload, list):
        raise ApiUnavailable("GET /catalog/requests/decided nao devolveu lista")
    return payload


def edit_product(product_id: str, curation: dict) -> dict:
    """`POST /products/{id}/edit` — reescreve a curadoria inteira do produto."""
    payload = _request("POST", f"/products/{product_id}/edit", payload=curation)
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada do ajuste de produto")
    return payload


def rename_product(product_id: str, nome: str, marca: str | None) -> dict:
    """`POST /products/{id}/curation` — corrige nome canônico e marca."""
    payload = _request("POST", f"/products/{product_id}/curation",
                       payload={"nome": nome, "marca": marca})
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada do ajuste de produto")
    return payload


def link_catalog_request(request_id: str, product_id: str, presentation_id: str) -> dict:
    """`POST /catalog/requests/{id}/link` — o produto já existia.

    Fecha o pedido e religa a linha de origem no par informado. É o caminho das
    duplicatas: a mesma cobertura comprada em duas linhas não vira dois produtos.
    """
    payload = _request(
        "POST", f"/catalog/requests/{request_id}/link",
        payload={"product_id": product_id, "presentation_id": presentation_id},
    )
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada do vinculo de pedido")
    return payload


def reject_catalog_request(request_id: str, note: str) -> dict:
    """`POST /catalog/requests/{id}/reject` — fecha o pedido sem criar produto."""
    payload = _request("POST", f"/catalog/requests/{request_id}/reject", payload={"note": note})
    if not isinstance(payload, dict):
        raise ApiUnavailable("resposta inesperada da recusa de pedido")
    return payload


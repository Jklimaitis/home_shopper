"""Apresentação dos cinco payloads do Dashboard (Tela 1) — `/`.

Cada bloco da tela lê **uma** rota, com recorte próprio, e a tela não mistura
os recortes (P08 = A):

| Bloco | Rota | O que o bloco é |
|---|---|---|
| Gasto no período | `GET /spending/monthly` (G03) | série do titular, mês final ancorado na **última compra** |
| Variação de preço | `GET /price-movements` (MOV) | variação exata por (produto, loja, unidade) |
| Alertas | `GET /price-alerts` (G02) | loja, preço, unidade e data em campos |
| Comparações recentes | `GET /market-summary` (MKT) | preços registrados, loja a loja, no mesmo produto/unidade |
| Cobertura | `GET /coverage` (G11) | contadores de limite, em bloco próprio |

O que este módulo **não** faz:

* não calcula economia, desconto nem "quanto daria para economizar" (P02). O
  gasto é `amount_paid` somado pelo servidor e é exibido como **total**, nunca
  como preço por unidade;
* não recalcula média, mediana, mínimo nem melhor preço: o que a resposta traz
  em `median_price`/`min_price`/`stores[]` só ganha texto aqui;
* não transforma ausência em zero: mediana nula continua nula, variação sem par
  anterior continua sem classificação, e o texto é o rótulo da própria resposta;
* não reescreve a regra de recorte: `scope.label`, `window_rule`, `limit_rule`,
  `no_pair_label`, `no_comparable_label` e `mixed_units_label` são copiados
  **verbatim** da resposta.

O que é da camada de apresentação e por isso mora aqui:

* a **faixa de estabilidade de ±10%, inclusiva nos dois limites** (P06 = A),
  aplicada sobre `var_pct`, que é o número exato do servidor. `10,00%` é estável;
  `10,01%` não é. A regra vive em `comparison.stability`, um lugar só;
* preço **sempre** com unidade-base (`comparison.money` devolve `None` sem
  unidade, e a tela diz que não exibe preço sem unidade em vez de exibir um);
* mês como `MM/AAAA` e data como `DD/MM/AAAA`.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation

from .comparison import (  # noqa: F401 — reexportados para os templates de teste
    STABILITY_BAND_PCT,
    UNIT_LABELS,
    br_date,
    money,
    percent,
    stability,
)
from .store_detail import brl_total

# Textos de ausência que só existem quando a resposta não declara o seu. O
# rótulo da resposta sempre vence -- nenhum deles é regra de negócio da tela.
NO_BASE_FALLBACK = "sem base de preço no recorte"
NO_PAIR_FALLBACK = "sem observação anterior para comparar"
NO_VARIATION_BASE_FALLBACK = "a observação anterior não permite calcular variação"
NO_COMPARABLE_FALLBACK = "sem comparação entre lojas nesta unidade"

ALERT_TYPE_LABELS = {
    "PRICE_DROP": "alerta de queda",
    "PRICE_RISE": "alerta de alta",
    "BEST_PRICE": "alerta de melhor preço",
}

MARKET_STATE_LABELS = {
    "COMPARABLE": "comparável entre lojas",
    "SINGLE_STORE_OBSERVATION": "uma loja com observação",
    "MIXED_UNITS": "unidades diferentes",
}


def _int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _decimal(value: object) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _clean(value: object) -> str:
    return (value or "").strip() if isinstance(value, str) else ("" if value is None else str(value))


# ── Estados de erro ─────────────────────────────────────────────────────────
# Um dicionário por estado, e cada bloco acrescenta a sua própria consequência
# ("nenhum preço é exibido nesta lista"). O texto do estado nunca é genérico:
# 401 (credencial), 403 (autoridade), 404 (recorte), 422 (pedido) e 503
# (indisponibilidade) dizem coisas diferentes para quem lê a tela.

ERROR_STATES = {
    "unavailable": {
        "title": "Serviço de dados indisponível",
        "badge": "API indisponível",
        "badge_class": "badge--warning",
        "message": (
            "A API do home_shopper não respondeu (indisponibilidade 503 ou tempo esgotado). "
            "Este bloco fica vazio em vez de mostrar número antigo."
        ),
        "hint": "Tente novamente em alguns instantes.",
    },
    "unauthorized": {
        "title": "Sessão encerrada — é preciso entrar novamente",
        "badge": "401 · sem credencial válida",
        "badge_class": "badge--critical",
        "message": (
            "A API recusou a credencial do servidor (401). Os números desta visão geral são do "
            "titular autenticado, e a credencial desta sessão não é mais válida."
        ),
        "hint": "Entre novamente para reabrir a sessão do servidor e recarregue esta página.",
        "retry_label": "Já entrei, recarregar",
    },
    "forbidden": {
        "title": "Sem autorização para este dado",
        "badge": "403",
        "badge_class": "badge--attention",
        "message": "A API recusou o acesso ao recorte pedido (403). Nenhum dado de outro titular é exibido.",
        "hint": "Volte ao recorte padrão desta tela.",
    },
    "not_found": {
        "title": "Recorte não encontrado",
        "badge": "404",
        "badge_class": "badge--attention",
        "message": "A API não conhece o recorte pedido (404). Nada é exibido em vez de um bloco inventado.",
        "hint": "Volte ao recorte padrão desta tela.",
    },
    "invalid": {
        "title": "Pedido inválido para a API",
        "badge": "422",
        "badge_class": "badge--attention",
        "message": "A API recusou os parâmetros enviados pelo servidor (422). Nenhuma leitura foi feita.",
        "hint": "Volte ao recorte padrão desta tela.",
    },
    "conflict": {
        "title": "Estado do recorte impediu a leitura",
        "badge": "409",
        "badge_class": "badge--attention",
        "message": "A API recusou a leitura pelo estado atual do recorte (409).",
        "hint": "Recarregue a página.",
    },
}

ERROR_STATUSES = {
    "unavailable": 503,
    "unauthorized": 401,
    "forbidden": 403,
    "not_found": 404,
    "invalid": 422,
    "conflict": 409,
}


def error_state(kind: str, consequence: str, retry_url: str | None = None) -> dict:
    """Estado de erro de UM bloco, com a consequência própria dele."""
    state: dict[str, object] = dict(ERROR_STATES.get(kind, ERROR_STATES["unavailable"]))
    state["kind"] = kind if kind in ERROR_STATES else "unavailable"
    state["status"] = ERROR_STATUSES.get(str(state["kind"]), 503)
    state["message"] = f"{state['message']} {consequence}"
    state.setdefault("retry_label", "Tentar novamente")
    state["retry_url"] = retry_url or "/"
    return state


def error_kind(exc: Exception) -> str:
    """Tipo de erro do cliente -> estado da tela. Um lugar só decide."""
    from . import api_client

    if isinstance(exc, api_client.ApiUnauthorized):
        return "unauthorized"
    if isinstance(exc, api_client.ApiForbidden):
        return "forbidden"
    if isinstance(exc, api_client.ApiNotFound):
        return "not_found"
    if isinstance(exc, api_client.ApiInvalidRequest):
        return "invalid"
    if isinstance(exc, api_client.ApiConflict):
        return "conflict"
    return "unavailable"


# ── Meses e datas ───────────────────────────────────────────────────────────


def month_text(value: object) -> str:
    """`2026-07` -> `07/2026`. Qualquer outra forma volta como veio."""
    raw = _clean(value)
    parts = raw.split("-")
    if len(parts) == 2 and len(parts[0]) == 4 and len(parts[1]) == 2:
        return f"{parts[1]}/{parts[0]}"
    return raw


def _month_key(value: object) -> tuple[int, int] | None:
    raw = _clean(value)
    parts = raw.split("-")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    return int(parts[0]), int(parts[1])


def month_options(first_purchase_date: object, last_purchase_date: object) -> list[dict]:
    """Meses do histórico do titular, do mais recente para o mais antigo.

    O seletor do bloco de gasto só oferece meses em que o titular tem histórico
    declarado por `scope.first_purchase_date`/`last_purchase_date` -- o mesmo
    par que a API usa para ancorar. Sem histórico, nenhuma opção é inventada.
    """
    try:
        first = dt.date.fromisoformat(str(first_purchase_date))
        last = dt.date.fromisoformat(str(last_purchase_date))
    except (TypeError, ValueError):
        return []
    if last < first:
        return []
    options: list[dict] = []
    year, month = last.year, last.month
    while (year, month) >= (first.year, first.month):
        value = f"{year:04d}-{month:02d}"
        options.append({"value": value, "label": month_text(value)})
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return options


# ── Bloco 1: gasto no período (G03) ─────────────────────────────────────────


def spending_block(payload: dict, *, months: int, end_month: str | None) -> dict:
    """Gasto por período. O total é `amount_paid` somado -- nunca economia."""
    scope = payload.get("scope") or {}
    series = payload.get("months") or []
    first = _clean(scope.get("first_month"))
    last = _clean(scope.get("last_month"))
    anchor_source = _clean(scope.get("anchor_source"))
    anchor_month = _clean(scope.get("anchor_month"))

    if anchor_source == "END_MONTH":
        anchor_text = f"âncora no mês pedido no seletor ({month_text(anchor_month)})"
    elif anchor_source == "LAST_PURCHASE":
        anchor_text = f"âncora na última compra do titular ({month_text(anchor_month)})"
    else:
        anchor_text = "sem compra registrada para ancorar a série"

    history = ""
    first_purchase = br_date(scope.get("first_purchase_date"))
    last_purchase = br_date(scope.get("last_purchase_date"))
    if first_purchase and last_purchase:
        history = f"histórico do titular de {first_purchase} a {last_purchase}"

    zero_months = sum(1 for row in series if _decimal(row.get("amount_paid")) == 0)
    total_notes = _int(payload.get("total_notes"))

    rows = []
    for row in series:
        amount = brl_total(row.get("amount_paid"))
        notes = _int(row.get("note_count")) or 0
        rows.append(
            {
                "month_text": month_text(row.get("month")),
                "amount_text": amount,
                "notes_text": f"{notes} nota" if notes == 1 else f"{notes} notas",
                "zero": notes == 0,
            }
        )

    return {
        "state": "ok" if series else "empty",
        "scope_label": _clean(scope.get("label")),
        "scope_declared": bool(scope.get("label")),
        "anchor_text": anchor_text,
        "history_text": history,
        "anchor_source": anchor_source,
        "spend_rule": _clean(scope.get("spend_rule")),
        "currency_rule": _clean(scope.get("currency_rule")),
        "ordering_rule": _clean(scope.get("ordering_rule")),
        "total_text": brl_total(payload.get("total_amount_paid")),
        "total_notes": total_notes,
        "total_notes_text": (
            "nenhuma nota no período" if not total_notes
            else ("1 nota no período" if total_notes == 1 else f"{total_notes} notas no período")
        ),
        "period_text": (
            f"{month_text(first)} a {month_text(last)}" if first and last else ""
        ),
        "zero_months": zero_months,
        "zero_text": (
            f"{zero_months} mês sem compra no período conta zero explícito"
            if zero_months == 1
            else (
                f"{zero_months} meses sem compra no período contam zero explícito"
                if zero_months
                else "todo mês do período tem compra"
            )
        ),
        "rows": rows,
        "row_count": len(rows),
        "params": {"months": months, "end_month": end_month or ""},
        "month_options": month_options(
            scope.get("first_purchase_date"), scope.get("last_purchase_date")
        ),
        "card": {
            "label": "Gasto no período",
            "value": brl_total(payload.get("total_amount_paid")),
            "emphasis": True,
            "secondary": (
                f"{month_text(first)} a {month_text(last)}"
                if first and last
                else "período sem compra registrada"
            ),
            "tertiary": (
                "total pago nas notas do período — não é preço por unidade"
            ),
        },
    }


# ── Bloco 2: variação de preço na janela (MOV, P06 = A) ─────────────────────


def _state_text(state: str, scope: dict) -> str:
    if state == "NO_PREVIOUS":
        return _clean(scope.get("no_pair_label")) or NO_PAIR_FALLBACK
    if state == "NO_VARIATION_BASE":
        return _clean(scope.get("no_variation_base_label")) or NO_VARIATION_BASE_FALLBACK
    if state == "COMPARED":
        return ""
    return "estado de variação que esta tela não sabe apresentar"


def movements_block(payload: dict, *, window_days: int) -> dict:
    """Variação por par/unidade: preço, data anterior, variação exata e faixa."""
    scope = payload.get("scope") or {}
    items = payload.get("movements") or []
    threshold = _decimal(scope.get("threshold_pct"))
    band = threshold if threshold is not None else STABILITY_BAND_PCT

    rows = []
    counts = {"drop": 0, "rise": 0, "stable": 0, "no_variation": 0}
    for item in items:
        unit = _clean(item.get("base_unit")).upper()
        price = money(item.get("price"), unit)
        previous = money(item.get("previous_price"), unit)
        variation = stability(item.get("var_pct"))
        if variation is None:
            counts["no_variation"] += 1
        elif variation["arrow"] == "down":
            counts["drop"] += 1
        elif variation["arrow"] == "up":
            counts["rise"] += 1
        else:
            counts["stable"] += 1
        state = _clean(item.get("state"))
        samples = _int(item.get("samples"))
        pair_units = _int(item.get("pair_unit_count")) or 1
        rows.append(
            {
                "product_name": _clean(item.get("product_name")) or "Produto sem nome no catálogo",
                "store_name": _clean(item.get("store_name")) or "Loja sem nome no catálogo",
                "unit_code": unit,
                "unit_long": UNIT_LABELS.get(unit, ("", "unidade não declarada"))[1],
                "price": price,
                "missing_price_text": (
                    "Preço não exibido: a resposta não trouxe a unidade-base deste item."
                    if price is None
                    else ""
                ),
                "observed_text": (
                    f"observação de {br_date(item.get('observed_at'))}"
                    if br_date(item.get("observed_at"))
                    else "sem data de observação"
                ),
                "previous": (
                    {
                        "price": previous,
                        "date_text": br_date(item.get("previous_observed_at")),
                        "text": (
                            f"antes {previous['full']} em {br_date(item.get('previous_observed_at'))}"
                            if previous and br_date(item.get("previous_observed_at"))
                            else ""
                        ),
                    }
                    if item.get("previous_price") is not None
                    else None
                ),
                "variation": variation,
                "state": state,
                "state_text": _state_text(state, scope),
                "samples_text": (
                    "1 amostra na janela" if samples == 1 else f"{samples} amostras na janela"
                )
                if samples is not None
                else "",
                "mixed_units": pair_units > 1,
                "mixed_text": (
                    "Este par tem mais de uma unidade na janela: nada é somado nem "
                    "calculado entre unidades."
                    if pair_units > 1
                    else ""
                ),
            }
        )

    returned = _int(scope.get("returned"))
    total = _int(scope.get("total"))
    return {
        "state": "ok" if rows else "empty",
        "scope_label": _clean(scope.get("label")),
        "scope_declared": bool(scope.get("label")),
        "window_rule": _clean(scope.get("window_rule")),
        "comparison_rule": _clean(scope.get("comparison_rule")),
        "threshold_rule": _clean(scope.get("threshold_rule")),
        "threshold_text": percent(band).replace("+", ""),
        "band_text": f"±{percent(band).replace('+', '')} inclusiva",
        "no_base_label": _clean(scope.get("no_base_label")) or NO_BASE_FALLBACK,
        "mixed_units_rule": _clean(scope.get("mixed_units_rule")),
        "rows": rows,
        "row_count": len(rows),
        "counts": counts,
        "total_pairs": total if total is not None else len(rows),
        "returned_pairs": returned if returned is not None else len(rows),
        "window_days": _int(scope.get("window_days")) or window_days,
        "has_more": bool(scope.get("has_more")),
        "card": {
            "label": "Variação de preço na janela",
            "value": f"{counts['drop']} queda(s) · {counts['rise']} alta(s) · {counts['stable']} estável(is)",
            "secondary": (
                f"{counts['drop'] + counts['rise'] + counts['stable']} de "
                f"{total if total is not None else len(rows)} par(es) classificados nesta página"
            ),
            "tertiary": f"faixa de estabilidade {percent(band).replace('+', '')} inclusiva, aplicada pela tela",
        },
    }


# ── Bloco 3: alertas (G02) ──────────────────────────────────────────────────


def alerts_block(payload: dict) -> dict:
    """Alertas do titular com loja, preço, unidade e data em campos."""
    scope = payload.get("scope") or {}
    items = payload.get("alerts") or []
    rows = []
    for item in items:
        unit = _clean(item.get("base_unit")).upper()
        price = money(item.get("price"), unit)
        variation = stability(item.get("var_pct"))
        alert_type = _clean(item.get("alert_type"))
        alert_id = _clean(item.get("id"))
        missing = _clean(item.get("structure_state")) == "PRICE_REF_MISSING" or price is None
        class_note = ""
        if (
            variation is not None
            and variation["label"] == "estável"
            and alert_type in ("PRICE_DROP", "PRICE_RISE")
        ):
            class_note = (
                "O alerta nasceu no limiar (|variação| ≥ 10%) e a faixa de ±10,00% "
                "inclusiva classifica esta variação como estável."
            )
        rows.append(
            {
                "id": alert_id,
                # A leitura é uma escrita por alerta, do titular, e só faz
                # sentido no alerta SEM leitura. Sem `id` (resposta sem o
                # campo) a linha não ganha botão: a tela não inventa alvo.
                "can_mark_read": bool(alert_id) and not bool(item.get("read")),
                "product_name": _clean(item.get("product_name")) or "Produto sem nome no catálogo",
                "type_text": ALERT_TYPE_LABELS.get(alert_type, "alerta de tipo não declarado"),
                "store_name": _clean(item.get("store_name")),
                "price": price,
                "unit_long": UNIT_LABELS.get(unit, ("", "unidade não declarada"))[1],
                "date_text": br_date(item.get("observed_at")),
                "variation": variation,
                "exact_text": percent(item.get("var_pct")),
                "read": bool(item.get("read")),
                "read_text": "lido" if item.get("read") else "sem leitura",
                "created_text": br_date(item.get("created_at")),
                "message": _clean(item.get("message")),
                "structure_missing": missing,
                "structure_label": _clean(scope.get("structure_missing_label")),
                "class_note": class_note,
            }
        )

    total = _int(scope.get("total"))
    unread = _int(scope.get("unread_total"))
    return {
        "state": "ok" if rows else "empty",
        "scope_label": _clean(scope.get("label")),
        "scope_declared": bool(scope.get("label")),
        "recut_rule": _clean(scope.get("recut_rule")),
        "ordering_rule": _clean(scope.get("ordering_rule")),
        "threshold_rule": _clean(scope.get("threshold_rule")),
        "threshold_text": percent(_decimal(scope.get("threshold_pct"))).replace("+", ""),
        "rows": rows,
        "row_count": len(rows),
        "total": total if total is not None else len(rows),
        "unread_total": unread if unread is not None else 0,
        "has_more": bool(scope.get("has_more")),
        "card": {
            "label": "Alertas de preço",
            "value": (
                f"{unread if unread is not None else 0} sem leitura"
            ),
            "secondary": (
                "nenhum alerta no recorte"
                if not total
                else (f"1 alerta no recorte" if total == 1 else f"{total} alertas no recorte")
            ),
            "tertiary": (
                f"limiar que gera alerta: |variação| ≥ {percent(_decimal(scope.get('threshold_pct'))).replace('+', '')}"
                if scope.get("threshold_pct") is not None
                else "limiar declarado pela API"
            ),
        },
    }


# ── Bloco 4: comparações recentes (MKT) ─────────────────────────────────────


def market_block(payload: dict) -> dict:
    """Preços registrados, loja a loja, no mesmo produto/unidade (P04 = A)."""
    scope = payload.get("scope") or {}
    coverage = payload.get("coverage") or {}
    prices = payload.get("prices") or []
    state_labels = {
        "SINGLE_STORE_OBSERVATION": _clean(scope.get("no_comparable_label")) or NO_COMPARABLE_FALLBACK,
        "MIXED_UNITS": _clean(scope.get("mixed_units_label")) or NO_COMPARABLE_FALLBACK,
    }

    rows = []
    for item in prices:
        unit = _clean(item.get("base_unit")).upper()
        state = _clean(item.get("state"))
        stores = []
        for store in item.get("stores") or []:
            stores.append(
                {
                    "store_name": _clean(store.get("store_name")) or "Loja sem nome no catálogo",
                    "price": money(store.get("price"), unit),
                    "date_text": br_date(store.get("observed_at")),
                    "samples_text": (
                        "1 amostra" if _int(store.get("samples")) == 1
                        else f"{_int(store.get('samples')) or 0} amostras"
                    ),
                }
            )
        rows.append(
            {
                "product_name": _clean(item.get("product_name")) or "Produto sem nome no catálogo",
                "unit_code": unit,
                "unit_long": UNIT_LABELS.get(unit, ("", "unidade não declarada"))[1],
                "state": state,
                "state_text": MARKET_STATE_LABELS.get(state, "estado não declarado"),
                "store_count": _int(item.get("store_count")) or len(stores),
                "stores": stores,
                "median": money(item.get("median_price"), unit),
                "min_price": money(item.get("min_price"), unit),
                "aggregate_text": state_labels.get(state, ""),
                "mixed": (_int(item.get("product_unit_count")) or 1) > 1,
            }
        )

    return {
        "state": "ok" if rows else "empty",
        "scope_label": _clean(scope.get("label")),
        "scope_declared": bool(scope.get("label")),
        "aggregate_rule": _clean(scope.get("aggregate_rule")),
        "mixed_units_rule": _clean(scope.get("mixed_units_rule")),
        "ordering_rule": _clean(scope.get("ordering_rule")),
        "no_base_label": _clean(scope.get("no_base_label")) or NO_BASE_FALLBACK,
        "no_comparable_label": _clean(scope.get("no_comparable_label")) or NO_COMPARABLE_FALLBACK,
        "mixed_units_label": _clean(scope.get("mixed_units_label")) or NO_COMPARABLE_FALLBACK,
        "coverage": {
            "stores": _int(coverage.get("stores_with_observation")),
            "products": _int(coverage.get("products_with_observation")),
            "observations": _int(coverage.get("observations_in_window")),
            "earliest_text": br_date(coverage.get("earliest_observation_date")),
            "latest_text": br_date(coverage.get("latest_observation_date")),
            "rule": _clean(coverage.get("coverage_rule")),
        },
        "rows": rows,
        "row_count": len(rows),
        "total": _int(scope.get("total")) or len(rows),
        "has_more": bool(scope.get("has_more")),
    }


# ── Bloco 5: cobertura (G11, P02) ───────────────────────────────────────────


def coverage_block(payload: dict) -> dict:
    """Cobertura como texto de limite, em bloco de recorte próprio (P08)."""
    scope = payload.get("scope") or {}
    products = payload.get("products") or {}
    stores = payload.get("stores") or {}
    observations = _int(payload.get("observations_in_window"))
    return {
        "state": "ok",
        "scope_label": _clean(scope.get("label")),
        "scope_declared": bool(scope.get("label")),
        "window_rule": _clean(scope.get("window_rule")),
        "stores_rule": _clean(scope.get("stores_rule")),
        "products_rule": _clean(scope.get("products_rule")),
        "products_covered": _int(products.get("covered")) or 0,
        "products_in_scope": _int(products.get("in_scope")) or 0,
        "stores_covered": _int(stores.get("covered")) or 0,
        "stores_in_scope": _int(stores.get("in_scope")) or 0,
        "observations": observations if observations is not None else 0,
        "earliest_text": br_date(payload.get("earliest_observation_date")),
        "latest_text": br_date(payload.get("latest_observation_date")),
        "no_base_label": _clean(payload.get("no_base_label")) or NO_BASE_FALLBACK,
        "limit_rule": _clean(payload.get("limit_rule")),
        "has_base": bool(observations),
    }


# ── Avisos da leitura de alerta (G-03) ──────────────────────────────────────
# A escrita é por alerta, do titular, e a resposta é um redirect (PRG): a tela
# volta com `?lido=1` (gravou agora), `?lido=0` (já estava lido — nada mudou)
# ou `?falha=<estado>`. Nenhum aviso promete mais do que o `changed` da API.

ALERT_READ_FLASH = {
    "read": {
        "kind": "success",
        "title": "Alerta marcado como lido",
        "message": (
            "O alerta desta linha ficou marcado como lido para o seu titular. A entrega não "
            "muda: entrega e leitura são fatos diferentes, e o registro de quando o alerta "
            "foi entregue continua o mesmo."
        ),
    },
    "already": {
        "kind": "success",
        "title": "O alerta já estava marcado como lido",
        "message": (
            "Nada foi reescrito. A rota de leitura é idempotente: ela só grava quando o "
            "alerta está sem leitura, e esta chamada não mudou nenhum campo."
        ),
    },
}

ALERT_READ_FAILURES = {
    "unavailable": {
        "kind": "unavailable",
        "title": "A leitura não foi gravada: API indisponível",
        "message": (
            "A API do home_shopper não respondeu (503 ou tempo esgotado). O alerta continua "
            "sem leitura; esta tela não marca nada por conta própria."
        ),
    },
    "unauthorized": {
        "kind": "unauthorized",
        "title": "A leitura não foi gravada: sessão encerrada",
        "message": (
            "A API recusou a credencial do servidor (401). O alerta continua sem leitura — "
            "entre novamente e repita a marcação."
        ),
    },
    "not_found": {
        "kind": "not_found",
        "title": "A leitura não foi gravada: alerta não encontrado",
        "message": (
            "A API respondeu 404: o alerta não existe para este titular ou pertence a outro. "
            "O corpo é o mesmo nos dois casos de propósito — a tela não tenta adivinhar qual é."
        ),
    },
    "invalid": {
        "kind": "invalid",
        "title": "A leitura não foi gravada: alerta inválido",
        "message": (
            "O identificador do alerta não é um UUID válido, então nada foi enviado à API. "
            "Recarregue a página para ver o estado atual dos alertas."
        ),
    },
    "conflict": {
        "kind": "conflict",
        "title": "A leitura não foi gravada",
        "message": (
            "A API recusou a operação pelo estado atual do alerta (409). Recarregue a página "
            "e repita a marcação no alerta que continua sem leitura."
        ),
    },
    "forbidden": {
        "kind": "forbidden",
        "title": "A leitura não foi gravada",
        "message": (
            "A API recusou a operação (403): este alerta está fora da autoridade do titular. "
            "Nenhuma linha foi marcada."
        ),
    },
}


# ── Montagem ────────────────────────────────────────────────────────────────


def build(
    *,
    payloads: dict[str, dict | None],
    errors: dict[str, str],
    months: int,
    end_month: str | None,
    window_days: int,
    retry_url: str,
    window_presets: tuple[int, ...] = (),
    preset_urls: dict[int, str] | None = None,
    flash: dict | None = None,
    return_url: str | None = None,
) -> dict:
    """Contexto de template da Tela 1. Cada bloco com o seu estado."""
    consequences = {
        "spending": "O gasto do período não é exibido.",
        "movements": "Nenhuma variação de preço é exibida nesta lista.",
        "alerts": "Nenhum alerta é exibido.",
        "market": "Nenhum preço comparado é exibido.",
        "coverage": "A cobertura do recorte não é exibida.",
    }

    built: dict[str, dict] = {}
    builders = {
        "spending": lambda payload: spending_block(
            payload, months=months, end_month=end_month
        ),
        "movements": lambda payload: movements_block(payload, window_days=window_days),
        "alerts": alerts_block,
        "market": market_block,
        "coverage": coverage_block,
    }
    for name, builder in builders.items():
        kind = errors.get(name)
        payload = payloads.get(name)
        if kind is not None or payload is None:
            built[name] = {
                "state": "error",
                "error": error_state(
                    kind or "unavailable", consequences[name], retry_url
                ),
                "card": None,
            }
            continue
        built[name] = builder(payload)

    # O formulário de leitura devolve o titular a ESTA visão, com os mesmos
    # filtros: o destino do POST é o caminho atual sem os avisos da leitura
    # (`lido`/`falha`), nunca um "/" fixo.
    if built["alerts"]["state"] != "error":
        built["alerts"]["return_url"] = return_url or retry_url

    ok_blocks = [name for name, block in built.items() if block["state"] != "error"]
    failed = [name for name, block in built.items() if block["state"] == "error"]
    page_error = None
    if not ok_blocks:
        # Nenhum bloco respondeu: a página inteira é o estado de erro do
        # primeiro que falhou (o 401 vale para todos, o 503 também).
        first = failed[0]
        page_error = built[first]["error"]

    cards = [
        built[name]["card"]
        for name in ("spending", "movements", "alerts")
        if built[name]["state"] == "ok" and built[name].get("card")
    ]

    presets = []
    for days in window_presets:
        presets.append(
            {
                "days": days,
                "label": f"{days} dias",
                "url": (preset_urls or {}).get(days, retry_url),
                "active": days == window_days,
            }
        )

    return {
        "blocks": built,
        "flash": flash,
        "spending": built["spending"],
        "movements": built["movements"],
        "alerts": built["alerts"],
        "market": built["market"],
        "coverage": built["coverage"],
        "cards": [card for card in cards if card],
        "state": "error" if page_error else "result",
        "page_error": page_error,
        "ok_blocks": ok_blocks,
        "failed_blocks": failed,
        "partial": bool(ok_blocks) and bool(failed),
        "params": {
            "months": months,
            "end_month": end_month or "",
            "window_days": window_days,
        },
        "months_choices": [
            {"value": value, "label": label, "selected": value == months}
            for value, label in ((6, "6 meses"), (12, "12 meses"), (24, "24 meses"))
        ],
        "window_presets": presets,
    }

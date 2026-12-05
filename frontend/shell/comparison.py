"""Apresentação do payload `ProductPrices` (G07) para a Tela 2.

O que este módulo NÃO faz: recalcular média, escolher vencedor ou classificar
movimento "de verdade". A média (P04) e o menor preço com todos os empates (P07)
são fatos da resposta da API — aqui eles só ganham texto. O que é da camada de
apresentação e por isso está aqui:

* a faixa de estabilidade de ±10%, inclusiva nos dois limites (P06), aplicada
  sobre `price_change_pct`, que é a variação assinada contra a observação
  anterior — número exato, sem classe vinda do servidor;
* o texto de unidade-base (`R$ 4,49/UN` e a forma longa "por unidade"), porque
  preço sem unidade não é preço comparável;
* o texto de cada estado, inclusive os que proíbem "melhor preço".
"""
from __future__ import annotations

import datetime as dt
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import brand as brand_mod

STABILITY_BAND_PCT = Decimal("10")
"""Faixa de estabilidade da P06. 10,00% é estável; 10,01% não é."""

UNIT_LABELS = {
    "UN": ("/UN", "por unidade"),
    "G": ("/G", "por grama"),
    "ML": ("/ML", "por mililitro"),
}
UNIT_DECIMALS = {"UN": 2, "G": 4, "ML": 4}

PRESET_LABELS = {7: "7 dias", 30: "30 dias", 90: "90 dias", 180: "180 dias", 365: "365 dias"}


def _decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def money(value: object, unit: str | None) -> dict | None:
    """Preço COM a unidade-base. Sem unidade não há preço: devolve None."""
    unit = (unit or "").upper()
    amount = _decimal(value)
    if amount is None or unit not in UNIT_LABELS:
        return None
    quantized = amount.quantize(Decimal(1).scaleb(-UNIT_DECIMALS[unit]), rounding=ROUND_HALF_UP)
    rendered = f"{quantized:,.{UNIT_DECIMALS[unit]}f}"
    rendered = rendered.replace(",", "\u00a0").replace(".", ",").replace("\u00a0", ".")
    suffix, long_form = UNIT_LABELS[unit]
    return {
        "value": f"R$ {rendered}",
        "unit": suffix,
        "full": f"R$ {rendered}{suffix}",
        "long_form": long_form,
        "unit_code": unit,
    }


def percent(value: object) -> str:
    """Percentual assinado em pt-BR: `+4,75%`, `−11,96%`, `0,00%`."""
    number = _decimal(value)
    if number is None:
        return ""
    rendered = f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}".replace(".", ",")
    if number > 0:
        return f"+{rendered}%"
    if number < 0:
        return f"\u2212{rendered[1:]}%"
    return f"{rendered}%"


def stability(value: object) -> dict | None:
    """Classificação de exibição da P06 — só existe com variação numérica."""
    number = _decimal(value)
    if number is None:
        return None
    if abs(number) <= STABILITY_BAND_PCT:
        return {"arrow": "flat", "label": "estável", "cls": "badge--price-stable", "exact": percent(number)}
    if number < 0:
        return {"arrow": "down", "label": "queda", "cls": "badge--price-drop", "exact": percent(number)}
    return {"arrow": "up", "label": "alta", "cls": "badge--price-rise", "exact": percent(number)}


def br_date(value: object) -> str:
    """Data no formato da tela. Aceita `date` ou a string ISO da API."""
    if value is None or value == "":
        return ""
    if isinstance(value, dt.datetime):
        return value.date().strftime("%d/%m/%Y")
    if isinstance(value, dt.date):
        return value.strftime("%d/%m/%Y")
    try:
        return dt.date.fromisoformat(str(value)).strftime("%d/%m/%Y")
    except ValueError:
        return ""


def _coverage(row: dict) -> tuple[str, str]:
    coverage = row.get("coverage")
    samples = int(row.get("samples") or 0)
    if coverage == "NO_OBSERVATIONS" or samples == 0:
        return ("Nenhuma observação nesta janela", "none")
    if coverage == "INSUFFICIENT" or samples == 1:
        return ("1 amostra na janela — cobertura insuficiente para tendência", "insufficient")
    return (f"{samples} amostras na janela", "ok")


def _missing_price_text(row: dict, status: str) -> str:
    if int(row.get("unit_count") or 0) > 1:
        return "Preço não atribuível: mais de uma unidade na janela"
    if status == "MIXED_UNITS" and row.get("fresh"):
        return "Preço não comparável nesta unidade"
    return "Preço não disponível nesta janela"


def _comparator_line(row: dict, others: list[dict], status: str) -> str:
    """Linha de "vs média". Só aparece com nº de comparadores e data (P04)."""
    count = int(row.get("comparator_store_count") or 0)
    change = _decimal(row.get("vs_comparator_mean_pct"))
    if status == "MIXED_UNITS":
        return "Sem média: unidades diferentes entre as lojas."
    if count <= 0 or change is None:
        return "Sem base de comparação: nenhuma outra loja com observação nesta janela."
    dates = [str(other.get("observed_at")) for other in others if other.get("observed_at")]
    newest = br_date(max(dates)) if dates else ""
    plural = "outra loja" if count == 1 else "outras lojas"
    line = f"{percent(change)} em relação à média de {count} {plural}"
    if newest:
        line = f"{line} · observação mais recente do comparador em {newest}"
    return line


def _status_block(status: str, comparison: dict, lines: list[dict], scope: dict) -> dict:
    units = sorted({line["unit_code"] for line in lines if line.get("unit_code")})
    if status == "COMPARISON":
        best_names = [line["store_name"] for line in lines if line["is_best"]]
        winner_price = money(comparison.get("lowest_price"), comparison.get("base_unit"))
        winner = ""
        if winner_price and best_names:
            tie = f" — empate entre {len(best_names)} lojas" if len(best_names) > 1 else ""
            winner = f"{winner_price['full']} em {', '.join(best_names)}{tie}"
        return {
            "title": "Comparação de preços",
            "badge": f"{int(comparison.get('fresh_store_count') or 0)} lojas com observação",
            "badge_class": "badge--best-price",
            "message": "Menor preço entre as lojas com observação nesta janela. Todas as lojas empatadas no menor preço aparecem destacadas.",
            "winner": winner,
            "winner_label": "Menor preço",
        }
    if status == "SINGLE_STORE_OBSERVATION":
        return {
            "title": "Observação de uma loja",
            "badge": "observação",
            "badge_class": "badge--store",
            "message": "Só uma loja tem observação nesta janela. Isto é um registro de preço, não um melhor preço: com um único candidato não há comparação.",
            "winner": "",
            "winner_label": "",
        }
    if status == "STORE_MADE":
        return {
            "title": "Produção da loja",
            "badge": "não comparável entre mercados",
            "badge_class": "badge--attention",
            "message": (
                "Este item é produzido pelo próprio mercado (rotisseria). O mesmo nome não "
                "significa a mesma composição em outra loja — muda peça, ingrediente e "
                "proporção. O histórico de preço aparece, mas não existe \"melhor preço\" "
                "entre mercados."
            ),
            "winner": "",
            "winner_label": "",
        }
    if status == "NO_FRESH_STORE":
        return {
            "title": "Sem preço fresco",
            "badge": "sem observação na janela",
            "badge_class": "badge--attention",
            "message": (
                f"Nenhuma loja do recorte tem observação desta janela de {scope['window_days']} dias "
                f"até {scope['as_of_text']}. Nenhum preço é exibido porque nenhum preço foi observado."
            ),
            "winner": "",
            "winner_label": "",
        }
    if status == "MIXED_UNITS":
        unit_text = " e ".join(units) if units else "unidades diferentes"
        ambiguous = any(int(line.get("unit_count") or 0) > 1 for line in lines)
        message = (
            f"As lojas com observação usam unidades-base diferentes ({unit_text}). "
            "Preços em unidades diferentes não são comparáveis, então nenhum menor preço e nenhuma média são calculados."
        )
        if ambiguous:
            message = (
                f"{message} Uma loja tem mais de uma unidade na janela e o preço dela não é atribuível a uma unidade só."
            )
        return {
            "title": "Unidades diferentes entre lojas",
            "badge": "unidades diferentes",
            "badge_class": "badge--warning",
            "message": message,
            "winner": "",
            "winner_label": "",
        }
    return {
        "title": "Estado de comparação não reconhecido",
        "badge": str(status or "sem estado"),
        "badge_class": "badge--critical",
        "message": "A resposta trouxe um estado de comparação que esta tela não sabe apresentar. Nenhum preço é exibido como melhor preço.",
        "winner": "",
        "winner_label": "",
    }


def _human_quantity(quantidade: object, unidade: str) -> str:
    """`1000 ML` vira `1 L`, `2500 G` vira `2,5 kg` — a unidade que a pessoa usa.

    Não é conversão de dado: é a mesma quantidade escrita na escala em que se
    fala. Abaixo de 1000 fica como está (`500 ml`, `380 g`), e `UN` nunca sobe.
    """
    valor = Decimal(str(quantidade))
    un = (unidade or "").upper()
    if un == "ML" and valor >= 1000:
        rotulo = "L"
        valor = valor / 1000
    elif un == "G" and valor >= 1000:
        rotulo = "kg"
        valor = valor / 1000
    else:
        rotulo = unidade.lower() if unidade else ""
    texto = f"{valor.normalize():f}".replace(".", ",")
    return f"{texto} {rotulo}".strip()


def _pack_label(ultima: dict) -> str:
    """Quantidade da embalagem comprada, do jeito que a pessoa lê no cupom."""
    quantidade_conteudo = ultima.get("content_quantity")
    if ultima.get("content_kind") == "FIXED" and quantidade_conteudo:
        return _human_quantity(quantidade_conteudo, ultima.get("content_unit") or "")
    quantidade = ultima.get("quantity")
    if quantidade is None:
        return ""
    return _human_quantity(quantidade, ultima.get("sale_unit") or "")


def paid_text(row: dict) -> str:
    """`última compra: 380 G · R$ 6,84 · 23/10/2026` — o que a pessoa PAGOU.

    O preço por unidade-base continua sendo o número grande da linha (é o único
    comparável entre lojas); este texto existe para dar noção do valor da
    embalagem. Sem linha de nota no recorte, devolve vazio e a tela não inventa.
    """
    from .store_detail import brl_total  # import tardio: store_detail importa daqui

    ultima = row.get("last_purchase") or {}
    if not ultima:
        return ""
    total = brl_total(ultima.get("paid_total"))
    if not total:
        return ""
    partes = [parte for parte in (
        _pack_label(ultima), total, br_date(ultima.get("date")),
    ) if parte]
    return "última compra: " + " · ".join(partes)


def build(
    payload: dict,
    *,
    window_days: int,
    presets: tuple[int, ...],
    preset_urls: dict[int, str],
    store_mode_label: str,
    selected_store_ids: list[str],
    product_status: str | None = None,
) -> dict:
    """Transforma o payload em contexto de template. Sem número inventado.

    `product_status` é o `brand_status` do produto quando a rota de preços não o
    publica e o servidor o cruzou com a descoberta do catálogo (ver `brand`).
    Sem esse cruzamento, produto sem marca sai como "marca não registrada" — a
    tela não adivinha que a ausência foi decidida.
    """
    product = payload.get("product") or {}
    scope_in = payload.get("scope") or {}
    comparison = payload.get("comparison") or {}
    stores_in = payload.get("stores") or []
    status = comparison.get("status") or ""

    base_unit = (comparison.get("base_unit") or product.get("base_unit") or "").upper()
    unit_suffix, unit_long = UNIT_LABELS.get(base_unit, ("", "unidade não declarada"))

    as_of_text = br_date(scope_in.get("as_of"))
    start_text = ""
    as_of_date = None
    raw_as_of = scope_in.get("as_of")
    if raw_as_of:
        try:
            as_of_date = dt.date.fromisoformat(str(raw_as_of))
        except ValueError:
            as_of_date = None
    if as_of_date is not None:
        start_text = br_date(as_of_date - dt.timedelta(days=int(scope_in.get("window_days") or window_days) - 1))
    scope = {
        "window_days": int(scope_in.get("window_days") or window_days),
        "freshness_days": int(scope_in.get("freshness_days") or 0),
        "as_of_text": as_of_text,
        "start_text": start_text,
        "store_mode": scope_in.get("store_mode") or "",
        "store_mode_label": store_mode_label,
        "store_count": len(scope_in.get("store_ids") or []),
        "unit_long": unit_long,
        "selected_store_ids": list(selected_store_ids),
    }
    if start_text and as_of_text:
        scope["summary"] = (
            f"Janela de {scope['window_days']} dias, de {start_text} a {as_of_text} "
            f"· fresco = {scope['freshness_days']} dias · {store_mode_label}"
        )
    else:
        scope["summary"] = f"Janela de {scope['window_days']} dias · {store_mode_label}"

    best_ids = {str(store_id) for store_id in (comparison.get("best_store_ids") or [])}
    brutos = {str(row.get("store_id")): row for row in stores_in}

    lines: list[dict] = []
    for row in stores_in:
        store_id = str(row.get("store_id"))
        others = [
            other
            for other in stores_in
            if str(other.get("store_id")) != store_id and other.get("fresh") and other.get("price") is not None
        ]
        line_unit = (row.get("base_unit") or "").upper() or None
        price = money(row.get("price"), line_unit)
        coverage_text, coverage_tone = _coverage(row)
        again = row.get("price_change_pct")
        observed = br_date(row.get("observed_at"))
        lines.append(
            {
                "store_id": store_id,
                "store_name": row.get("store_name") or "Loja sem nome no catálogo",
                "row_class": "store-row store-row--best" if store_id in best_ids else "store-row",
                "is_best": store_id in best_ids,
                "price": price,
                "missing_price_text": _missing_price_text(row, status),
                "observed_text": f"atualizado em {observed}" if observed else "sem observação nesta janela",
                "coverage_text": coverage_text,
                "coverage_tone": coverage_tone,
                "fresh": bool(row.get("fresh")),
                "unit_code": line_unit,
                "samples": int(row.get("samples") or 0),
                "unit_count": int(row.get("unit_count") or 0),
                "stability": stability(again),
                "stability_note": (
                    "" if stability(again) else "Sem variação registrada: menos de duas amostras na janela."
                ),
                "comparator_text": _comparator_line(row, others, status),
                "comparator_count": int(row.get("comparator_store_count") or 0),
                "paid_text": paid_text(row),
            }
        )

    has_tie = len(best_ids) > 1
    presets_ctx = [
        {
            "days": days,
            "label": PRESET_LABELS.get(days, f"{days} dias"),
            "url": preset_urls[days],
            "active": days == window_days,
        }
        for days in presets
    ]
    return {
        "product": {
            "id": product.get("id") or "",
            "name": product.get("name") or "Produto sem nome no catálogo",
            "brand": brand_mod.label(product.get("brand"), product_status),
            "base_unit": base_unit,
            "unit_suffix": unit_suffix,
            "unit_long": unit_long,
        },
        "status": status,
        "status_block": _status_block(status, comparison, lines, scope),
        "scope": scope,
        "lines": lines,
        "presets": presets_ctx,
        "has_tie": has_tie,
        "best_count": len(best_ids),
        "total_lines": len(lines),
        "brutos_comparados": len(brutos),
        "stability_band": f"±{percent(STABILITY_BAND_PCT).replace('+', '')}",
    }


# ── Alternativas de compra (família) ────────────────────────────────────────
AXIS_LABELS = {
    "product_type": "tipo",
    "fat_content": "gordura",
    "variant": "variante",
    "lactose_free": "sem lactose",
}

ALTERNATIVES_STATUS = {
    "ALTERNATIVES": (
        "alternativas comparáveis",
        "badge--price-drop",
        "Há duas ou mais marcas com preço na mesma unidade-base. A mais barata está "
        "destacada — é outra marca do mesmo tipo, não o mesmo produto.",
    ),
    "SINGLE_MEMBER": (
        "observação de uma marca",
        "badge--price-stable",
        "Só uma marca tem preço nesta janela: é observação, não comparação entre marcas.",
    ),
    "NO_FRESH_STORE": (
        "sem preço na janela",
        "badge--price-stable",
        "Nenhuma marca desta família tem preço observado na janela.",
    ),
    "MIXED_UNITS": (
        "unidades diferentes",
        "badge--attention",
        "As marcas têm preços em unidades diferentes (G × ML): não há média nem "
        "“mais barata” entre elas.",
    ),
}


def _axes_text(axes: list[dict]) -> str:
    partes = []
    for eixo in axes or []:
        nome = AXIS_LABELS.get(eixo.get("attribute"), eixo.get("attribute") or "")
        if eixo.get("value_boolean") is not None:
            valor = "sim" if eixo["value_boolean"] else "não"
        else:
            valor = eixo.get("value_text") or ""
        if nome and valor:
            partes.append(f"{nome} {valor}")
    return " · ".join(partes)


def _member_stores_text(stores: list[dict]) -> str:
    frescas = [s for s in stores if s.get("fresh")]
    if not frescas:
        return "sem observação na janela"
    if len(frescas) == 1:
        return "1 loja"
    return f"{len(frescas)} lojas"


def build_alternatives(payload: dict) -> dict:
    """Bloco "Alternativas equivalentes" — separado do bloco da marca.

    Nada é somado entre os dois: cada família fala por si, com a unidade-base
    na frente de todo preço e a data da observação. Membro incoerente aparece
    marcado e não pode ser o mais barato.
    """
    family = payload.get("family") or {}
    comparison = payload.get("comparison") or {}
    status = (comparison.get("status") or "").upper()
    base = (comparison.get("base_unit") or "").upper()
    titulo, badge_class, mensagem = ALTERNATIVES_STATUS.get(
        status, ("sem leitura", "badge--attention", "A resposta não trouxe estado conhecido.")
    )
    best_ids = {str(pid) for pid in comparison.get("best_member_ids") or []}

    linhas = []
    for membro in payload.get("members") or []:
        preco = None
        if membro.get("lowest_price") is not None and base:
            preco = money(membro["lowest_price"], base)
        datas = [s.get("observed_at") for s in membro.get("stores") or []
                 if s.get("fresh") and s.get("observed_at")]
        linhas.append({
            "product_id": str(membro.get("product_id") or ""),
            "name": membro.get("name") or "",
            "brand_text": (membro.get("brand") or "").strip() or "marca não registrada",
            "price_text": preco["full"] if preco else "",
            "price_note": "" if preco else "sem preço na janela",
            "stores_text": _member_stores_text(membro.get("stores") or []),
            "observed": br_date(max(datas)) if datas else "",
            "best": str(membro.get("product_id") or "") in best_ids,
            "incoherent": bool(membro.get("incoherent")),
        })

    return {
        "kind": "results",
        "label": family.get("label") or "Família",
        "axes_text": _axes_text(family.get("axes") or []),
        "status_text": titulo,
        "status_class": badge_class,
        "message": mensagem,
        "rows": linhas,
        "row_count": len(linhas),
    }

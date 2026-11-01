"""Apresentação do payload `StoreDetail` (G10) para a Tela 3 — detalhe da loja.

O que este módulo **não** faz: recalcular média, eleger "melhor preço", inventar
posição onde a API não deu base, nem transformar ausência em zero. Os quatro
insumos de P04 (`comparators_count`, `comparators_mean`,
`latest_comparator_date`, `comparator_store_ids`) são fatos da resposta; aqui
eles só ganham texto — e, quando vêm todos nulos, o único texto possível é o
`no_base_label` **da própria resposta**.

O que é da camada de apresentação e por isso mora aqui:

* preço **sempre** com a unidade-base (preço sem unidade não é preço
  comparável — `comparison.money` devolve `None`);
* o desvio contra a média é comparação de dois números que a API entregou, com
  rótulo textual; nenhum vencedor é eleito e nenhum percentual é recalculado a
  partir de regra reescrita na tela;
* os rótulos de recorte (`comparators_scope`, `window_rule`, `mean_rule`,
  `coverage.scope`, `coverage.fiscal.scope`) são copiados **verbatim** da
  resposta, nunca parafraseados;
* `page.matched` é o total filtrado; o tamanho da página não é total.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from . import brand as brand_mod
from .comparison import UNIT_LABELS, br_date, money, percent

DEFAULT_PAGE_SIZE = 10
"""Itens por página da Tela 3. O teto do servidor é 200 (contrato G10)."""
MAX_PAGE_SIZE = 200

NO_BASE_FALLBACK = "sem base comparável"
"""Usado só se a resposta não trouxer `no_base_label`; o rótulo da resposta vence."""


def _int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def brl_total(value: object) -> str:
    """Total em reais **sem** unidade-base: total pago não é preço por unidade."""
    if value is None or value == "":
        return ""
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return ""
    rendered = f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"
    return "R$ " + rendered.replace(",", "\u00a0").replace(".", ",").replace("\u00a0", ".")


def format_cnpj(value: object) -> str:
    """CNPJ com máscara quando tem 14 dígitos; senão o valor como veio."""
    digits = "".join(character for character in str(value or "") if character.isdigit())
    if len(digits) != 14:
        return str(value or "")
    return f"{digits[:2]}.{digits[2:5]}.{digits[5:8]}/{digits[8:12]}-{digits[12:]}"


def store_header(store: dict) -> dict:
    """Cabeçalho da loja. O nome nunca é encurtado nesta camada."""
    name = (store.get("name") or "").strip() or "Loja sem nome no catálogo"
    return {
        "id": str(store.get("id") or ""),
        "name": name,
        "trade_name": (store.get("trade_name") or "").strip(),
        "cnpj": format_cnpj(store.get("cnpj")),
        "ibge_code": (store.get("ibge_code") or "").strip(),
    }


def comparison_recut(comparison: dict) -> dict:
    """O recorte declarado do "vs média", copiado da resposta (nunca reescrito)."""
    window_days = _int(comparison.get("window_days"))
    return {
        "window_days": window_days,
        "window_rule": comparison.get("window_rule") or "",
        "comparators_scope": comparison.get("comparators_scope") or "",
        "mean_rule": comparison.get("mean_rule") or "",
        "no_base_label": comparison.get("no_base_label") or NO_BASE_FALLBACK,
        "declared": bool(
            comparison.get("window_rule")
            and comparison.get("comparators_scope")
            and comparison.get("mean_rule")
        ),
    }


def _position(price_raw: object, mean_raw: object) -> dict | None:
    """Rótulo de posição contra a média — só com os dois números na mão."""
    if price_raw is None or mean_raw is None:
        return None
    try:
        raw_price = Decimal(str(price_raw))
        raw_mean = Decimal(str(mean_raw))
    except (InvalidOperation, ValueError):
        return None
    if raw_mean == 0:
        return {
            "delta_text": "",
            "label": "média declarada é zero: sem percentual de desvio",
            "arrow": "flat",
        }
    delta = (raw_price - raw_mean) / raw_mean * Decimal("100")
    if delta == 0:
        return {"delta_text": "0,00%", "label": "na média", "arrow": "flat"}
    if delta < 0:
        return {"delta_text": percent(delta), "label": "abaixo da média", "arrow": "down"}
    return {"delta_text": percent(delta), "label": "acima da média", "arrow": "up"}


def _vs_mean(row: dict, recut: dict, store_names: dict[str, str]) -> dict:
    """Os quatro insumos de P04, ou o rótulo de ausência de base — nunca zero."""
    count = _int(row.get("comparators_count"))
    mean_value = row.get("comparators_mean")
    latest = row.get("latest_comparator_date")
    ids_in = row.get("comparator_store_ids")

    ids = [str(value) for value in ids_in] if isinstance(ids_in, (list, tuple)) else []
    mean = money(mean_value, row.get("base_unit"))
    any_input = any(
        value is not None and value != [] and value != ""
        for value in (count, mean_value, latest, ids_in)
    )
    complete = bool(count and count > 0 and mean is not None and ids and latest)

    if not complete:
        return {
            "has_base": False,
            "no_base_label": recut["no_base_label"],
            # Insumos parciais existem, mas não formam uma base: dizer isso é
            # diferente de dizer "zero lojas comparadas".
            "incomplete": bool(any_input),
            "count": None,
            "mean": None,
            "latest_text": "",
            "store_ids": [],
            "store_names": [],
            "position": None,
        }

    names: list[str] = []
    for store_id in ids:
        names.append((store_names.get(store_id) or "").strip() or "loja fora da lista do catálogo")
    return {
        "has_base": True,
        "no_base_label": recut["no_base_label"],
        "incomplete": False,
        "count": count,
        "mean": mean,
        "latest_text": br_date(latest),
        "store_ids": ids,
        "store_names": names,
        "position": _position(row.get("price"), mean_value),
    }


def product_rows(
    products: list[dict],
    recut: dict,
    store_names: dict[str, str],
    brand_status_by_id: dict[str, str] | None = None,
) -> list[dict]:
    """Linhas da lista: preço e `base_unit` sempre juntos, `ref_date` visível.

    A rota de detalhe da loja não publica `brand_status`; `brand_status_by_id`
    é o cruzamento feito no servidor com a descoberta do catálogo. Sem ele, um
    produto sem marca sai como "marca não registrada" — a tela nunca afirma que
    a ausência de marca foi decidida sem ter lido a decisão.
    """
    statuses = brand_status_by_id or {}
    rows: list[dict] = []
    for row in products:
        unit = (row.get("base_unit") or "").strip().upper()
        price = money(row.get("price"), unit)
        samples = _int(row.get("samples"))
        ref_date = br_date(row.get("ref_date"))
        vs_mean = _vs_mean(row, recut, store_names)
        product_id = str(row.get("product_id") or "")
        rows.append(
            {
                "product_id": product_id,
                "name": (row.get("name") or "").strip() or "Produto sem nome no catálogo",
                "brand": brand_mod.label(row.get("brand"), statuses.get(product_id)),
                "category": (row.get("category") or "").strip(),
                "base_unit": unit,
                "unit_long": UNIT_LABELS.get(unit, ("", "unidade não declarada"))[1],
                "price": price,
                "price_missing_text": (
                    "Preço não exibido: a resposta não trouxe a unidade-base deste produto."
                    if price is None
                    else ""
                ),
                "ref_date_text": f"última observação em {ref_date}" if ref_date else "sem data de referência",
                "ref_date": ref_date,
                "samples": samples,
                "samples_text": (
                    f"{samples} amostra na janela" if samples == 1 else f"{samples} amostras na janela"
                )
                if samples is not None
                else "",
                "vs_mean": vs_mean,
            }
        )
    return rows


def page_block(page: dict, *, prev_url: str | None, next_url: str | None) -> dict:
    """`page` do contrato: o total é `matched`, nunca o tamanho da página."""
    limit = _int(page.get("limit")) or DEFAULT_PAGE_SIZE
    offset = _int(page.get("offset")) or 0
    matched = _int(page.get("matched")) or 0
    returned = _int(page.get("returned")) or 0
    has_more = bool(page.get("has_more"))
    first = offset + 1 if returned else 0
    last = offset + returned
    range_text = (
        f"exibindo {first}–{last} de {matched}"
        if returned
        else f"nenhum produto nesta página (o filtro tem {matched})"
    )
    return {
        "limit": limit,
        "offset": offset,
        "matched": matched,
        "returned": returned,
        "has_more": has_more,
        "first": first,
        "last": last,
        "range_text": range_text,
        "total_text": f"{matched} produto no filtro" if matched == 1 else f"{matched} produtos no filtro",
        "prev_url": prev_url,
        "next_url": next_url,
        "is_first_page": offset == 0,
        "page_number": offset // limit + 1 if limit else 1,
    }


def coverage_block(coverage: dict | None) -> dict:
    """Bloco de cobertura + fiscal com o recorte **próprio** rotulado (P08 = A)."""
    if not isinstance(coverage, dict):
        return {"available": False}
    fiscal_in = coverage.get("fiscal")
    fiscal = None
    if isinstance(fiscal_in, dict):
        with_key = _int(fiscal_in.get("notes_with_access_key"))
        without_key = _int(fiscal_in.get("notes_without_access_key"))
        notes = _int(fiscal_in.get("notes"))
        fiscal = {
            "scope": fiscal_in.get("scope") or "",
            "notes": notes,
            "notes_text": "" if notes is None else (f"{notes} nota consolidada" if notes == 1 else f"{notes} notas consolidadas"),
            "first_purchase_text": br_date(fiscal_in.get("first_purchase_date")),
            "last_purchase_text": br_date(fiscal_in.get("last_purchase_date")),
            "amount_paid_total": brl_total(fiscal_in.get("amount_paid_total")),
            "with_key": with_key,
            "without_key": without_key,
            "with_key_text": "" if with_key is None else (f"{with_key} com chave" if with_key == 1 else f"{with_key} com chave"),
            "without_key_text": "" if without_key is None else (f"{without_key} sem chave" if without_key == 1 else f"{without_key} sem chave"),
            "lines": _int(fiscal_in.get("lines")),
            "scope_declared": bool(fiscal_in.get("scope")),
        }
    return {
        "available": True,
        "scope": coverage.get("scope") or "",
        "scope_declared": bool(coverage.get("scope")),
        "products": _int(coverage.get("products")),
        "observations": _int(coverage.get("observations")),
        "first_ref_text": br_date(coverage.get("first_ref_date")),
        "last_ref_text": br_date(coverage.get("last_ref_date")),
        "fiscal": fiscal,
    }


def build(
    payload: dict,
    *,
    store_names: dict[str, str],
    prev_url: str | None = None,
    next_url: str | None = None,
    brand_status_by_id: dict[str, str] | None = None,
) -> dict:
    """Contexto de template da Tela 3. Nenhum número inventado."""
    store = store_header(payload.get("store") or {})
    recut = comparison_recut(payload.get("comparison") or {})
    rows = product_rows(
        payload.get("products") or [], recut, store_names, brand_status_by_id
    )
    page = page_block(payload.get("page") or {}, prev_url=prev_url, next_url=next_url)
    coverage = coverage_block(payload.get("coverage"))
    with_base = sum(1 for row in rows if row["vs_mean"]["has_base"])
    return {
        "store": store,
        "comparison": recut,
        "rows": rows,
        "row_count": len(rows),
        "with_base_count": with_base,
        "without_base_count": len(rows) - with_base,
        "page": page,
        "coverage": coverage,
    }

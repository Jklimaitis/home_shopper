"""Apresentação dos payloads de revisão (Tela 4) — fila, linhas e confirmação.

O que este módulo **não** faz: reordenar a fila (a ordem é do servidor:
`abs(divergence_cents) DESC NULLS LAST, unmatched_lines DESC, issued_at DESC
NULLS LAST`), recalcular contador (`progress` vem pronto da resposta), deduzir
bloqueio de consolidação (`blockers` vem de `GET .../consolidation`), tratar
`progress.consolidated = null` como zero, nem inventar candidato, nome de
produto ou data que a resposta não traz.

Regras que vêm do contrato (docs/api/2026-10-29-review-write-contract.md) e são
aplicadas aqui, e só aqui:

* `pending + skipped = lines_to_review` — o que ainda deve decisão. Pular
  (`SKIPPED`, D1) **grava** e a linha continua devendo decisão.
* `discarded` é "fora da revisão", nunca "pendente": a tela mostra distinto e
  não oferece decisão para ela (decidir linha descartada é 409 na API).
* `match_note` é texto do banco e pode ser JSON legado: vai cru e interpretado.
  Candidato do matcher **não tem schema rico garantido** — quando o par de ids
  existe, ele é mostrado como candidato; nome de produto não existe na resposta
  e por isso nunca é inventado.
* CTA da consolidação: o contrato diz que `complete` é a resposta sobre
  conclusão e só fica verdadeiro quando todas as aprovadas já estão na camada
  confiável. Por isso o CTA não é habilitado por `complete` (seria inalcançável
  antes da primeira consolidação): ele exige `blockers` vazio **e** linha
  aprovada ainda não consolidada — o resto é decidido pelo servidor, cuja
  recusa (409 com `blockers`) é exibida como veio.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from .comparison import br_date
from .store_detail import brl_total

MAX_NOTE_CHARS = 400
"""O `match_note` cru é texto de auditoria; a tela mostra inteiro até este teto."""

STATE_LABELS = {
    "PENDING": "pendente de decisão",
    "SKIPPED": "adiada — continua devendo decisão",
    "CONFIRMED": "confirmada",
    "NO_MATCH": "não é nenhum",
}

STATE_CLASSES = {
    "PENDING": "review-state--attention",
    "SKIPPED": "review-state--warning",
    "CONFIRMED": "review-state--success",
    "NO_MATCH": "review-state--neutral",
}

SOURCE_LABELS = {
    "BARCODE": "código de barras",
    "DESCRIPTION": "descrição do cupom",
    "ALIAS": "sinônimo do catálogo",
    "MANUAL": "confirmação manual",
    "NONE": "sem vínculo proposto",
}

REASON_LABELS = {
    "ambiguous_description": (
        "mais de uma descrição compatível no catálogo — a escolha é humana, "
        "o matcher não desempata"
    ),
    "no_match": "nenhum produto compatível encontrado para esta descrição e unidade",
    "description": "casamento automático por descrição; ninguém confirmou ainda",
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


def _quantity(value: object) -> str:
    """Quantidade sem zeros inventados: `2`, `0,75`."""
    amount = _decimal(value)
    if amount is None:
        return ""
    rendered = f"{amount.normalize():f}"
    return rendered.replace(".", ",")


def divergence_text(cents: object) -> dict:
    """Divergência do cabeçalho: declarado **menos** a soma das linhas.

    `None` é desconhecido (a nota não declarou total bruto) — nunca zero.
    """
    value = _int(cents)
    if value is None:
        return {
            "known": False,
            "text": "divergência não calculada: a nota não declarou total bruto",
            "badge_class": "review-state--neutral",
        }
    if value == 0:
        return {"known": True, "text": "sem divergência declarada", "badge_class": "review-state--success"}
    amount = (Decimal(value) / Decimal(100)).quantize(Decimal("0.01"))
    rendered = brl_total(amount)
    direction = "a mais" if value > 0 else "a menos"
    return {
        "known": True,
        "text": f"{rendered} {direction} que a soma das linhas",
        "badge_class": "review-state--attention",
    }


def queue_rows(receipts: list[dict]) -> list[dict]:
    """Uma linha por nota, **na ordem recebida** — nenhum `sort` aqui."""
    rows: list[dict] = []
    for receipt in receipts:
        to_review = _int(receipt.get("lines_to_review")) or 0
        skipped = _int(receipt.get("lines_skipped")) or 0
        total = _int(receipt.get("total_lines")) or 0
        unmatched = _int(receipt.get("unmatched_lines")) or 0
        store_name = (receipt.get("store_name") or "").strip()
        issued = br_date(receipt.get("issued_at"))
        rows.append(
            {
                "id": str(receipt.get("staging_receipt_id") or ""),
                "status": receipt.get("status") or "",
                "source": receipt.get("source") or "",
                "store_name": store_name or "loja não informada na nota",
                "store_known": bool(store_name),
                "issued_text": issued or "data declarada ausente",
                "issued_known": bool(issued),
                "amount_paid": brl_total(receipt.get("amount_paid")),
                "total_gross": brl_total(receipt.get("total_gross")),
                "total_computed": brl_total(receipt.get("total_computed")),
                "discount_total": brl_total(receipt.get("discount_total")),
                "divergence": divergence_text(receipt.get("divergence_cents")),
                "total_lines": total,
                "lines_to_review": to_review,
                "lines_skipped": skipped,
                "unmatched_lines": unmatched,
                "to_review_text": (
                    "nenhuma linha devendo decisão"
                    if to_review == 0
                    else (f"{to_review} linha devendo decisão" if to_review == 1
                          else f"{to_review} linhas devendo decisão")
                ),
                "skipped_text": (
                    "" if skipped == 0 else
                    (f"{skipped} adiada" if skipped == 1 else f"{skipped} adiadas")
                ),
                "lines_text": f"{total} linha na nota" if total == 1 else f"{total} linhas na nota",
                "unmatched_text": (
                    "" if unmatched == 0 else
                    (f"{unmatched} sem produto" if unmatched == 1 else f"{unmatched} sem produto")
                ),
                "has_pending": to_review > 0,
            }
        )
    return rows


def progress_block(progress: dict | None) -> dict:
    """Contadores do detalhe, **como vieram**. `consolidated = null` é desconhecido."""
    data = progress if isinstance(progress, dict) else {}
    total = _int(data.get("total"))
    resolved = _int(data.get("resolved"))
    pending = _int(data.get("pending"))
    skipped = _int(data.get("skipped"))
    discarded = _int(data.get("discarded"))
    consolidated = _int(data.get("consolidated"))
    to_review = None if pending is None or skipped is None else pending + skipped
    return {
        "total": total,
        "resolved": resolved,
        "pending": pending,
        "skipped": skipped,
        "discarded": discarded,
        # `null` = desconhecido/não consultado. Nunca zero: zero significa
        # "consultado e nada consolidado", que é outra afirmação.
        "consolidated": consolidated,
        "consolidated_known": consolidated is not None,
        "consolidated_text": (
            "desconhecido: a leitura de linhas não consulta a consolidação"
            if consolidated is None
            else (f"{consolidated} linha consolidada" if consolidated == 1
                  else f"{consolidated} linhas consolidadas")
        ),
        "to_review": to_review,
        "to_review_text": (
            "" if to_review is None else
            (f"{to_review} linha devendo decisão" if to_review == 1
             else f"{to_review} linhas devendo decisão")
        ),
        "discarded_text": (
            "" if not discarded else
            (f"{discarded} fora da revisão (descartada)" if discarded == 1
             else f"{discarded} fora da revisão (descartadas)")
        ),
    }


def _reason_block(parsed: object, raw_note: str | None) -> dict:
    """Motivo legível da pendência, e o texto cru que o originou."""
    parsed_dict = parsed if isinstance(parsed, dict) else None
    code = (parsed_dict or {}).get("reason") if parsed_dict else None
    if isinstance(code, str) and code:
        label = REASON_LABELS.get(code)
        return {
            "code": code,
            "known": label is not None,
            "text": label or f"motivo informado pelo matcher: {code}",
        }
    if raw_note and raw_note.strip():
        return {"code": None, "known": False, "text": "texto de auditoria da linha (abaixo)"}
    return {"code": None, "known": False, "text": "a linha não registra motivo da pendência"}


def _suggested(line: dict) -> dict | None:
    """O vínculo que o matcher já deixou na linha, com NOME.

    Antes a tela mostrava `produto <uuid>` e nada mais: quem revisava não tinha
    como saber que a linha já vinha casada com "mexerica morgot kg". Aqui o par
    de ids vira o que a pessoa lê, mais a confiança quando o matcher a declarou.
    """
    if not line.get("product_id"):
        return None
    confianca = line.get("match_confidence")
    return {
        "product_id": str(line.get("product_id")),
        "presentation_id": str(line.get("presentation_id") or ""),
        "product_name": (line.get("product_name") or "").strip() or "produto sem nome na resposta",
        "product_brand": (line.get("product_brand") or "").strip(),
        "presentation_label": (line.get("presentation_label") or "").strip() or "conteúdo não declarado",
        "confidence_text": (
            f"{round(float(confianca) * 100)}%" if isinstance(confianca, (int, float)) else None
        ),
    }


def _candidates(parsed: object) -> list[dict]:
    """Candidatos do matcher — só o par de ids, que é tudo o que a resposta dá."""
    parsed_dict = parsed if isinstance(parsed, dict) else None
    raw = (parsed_dict or {}).get("candidates") if parsed_dict else None
    if not isinstance(raw, list):
        return []
    candidates: list[dict] = []
    for index, candidate in enumerate(raw):
        if not isinstance(candidate, dict):
            continue
        product_id = str(candidate.get("product_id") or "").strip()
        presentation_id = str(candidate.get("presentation_id") or "").strip()
        if not product_id or not presentation_id:
            # Sem o par o vínculo é inválido na FK composta; a tela não
            # completa o que falta por conta própria.
            continue
        candidates.append(
            {
                "index": index,
                "product_id": product_id,
                "presentation_id": presentation_id,
                "label": f"produto {product_id} · apresentação {presentation_id}",
            }
        )
    return candidates


def line_rows(lines: list[dict], *, receipt_in_review: bool = True) -> list[dict]:
    """Um card por linha, com o que a pessoa precisa para decidir.

    `receipt_in_review=False` (nota fora da fila) mantém a leitura e retira a
    decisão: a API responderia 409 para qualquer decisão numa nota fora da
    revisão, e a tela não oferece o que o servidor recusa.
    """
    rows: list[dict] = []
    for line in lines:
        state = (line.get("review_state") or "").strip()
        discarded = bool(line.get("discarded"))
        raw_note = line.get("match_note")
        raw_note_text = (raw_note or "").strip()
        note_display = raw_note_text
        note_truncated = False
        if len(note_display) > MAX_NOTE_CHARS:
            note_display = note_display[:MAX_NOTE_CHARS] + "…"
            note_truncated = True
        candidates = _candidates(line.get("match_note_parsed"))
        # Decisão só é oferecida onde a API aceita decisão: linha não
        # descartada, nota em revisão e linha ainda sem decisão (PENDING ou
        # SKIPPED). CONFIRMED/NO_MATCH já decidiram; descartada é 409.
        decidable = (
            receipt_in_review and not discarded and state in ("PENDING", "SKIPPED")
        )
        if discarded:
            undecidable_text = (
                "Linha descartada: está fora da revisão e do cálculo do recibo. Não recebe "
                "decisão — a tela não oferece ação para ela, e a API recusaria com 409."
            )
        elif not receipt_in_review:
            undecidable_text = (
                "Leitura apenas: esta nota não está na fila de revisão (PENDING/IN_REVIEW), e a "
                "API recusaria qualquer decisão com 409."
            )
        else:
            undecidable_text = (
                f"Esta linha já tem decisão ({STATE_LABELS.get(state, state)}) e não recebe "
                "outra no mesmo sentido. Para mudar, use “Reabrir linha”: a decisão é desfeita, "
                "a linha volta a dever decisão e fica o registro da decisão anterior."
            )
        rows.append(
            {
                "id": str(line.get("id") or ""),
                "line_no": _int(line.get("line_no")),
                "description_raw": line.get("description_raw") or "",
                "store_code": (line.get("store_code") or "").strip(),
                "sale_unit": (line.get("sale_unit") or "").strip(),
                "quantity": _quantity(line.get("quantity")),
                "unit_price": brl_total(line.get("unit_price")),
                "discount_line": brl_total(line.get("discount_line")),
                "line_total": brl_total(line.get("line_total")),
                "product_id": line.get("product_id") or "",
                "presentation_id": line.get("presentation_id") or "",
                "suggested": _suggested(line),
                "has_link": bool(line.get("product_id") or line.get("presentation_id")),
                "match_source": line.get("match_source") or "",
                "match_source_text": SOURCE_LABELS.get(
                    str(line.get("match_source") or ""), str(line.get("match_source") or "origem não declarada")
                ),
                "review_state": state,
                "state_text": STATE_LABELS.get(state, f"estado desconhecido na resposta: {state}"),
                "state_class": STATE_CLASSES.get(state, "review-state--neutral"),
                "reviewed": bool(line.get("reviewed")),
                "discarded": discarded,
                "reason": _reason_block(line.get("match_note_parsed"), raw_note),
                "candidates": candidates,
                "candidate_count": len(candidates),
                "match_note": note_display,
                "match_note_truncated": note_truncated,
                "decidable": decidable,
                "undecidable_text": undecidable_text,
                # "Pular" grava SKIPPED (D1) e a linha continua devendo
                # decisão. A tela diz isso antes do clique.
                "skip_hint": (
                    "Pular grava o adiamento e a linha continua na fila de revisão."
                ),
                # Reabrir desfaz uma decisão. Em nota já fechada (DONE) a API
                # aceita reabrir enquanto a linha não foi consolidada; o
                # `consolidated` vem da rota justamente para a tela não oferecer
                # o que o servidor recusaria com 409.
                "can_reopen": bool(
                    not discarded
                    and state in ("CONFIRMED", "NO_MATCH")
                    and (receipt_in_review or not bool(line.get("consolidated")))
                ),
                # Preenchido só quando `?buscar=<id>` abre a busca nesta linha.
                "search": None,
            }
        )
    return rows


SEARCH_MIN_CHARS = 2
"""Tamanho mínimo do termo — o mesmo que a API exige (422 abaixo disso)."""


def bulk_confirm_block(lines: list[dict], *, receipt_in_review: bool = True) -> dict:
    """Resumo do botão de confirmação em lote das sugestões do matcher.

    Só conta linha sem decisão (PENDING/SKIPPED), não descartada e com o par
    produto+apresentação já preenchido pelo matcher. Linha sem sugestão não
    entra: ela continua dependendo de busca ou curadoria.
    """
    eligible = 0
    por_origem: dict[str, int] = {}
    if receipt_in_review:
        for line in lines:
            state = (line.get("review_state") or "").strip()
            if bool(line.get("discarded")) or state not in ("PENDING", "SKIPPED"):
                continue
            if not line.get("product_id") or not line.get("presentation_id"):
                continue
            eligible += 1
            parsed = line.get("match_note_parsed")
            reason = (parsed or {}).get("reason") if isinstance(parsed, dict) else ""
            source = (line.get("match_source") or "").strip()
            if source == "BARCODE":
                label = "código de barras"
            elif source == "DESCRIPTION" and reason == "description":
                label = "descrição da loja"
            elif source == "DESCRIPTION" and reason == "exact_name":
                label = "nome idêntico"
            else:
                label = "outra origem do matcher"
            por_origem[label] = por_origem.get(label, 0) + 1
    detail = " · ".join(
        f"{count} por {label}" if count > 1 else f"{count} por {label}"
        for label, count in sorted(por_origem.items(), key=lambda item: (-item[1], item[0]))
    )
    return {
        "available": eligible > 0,
        "count": eligible,
        "label": (
            "Confirmar a sugestão do matcher"
            if eligible == 1
            else f"Confirmar as {eligible} sugestões do matcher"
        ),
        "detail": detail,
    }


def _option_rows(options: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for option in options:
        product_id = str(option.get("product_id") or "")
        presentation_id = str(option.get("presentation_id") or "")
        if not product_id or not presentation_id:
            # Sem o par o `PATCH` seria 422; mostrar meia opção é mentir.
            continue
        brand = (option.get("brand") or "").strip()
        rows.append(
            {
                "product_id": product_id,
                "presentation_id": presentation_id,
                "name": option.get("product_name") or "(nome não informado)",
                "brand_text": brand or "marca não registrada",
                "base_unit": (option.get("base_unit") or "").strip(),
                "presentation_label": option.get("presentation_label") or "",
                # O mesmo formato que os candidatos do matcher usam no
                # formulário de decisão: `produto|apresentação`.
                "candidate_value": f"{product_id}|{presentation_id}",
            }
        )
    return rows


def search_panel(
    payload: dict | None,
    *,
    term: str = "",
    error: str = "",
) -> dict:
    """Painel de busca do catálogo dentro do card de UMA linha.

    Estado é decidido pelo que existe, nunca por otimismo: `idle` antes de 2
    caracteres; `error` com o texto da falha (a tela não oferece o que não
    conseguiu ler); `empty` quando a busca rodou e não achou; `results` com as
    opções devolvidas, na ordem da API. Nenhum nome, marca ou medida é
    inventado aqui. Linha que não aceita decisão nem recebe o painel: a API
    recusaria o `PATCH`.
    """
    text = (term or "").strip()
    panel = {
        "term": text,
        "min_chars": SEARCH_MIN_CHARS,
        "results": [],
        "row_count": 0,
        "has_more": False,
    }
    if error:
        panel.update(kind="error", message=error)
        return panel
    if len(text) < SEARCH_MIN_CHARS:
        panel.update(
            kind="idle",
            message=(
                f"Digite ao menos {SEARCH_MIN_CHARS} letras do nome do produto no catálogo. "
                "A busca não sugere nada antes disso."
            ),
        )
        return panel
    options = (payload or {}).get("options") or []
    rows = _option_rows(options)
    if not rows:
        panel.update(
            kind="empty",
            message=(
                "Nenhum produto do catálogo casa com este texto. Nada foi vinculado: "
                "para uma linha sem produto equivalente, a decisão é “não é nenhum” com motivo."
            ),
        )
        return panel
    panel.update(
        kind="results",
        results=rows,
        row_count=len(rows),
        has_more=bool((payload or {}).get("has_more")),
        matched=(payload or {}).get("matched"),
    )
    return panel


def consolidation_block(preview: dict | None, *, error_text: str = "") -> dict:
    """Etapa de confirmação: resumo, bloqueios e estado do CTA.

    `blockers` e `complete` vêm **exclusivamente** de `GET .../consolidation`.
    Sem esse resumo a tela não habilita o CTA: ela não sabe o que bloqueia.
    """
    if not isinstance(preview, dict):
        return {
            "available": False,
            "error_text": error_text or "o resumo da consolidação não foi lido",
            "blockers": [],
            "has_blockers": False,
            "can_consolidate": False,
            "complete": None,
            "incomplete": None,
            "reason_not_available": (
                "O CTA fica desabilitado enquanto o resumo da consolidação não for lido: "
                "os bloqueios vêm do servidor e a tela não os reimplementa."
            ),
        }

    blockers_raw = preview.get("blockers")
    blockers = [str(item) for item in blockers_raw] if isinstance(blockers_raw, list) else []
    confirmed = _int(preview.get("confirmed_lines"))
    consolidated = _int(preview.get("consolidated_line_count"))
    pending = _int(preview.get("pending_lines"))
    no_match = _int(preview.get("no_match_lines"))
    complete = bool(preview.get("complete"))
    approved_to_consolidate = (
        confirmed is not None and consolidated is not None and confirmed > consolidated
    )
    can_consolidate = bool(blockers) is False and approved_to_consolidate
    return {
        "available": True,
        "status": preview.get("status") or "",
        "store_known": bool(preview.get("store_known")),
        "declared_date_text": br_date(preview.get("declared_date")),
        "total_lines": _int(preview.get("total_lines")),
        "confirmed_lines": confirmed,
        "pending_lines": pending,
        "no_match_lines": no_match,
        "consolidated_line_count": consolidated,
        "purchase_note_id": preview.get("purchase_note_id") or "",
        "blockers": blockers,
        "has_blockers": bool(blockers),
        "complete": complete,
        "incomplete": bool(preview.get("incomplete")),
        "approved_to_consolidate": approved_to_consolidate,
        "can_consolidate": can_consolidate,
        "cta_label": "Consolidar itens aprovados",
        "blocked_text": (
            "CTA desabilitado: o servidor informou bloqueio de cabeçalho nesta nota."
            if blockers
            else (
                "CTA desabilitado: não há linha aprovada aguardando consolidação."
                if not approved_to_consolidate
                else ""
            )
        ),
        "complete_text": (
            "A nota está completa: todas as linhas aprovadas já estão na camada confiável "
            "e nenhuma linha deve decisão."
            if complete
            else "A nota NÃO está completa: há linha devendo decisão ou linha aprovada "
            "fora da camada confiável."
        ),
    }

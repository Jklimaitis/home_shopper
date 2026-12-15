#!/usr/bin/env python3
"""home_shopper -- consolidation slice: staging (reviewed) -> trusted layer.

This module implements the vertical slice of ADR-0002 / ADR-0006 that the
card t_287a2cce proves on a disposable database:

  * apply_review_decision -- the human review path. A staging line leaves
    PENDING (or SKIPPED) for CONFIRMED / NO_MATCH with the provenance of
    the decision registered in match_source / match_note. The database
    constraints written by db/008 (ck_staging_lines_confirmed /
    ck_staging_lines_no_match / ck_staging_lines_review_state_reviewed)
    are the final arbiter of coherence: this module never invents a link
    or a reason, it only records what the human decided.

    SKIPPED (deferral, decision D1) is the third decision and the only one
    that is NOT a decision: db/008 keeps reviewed = FALSE so the line stays
    owed a decision and reappears in the queue. It is written here -- and
    not only read -- because D1 says "pular grava"; a skip that lives only
    in the browser is not a deferral, it is a lost click. The link and the
    match_note are left untouched on purpose: whatever the matcher proposed
    (including its candidate list in match_note) is what the screen must
    show again when the note is reopened.

Decisions that govern this slice (registered on t_11fea91d, not
reinterpreted here):

  1. Partial: CONFIRMED consolidates; PENDING stays in staging; the note
     is marked incomplete.
  2. Whole-note blockers: only unexplained total divergence and absence of
     store or date. An identification doubt is a local pending item.
  3. Date: the review enters the date DECLARED BY THE NOTE -- never the
     date of the review itself.
  4. Unique link: reuse (user_id, source, source_ref_norm). No new column.
  5. Total paid: registered once, when the header validates, without
     apportioning it across the items.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Optional

import psycopg2.extensions

from services.cursors import tuple_cursor
from services.catalog_access import is_catalog_admin

# ----------------------------------------------------------------------------
# The review path (piece 1)
# ----------------------------------------------------------------------------

DECISION_CONFIRMED = "CONFIRMED"
DECISION_NO_MATCH = "NO_MATCH"
# db/008: SKIPPED is a persisted state (deferral, D1) -- "pular grava". It is
# not a decision: reviewed stays FALSE and the line keeps owing one.
DECISION_SKIPPED = "SKIPPED"
_VALID_DECISIONS = (DECISION_CONFIRMED, DECISION_NO_MATCH, DECISION_SKIPPED)
# db/008 semantics: PENDING and SKIPPED carry no decision; CONFIRMED and
# NO_MATCH are decisions and cannot be applied twice.
_DECIDED_STATES = (DECISION_CONFIRMED, DECISION_NO_MATCH)
_DEFAULT_NOTE = "confirmado em revisao humana"


def apply_review_decision(
    conn: psycopg2.extensions.connection,
    line_id: str,
    decision: str,
    *,
    product_id: Optional[str] = None,
    presentation_id: Optional[str] = None,
    match_note: Optional[str] = None,
    actor_user_id: Optional[str] = None,
    confirm_note: Optional[str] = None,
    require_no_warnings: bool = False,
) -> dict:
    """Record a human review decision on one staging line.

    CONFIRMED  the line is linked to product_id + presentation_id.
               match_source keeps the provenance of the proposal (a matcher
               link keeps what found it; a line that had no link is MANUAL).
    NO_MATCH   the line is cleared (product_id / presentation_id NULL) and
               match_note carries the reason -- db/008's
               ck_staging_lines_no_match refuses the state without one.
    SKIPPED    the line is deferred (D1). Nothing else changes: reviewed
               stays FALSE (the line is still owed a decision and stays in
               `lines_to_review`), and both the link and match_note are kept
               so the candidates the matcher proposed survive the deferral.
               Repeating a skip converges instead of failing -- a retry of a
               request whose answer was lost must not be an error.

    Returns the registered decision as a dict.

    Raises ValueError for an invalid decision, an unknown line, a
    discarded line (out of the review by definition, db/008), a line
    that already carries a decision, or a decision that contradicts its
    own payload. A database constraint violation (IntegrityError)
    propagates: coherence is enforced by the schema, not by this module.
    """
    if decision not in _VALID_DECISIONS:
        raise ValueError(
            f"unknown review decision {decision!r}; expected one of {_VALID_DECISIONS}"
        )

    with tuple_cursor(conn) as cur:
        cur.execute(
            """
            SELECT id, review_state, product_id, presentation_id,
                   match_source, match_note, discarded
              FROM staging_lines
             WHERE id = %s
               FOR UPDATE
            """,
            (line_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"staging line {line_id} not found")

        (_, state, had_product, had_presentation, match_source, old_note,
         discarded) = row
        if discarded:
            # `discarded` is not a review state: the line is out of the review
            # AND out of the receipt's computed total (db/008). Deciding it
            # would be a decision about a line the review does not own.
            raise ValueError(
                f"staging line {line_id} is discarded and takes no review decision"
            )
        if state in _DECIDED_STATES:
            raise ValueError(
                f"staging line {line_id} already carries a decision ({state})"
            )

        catalog_request = None
        if decision == DECISION_SKIPPED:
            # D1 deferral: the state is written, nothing else is. reviewed
            # stays FALSE (ck_staging_lines_review_state_reviewed), the link
            # and match_note are untouched, so the line keeps owing a
            # decision and the candidates survive for the next visit.
            cur.execute(
                """
                UPDATE staging_lines
                   SET review_state = 'SKIPPED',
                       reviewed     = FALSE
                 WHERE id = %s
                RETURNING review_state, reviewed, product_id, presentation_id,
                          match_source, match_note
                """,
                (line_id,),
            )
        elif decision == DECISION_CONFIRMED:
            if product_id is None or presentation_id is None:
                raise ValueError(
                    "CONFIRMED requires the full link: product_id and presentation_id"
                )
            # Confira o conteúdo ANTES de gravar a decisão e aprender a frase.
            # A chave composta evita ler a apresentação de outro produto.
            cur.execute(
                "SELECT sl.description_raw, pr.content_kind, pr.content_quantity, pr.content_unit, "
                "pr.multipack_quantity, "
                "(SELECT array_agg(length(l.description_raw)) FROM staging_lines l "
                "  WHERE l.receipt_id = sl.receipt_id) "
                "FROM staging_lines sl CROSS JOIN presentations pr "
                "WHERE sl.id = %s AND pr.id = %s AND pr.product_id = %s "
                "FOR SHARE OF pr",
                (line_id, presentation_id, product_id),
            )
            presentation = cur.fetchone()
            if presentation is None:
                raise ValueError("Apresentação não encontrada para o produto selecionado")
            from services.presentation import validate_receipt_measure, truncation_width
            description, kind, quantity, unit, multipack, comprimentos = presentation
            # O cupom corta a descrição na largura da coluna: `C/30` virou `C/3`
            # na nota do Pirueta (2026-12-04). A largura sai das próprias linhas
            # da nota, não de uma constante.
            avisos = validate_receipt_measure(
                description, content_kind=kind, content_quantity=quantity, content_unit=unit,
                multipack_quantity=multipack,
                description_width=truncation_width(comprimentos or []),
            )
            # Confirmação automática não herda os avisos do caminho humano: se
            # a validação de medida levantou aviso, a linha espera revisão.
            if require_no_warnings and avisos:
                raise ValueError(
                    "confirmacao automatica recusada: validacao de medida gerou aviso"
                )
            # Provenance of the LINK: a proposal the matcher found keeps the
            # match_source that explains it (db/008: match_source is the
            # provenance, not the review decision); a line nobody linked is
            # linked by the human review itself.
            new_source = match_source if (had_product or had_presentation) else "MANUAL"
            suffix = confirm_note or "confirmado em revisao humana"
            merged_old = None
            if old_note and old_note.strip():
                try:
                    parsed_old = json.loads(old_note)
                except ValueError:
                    parsed_old = None
                if isinstance(parsed_old, dict):
                    merged_old = parsed_old
            if merged_old is not None:
                # Mantém o JSON do matcher legível: a confirmação entra como
                # chave em vez de texto solto depois do objeto.
                merged_old["confirmation"] = suffix
                if actor_user_id:
                    merged_old["confirmation_actor"] = str(actor_user_id)
                if avisos:
                    merged_old["confirmation_warnings"] = list(avisos)
                note = json.dumps(merged_old, ensure_ascii=False)
            else:
                if old_note and old_note.strip():
                    note = f"{old_note} ; {suffix}"
                else:
                    note = match_note or suffix
                if actor_user_id:
                    note = f"{note} (ator={actor_user_id})"
                if avisos:
                    note = f"{note} ; {' ; '.join(avisos)}"
            cur.execute(
                """
                UPDATE staging_lines
                   SET review_state = 'CONFIRMED',
                       reviewed     = TRUE,
                       product_id   = %s,
                       presentation_id = %s,
                       match_source = %s,
                       match_note   = %s
                 WHERE id = %s
                RETURNING review_state, reviewed, product_id, presentation_id,
                          match_source, match_note
                """,
                (product_id, presentation_id, new_source, note, line_id),
            )
        else:
            if match_note is None or not match_note.strip():
                raise ValueError("NO_MATCH requires a match_note explaining the reason")
            cur.execute(
                """
                UPDATE staging_lines
                   SET review_state = 'NO_MATCH',
                       reviewed     = TRUE,
                       product_id   = NULL,
                       presentation_id = NULL,
                       match_note   = %s
                 WHERE id = %s
                RETURNING review_state, reviewed, product_id, presentation_id,
                          match_source, match_note
                """,
                (match_note, line_id),
            )
            # ITEM 4 (card t_8bdd240c): a NO_MATCH line opens a catalogue
            # write request (decision D3, form 1). The request carries the
            # provenance and asserts NO identity -- publishing is the approval
            # act, a separate step. Same transaction: the decision and the
            # request are inseparable (a failure here reverts the decision).
            from services.catalog_requests import open_no_match_request
            catalog_request = open_no_match_request(
                conn, line_id, actor_user_id=actor_user_id
            )

        out = cur.fetchone()
        state, reviewed, pid, pres_id, source, note = out
        # A frase do cupom vira vínculo aprendido: a próxima nota do mesmo
        # mercado com a mesma frase casa sozinha.
        aprendido = False
        if (decision == DECISION_CONFIRMED and pres_id is not None
                and is_catalog_admin(actor_user_id)):
            aprendido = _aprender_descricao(cur, line_id, str(pres_id))
        result = {
            "line_id": line_id,
            "review_state": state,
            "reviewed": reviewed,
            "product_id": str(pid) if pid else None,
            "presentation_id": str(pres_id) if pres_id else None,
            "match_source": source,
            "match_note": note,
        }
        if decision == DECISION_NO_MATCH:
            result["catalog_request"] = catalog_request
        if aprendido:
            result["description_learned"] = True
        return result


# ---------------------------------------------------------------------------
# Confirmação determinística (regra aprovada por Jonas em 2026-12-15)
# ---------------------------------------------------------------------------
# A ingestão confirma sozinha apenas o vínculo que não depende de julgamento:
# GTIN DECLARADO pela fonte (reason `barcode_declared`, confiança 1.0) e
# descrição que já tem mapeamento naquela loja (`presentation_sources`,
# confiança 0.9). O código da loja que só passou no crivo GS1
# (`gtin_candidate_from_store_code`) é candidato verossímil sem número de
# confiança, e o nome canônico idêntico (`exact_name`, 0.8) é proposta do
# matcher: os dois continuam esperando decisão na tela.
AUTO_CONFIRM_RULES = {
    ("BARCODE", "barcode_declared"): "confirmado automaticamente (GTIN declarado)",
    ("DESCRIPTION", "description"): "confirmado automaticamente (descricao aprendida da loja)",
}


def auto_confirm_reason(match_source: Optional[str], match_note: Optional[str]) -> Optional[str]:
    """Rótulo da regra determinística que autoriza confirmar sozinho, ou None."""
    if not match_source:
        return None
    try:
        note = json.loads(match_note) if isinstance(match_note, str) and match_note.strip() else {}
    except ValueError:
        return None
    if not isinstance(note, dict):
        return None
    reason = str(note.get("reason") or "")
    label = AUTO_CONFIRM_RULES.get((str(match_source), reason))
    if label is None:
        return None
    if match_source == "BARCODE":
        if note.get("source_field") != "gtin":
            return None
        return label
    if match_source == "DESCRIPTION":
        if reason != "description" or note.get("confidence") != 0.9:
            return None
        return label
    return None


def _confirm_with_savepoint(
    conn,
    line_id,
    product_id,
    presentation_id,
    *,
    actor_user_id: Optional[str],
    confirm_note: Optional[str],
    require_no_warnings: bool,
) -> bool:
    """Confirma uma linha e isola a falha de validação num SAVEPOINT.

    A linha que a validação de medida recusa (conflicto explícito, ou aviso no
    caminho automático) fica como estava — PENDING e com a proposta visível —
    sem abortar o lote inteiro.
    """
    with tuple_cursor(conn) as cur:
        cur.execute("SAVEPOINT hs_review_confirm")
    try:
        apply_review_decision(
            conn, str(line_id), DECISION_CONFIRMED,
            product_id=str(product_id), presentation_id=str(presentation_id),
            actor_user_id=actor_user_id, confirm_note=confirm_note,
            require_no_warnings=require_no_warnings,
        )
    except ValueError:
        with tuple_cursor(conn) as cur:
            cur.execute("ROLLBACK TO SAVEPOINT hs_review_confirm")
        return False
    with tuple_cursor(conn) as cur:
        cur.execute("RELEASE SAVEPOINT hs_review_confirm")
    return True


def auto_confirm_deterministic_lines(conn, receipt_id: str) -> int:
    """Confirma na ingestão os vínculos determinísticos do matcher (ver regra acima)."""
    with tuple_cursor(conn) as cur:
        cur.execute("""
            SELECT id, product_id, presentation_id, match_source, match_note
              FROM staging_lines
             WHERE receipt_id = %s
               AND review_state IN ('PENDING', 'SKIPPED')
               AND discarded = FALSE
               AND product_id IS NOT NULL
               AND presentation_id IS NOT NULL
             ORDER BY line_no
        """, (str(receipt_id),))
        candidates = cur.fetchall()

    confirmed = 0
    for line_id, product_id, presentation_id, source, note in candidates:
        label = auto_confirm_reason(source, note)
        if label is None:
            continue
        if _confirm_with_savepoint(
            conn, line_id, product_id, presentation_id,
            actor_user_id=None, confirm_note=label, require_no_warnings=True,
        ):
            confirmed += 1
    return confirmed


def confirm_pending_proposals(
    conn, receipt_id: str, *, actor_user_id: Optional[str] = None
) -> dict:
    """Confirma em lote as linhas pendentes que já têm vínculo proposto.

    Ação explícita da revisão (botão "confirmar sugestões"): só alcança linha
    sem decisão e com `product_id` + `presentation_id` já preenchidos pelo
    matcher. Linha sem sugestão continua precisando de busca/curadoria, e a
    validação de medida do caminho humano segue valendo — linha que ela recusa
    permanece PENDING e é contada no resultado.
    """
    with tuple_cursor(conn) as cur:
        cur.execute("""
            SELECT id, product_id, presentation_id
              FROM staging_lines
             WHERE receipt_id = %s
               AND review_state IN ('PENDING', 'SKIPPED')
               AND discarded = FALSE
               AND product_id IS NOT NULL
               AND presentation_id IS NOT NULL
             ORDER BY line_no
        """, (str(receipt_id),))
        candidates = cur.fetchall()

    confirmed = conflict = 0
    for line_id, product_id, presentation_id in candidates:
        if _confirm_with_savepoint(
            conn, line_id, product_id, presentation_id,
            actor_user_id=actor_user_id,
            confirm_note="confirmado em lote na revisao (sugestao do matcher)",
            require_no_warnings=False,
        ):
            confirmed += 1
        else:
            conflict += 1

    with tuple_cursor(conn) as cur:
        cur.execute("""
            SELECT count(*) FROM staging_lines
             WHERE receipt_id = %s
               AND review_state IN ('PENDING', 'SKIPPED')
               AND discarded = FALSE
        """, (str(receipt_id),))
        remaining = cur.fetchone()[0]
    return {
        "confirmed_lines": confirmed,
        "conflict_lines": conflict,
        "remaining_pending_lines": int(remaining),
    }


def reopen_review_line(
    conn: psycopg2.extensions.connection,
    line_id: str,
    *,
    actor_user_id: Optional[str] = None,
) -> dict:
    """Desfaz a decisão de UMA linha e a devolve para PENDING.

    A decisão de revisão é explícita e registrada; desfazê-la também é, e com
    rastro: o texto da decisão anterior fica em `match_note` e a solicitação de
    catálogo aberta pelo "não é nenhum" é encerrada como REJECTED (o esquema não
    tem CANCELLED, e a linha que voltou a dever decisão não sustenta o pedido).

    Recusa (`ValueError`) em quatro casos, todos de estado:
      * linha inexistente ou descartada (fora da revisão por definição);
      * linha sem decisão (PENDING/SKIPPED não têm o que desfazer);
      * linha JÁ CONSOLIDADA -- o preço já está em `line_items`, e reabrir
        deixaria o mesmo item decidido em dois lugares.

    Não toca `discarded`, `quantity`, `unit_price`, nem qualquer valor da nota.
    """
    from services.catalog_requests import SOURCE_LINE_KEY

    with tuple_cursor(conn) as cur:
        cur.execute(
            "SELECT id, receipt_id, line_no, review_state, product_id, "
            "       presentation_id, match_source, match_note, discarded "
            "  FROM staging_lines WHERE id = %s FOR UPDATE",
            (line_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"staging line {line_id} not found")
        (_, receipt_id, line_no, state, product_id, presentation_id,
         match_source, match_note, discarded) = row
        if discarded:
            raise ValueError(
                f"staging line {line_id} is discarded and takes no review decision"
            )
        if state not in _DECIDED_STATES:
            raise ValueError(
                f"staging line {line_id} has no decision to undo ({state})"
            )

        cur.execute(
            "SELECT 1 FROM line_items li "
            "  JOIN purchase_notes pn ON pn.id = li.note_id "
            " WHERE pn.staging_receipt_id = %s AND li.line_no = %s",
            (receipt_id, line_no),
        )
        if cur.fetchone() is not None:
            raise ValueError(
                f"staging line {line_id} is already consolidated "
                f"(receipt {receipt_id}, line {line_no})"
            )

        # Desfazer a decisão desfaz o aprendizado: se a frase desta linha virou
        # mapeamento por ESTA confirmação, ela sai — senão a próxima nota
        # casaria de novo com o vínculo que a pessoa acabou de desfazer.
        if presentation_id is not None and is_catalog_admin(actor_user_id):
            _esquecer_descricao(cur, line_id, str(presentation_id))

        # O pedido que a linha abriu deixa de valer: encerra com o motivo, não
        # apaga -- o histórico do pedido é o que explica a decisão original.
        cur.execute(
            "UPDATE catalog_write_requests "
            "   SET status = 'REJECTED', reviewed_by = %s, decided_at = now(), "
            "       review_note = 'reaberta na revisão: a decisão anterior foi desfeita' "
            " WHERE kind = 'PRODUCT' AND status = 'OPEN' "
            "   AND payload->>%s = %s "
            " RETURNING id",
            (actor_user_id, SOURCE_LINE_KEY, str(line_id)),
        )
        encerrados = [r[0] for r in cur.fetchall()]

        nota = (match_note or "").strip()
        historico = f"decisão anterior {state} desfeita na revisão"
        nova_nota = f"{nota} ; {historico}" if nota else historico
        # `MANUAL` era a proveniência do vínculo humano: desfeito o vínculo, ela
        # não descreve mais nada. Proveniência do matcher continua verdadeira.
        nova_origem = "NONE" if match_source == "MANUAL" else match_source
        cur.execute(
            "UPDATE staging_lines "
            "   SET review_state = 'PENDING', reviewed = FALSE, "
            "       product_id = NULL, presentation_id = NULL, "
            "       match_source = %s, match_note = %s "
            " WHERE id = %s "
            " RETURNING review_state, reviewed, product_id, presentation_id, "
            "           match_source, match_note",
            (nova_origem, nova_nota, line_id),
        )
        state_out, reviewed, pid, pres, source, note = cur.fetchone()

        # Nota fechada com linha que NUNCA foi consolidada: a linha volta a dever
        # decisão, então a nota não pode continuar DONE -- nota "fechada" com
        # linha pendente é um estado que o resto do código não prevê (a
        # consolidação fecha por "nenhuma linha devendo decisão"). A transição e
        # o registro em `audit_log` são o que permitem completar uma nota
        # consolidada sem reabrir preço já gravado: linha consolidada continua
        # recusada acima.
        cur.execute(
            "SELECT status FROM staging_receipts WHERE id = %s FOR UPDATE",
            (receipt_id,),
        )
        row_nota = cur.fetchone()
        status_nota = row_nota[0] if row_nota else None
        nota_reaberta = False
        if status_nota == "DONE":
            cur.execute(
                "UPDATE staging_receipts SET status = 'IN_REVIEW' WHERE id = %s",
                (receipt_id,),
            )
            cur.execute(
                "INSERT INTO audit_log (user_id, table_name, operation, record_id, "
                "  before_data, after_data) "
                "VALUES (%s, 'staging_receipts', 'UPDATE', %s, %s::jsonb, %s::jsonb)",
                (
                    actor_user_id,
                    str(receipt_id),
                    json.dumps({"status": "DONE"}, ensure_ascii=False),
                    json.dumps(
                        {
                            "status": "IN_REVIEW",
                            "motivo": f"linha {line_no} reaberta na revisão "
                                      f"(nota já consolidada)",
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
            nota_reaberta = True
            status_nota = "IN_REVIEW"

    return {
        "line_id": line_id,
        "previous_state": state,
        "review_state": state_out,
        "reviewed": reviewed,
        "product_id": str(pid) if pid else None,
        "presentation_id": str(pres) if pres else None,
        "match_source": source,
        "match_note": note,
        "catalog_requests_closed": encerrados,
        "receipt_reopened": nota_reaberta,
        "receipt_status": status_nota,
    }


def _aprender_descricao(cur, line_id: str, presentation_id: str) -> bool:
    """Grava a frase do cupom como vínculo aprendido, no escopo da loja.

    O matcher casa descrição por igualdade contra `presentation_sources`. Sem
    gravar a confirmação humana aqui, a mesma frase ("PAD/PAO FRANCES kg
    FAB.PROPRIA") volta a pedir validação em toda nota seguinte — foi o que o
    Jonas apontou com o pão francês.

    Regras, todas de segurança do aprendizado:
      * só grava quando NÃO existe mapeamento para a frase nesta loja — se já
        existe e aponta para OUTRA apresentação, duas frases iguais com dois
        destinos é exatamente o caso ambíguo, e a revisão não escolhe escondido;
      * `match_source = 'MANUAL'` e `reviewed = TRUE` marcam a linha como
        aprendida na revisão, para o "Reabrir" poder desfazê-la sem tocar no
        que veio do carregador legado.
    """
    from services.matcher import normalize_text

    cur.execute(
        "SELECT sl.description_raw, sl.sale_unit, sr.store_id "
        "  FROM staging_lines sl JOIN staging_receipts sr ON sr.id = sl.receipt_id "
        " WHERE sl.id = %s",
        (line_id,),
    )
    row = cur.fetchone()
    if row is None:
        return False
    descricao, unidade, loja = row
    if not descricao or not str(descricao).strip() or loja is None:
        return False
    busca = normalize_text(descricao)
    if not busca:
        return False
    if not unidade or not str(unidade).strip():
        return False

    cur.execute(
        "SELECT presentation_id FROM presentation_sources "
        " WHERE store_id = %s AND description_search = %s",
        (loja, busca),
    )
    existentes = {str(r[0]) for r in cur.fetchall()}
    if existentes:
        # Já aprendido (ou conflitante): não sobrescreve.
        return False

    # `match_key` é coluna GERADA (regex da descrição): não entra no INSERT.
    cur.execute(
        "INSERT INTO presentation_sources "
        "  (presentation_id, store_id, sale_unit, description_raw, description_search, "
        "   match_source, reviewed) "
        "VALUES (%s, %s, %s, %s, %s, 'MANUAL', TRUE) "
        "ON CONFLICT ON CONSTRAINT uk_presentation_sources_store_key DO NOTHING",
        (presentation_id, loja, unidade, descricao, busca),
    )
    return cur.rowcount == 1


def _esquecer_descricao(cur, line_id: str, presentation_id: str) -> bool:
    """Desfaz o aprendizado quando a confirmação é desfeita.

    Só apaga o mapeamento que a própria revisão gravou (`match_source =
    'MANUAL'` + `reviewed`), e só o que aponta para esta apresentação com esta
    frase. O que veio do carregador legado fica.
    """
    from services.matcher import normalize_text

    cur.execute(
        "SELECT sl.description_raw, sr.store_id "
        "  FROM staging_lines sl JOIN staging_receipts sr ON sr.id = sl.receipt_id "
        " WHERE sl.id = %s",
        (line_id,),
    )
    row = cur.fetchone()
    if row is None:
        return False
    descricao, loja = row
    if not descricao or loja is None:
        return False
    cur.execute(
        "DELETE FROM presentation_sources "
        " WHERE store_id = %s AND description_search = %s AND presentation_id = %s "
        "   AND match_source = 'MANUAL' AND reviewed",
        (loja, normalize_text(descricao), presentation_id),
    )
    return cur.rowcount == 1


# ----------------------------------------------------------------------------
# Eligibility (piece 2)
# ----------------------------------------------------------------------------

# db/008: CONFIRMED already implies product_id + presentation_id. The rest
# of the eligibility rule is what ADR-0002 requires of a line before it may
# feed the trusted layer: the presentation must EXIST (identity of the
# commercial form), carry a RECOGNISED sale unit (the unit the receipt
# charged), a POSITIVE conversion factor (the comparison base), and the
# line values must satisfy the constraints line_items itself enforces --
# most visibly quantity > 0, which staging deliberately allows at zero.
_ELIGIBILITY_SQL = """
    SELECT sl.review_state,
           sl.quantity, sl.unit_price, sl.discount_line, sl.line_total,
           sl.product_id, sl.presentation_id,
           p.factor_base, p.sale_unit_recognized
      FROM staging_lines sl
      LEFT JOIN presentations p
        ON p.id = sl.presentation_id
       AND p.product_id = sl.product_id
     WHERE sl.id = %s
"""


def line_eligibility(
    conn: psycopg2.extensions.connection, line_id: str
) -> tuple[bool, Optional[str]]:
    """(eligible, reason) for one staging line.

    eligible == True means the line may be written to line_items as-is:
    approved (CONFIRMED), linked to a real presentation that carries a
    recognised sale unit and a positive conversion factor, and with values
    that satisfy the trusted layer's own constraints.

    The reason is None when eligible; otherwise it names the first failed
    check, in the order the business reads them.
    """
    with tuple_cursor(conn) as cur:
        cur.execute(_ELIGIBILITY_SQL, (line_id,))
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"staging line {line_id} not found")

        (state, quantity, unit_price, discount, line_total,
         product_id, presentation_id, factor, sale_unit) = row

        if state != DECISION_CONFIRMED:
            return False, f"estado {state} (nao ha aprovacao da revisao humana)"
        if presentation_id is None or product_id is None:
            return False, "vínculo incompleto (produto ou apresentação ausente)"
        if factor is None:
            return False, "apresentação não encontrada para o produto"
        if sale_unit is None:
            return False, "unidade de venda não reconhecida na apresentação"
        if factor <= 0:
            return False, "fator de conversão não positivo"
        if quantity is None or quantity <= 0:
            return False, "quantidade deve ser maior que zero"
        if unit_price is None or unit_price < 0:
            return False, "preço unitário negativo"
        if discount is None or discount < 0:
            return False, "desconto negativo"
        if line_total is None or line_total < 0:
            return False, "total da linha negativo"
        return True, None


# ----------------------------------------------------------------------------
# The approved batch: header blockers + transactional write (pieces 3, 5, 6)
# ----------------------------------------------------------------------------

# Rounding noise, not a business fact: a declared total that differs from
# the sum of the rounded line totals by at most one cent is a sound note
# (the tax authority rounds the LINE). Anything above is an unexplained
# divergence -- decision 2 of t_11fea91d blocks the whole note for it.
DEFAULT_TOLERANCE = Decimal("0.01")


def header_blockers(
    conn: psycopg2.extensions.connection,
    receipt_id: str,
    *,
    tolerance: Decimal = DEFAULT_TOLERANCE,
) -> list[str]:
    """Whole-note blockers (decision 2): the only conditions that stop the
    ENTIRE note, not just one line.

      * store_id IS NULL        -- the note says nothing about where it was
                                   bought; the trusted layer requires a store.
      * issued_at IS NULL       -- purchase_notes.purchase_date is NOT NULL
                                   and decision 3 fills it with the DECLARED
                                   date; with none there is nothing honest to
                                   write. The pending is resolved in review,
                                   never invented here.
      * unexplained divergence  -- |total_gross - sum(line_total)| above the
                                   rounding tolerance, with no explanation.
      * no total to register   -- neither amount_paid nor a derivable
                                   total_gross - discount_total exists.

    An identification doubt is NOT a blocker: it is a local pending item.
    """
    with tuple_cursor(conn) as cur:
        cur.execute(
            """
            SELECT store_id, issued_at, total_gross, discount_total,
                   amount_paid, total_computed
              FROM staging_receipts
             WHERE id = %s
            """,
            (receipt_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"staging receipt {receipt_id} not found")

        store_id, issued_at, total_gross, discount, amount_paid, computed = row
        blockers: list[str] = []

        if store_id is None:
            blockers.append("estabelecimento ausente (store_id NULL)")
        if issued_at is None:
            blockers.append(
                "data declarada ausente (issued_at NULL): a revisao humana informa "
                "a data da nota, nunca a data da revisao"
            )
        if total_gross is not None and computed is not None:
            gap = abs(total_gross - computed)
            if gap > tolerance:
                blockers.append(
                    f"divergencia de total nao explicada: declarado {total_gross} "
                    f"vs soma das linhas {computed} (gap {gap} > tolerancia {tolerance})"
                )
        if amount_paid is None and total_gross is None:
            blockers.append("total pago desconhecido (amount_paid e total_gross NULL)")

        return blockers


def get_receipt_progress(conn: psycopg2.extensions.connection, receipt_id: str) -> dict:
    """Consolidation progress of one receipt -- what the screen reads.

    complete means every non-discarded line is either consolidated or
    resolved as NO_MATCH. PENDING/SKIPPED lines make the note incomplete;
    a note with a consolidated batch is NEVER presented as complete while
    lines are still owed a decision (decision 1).
    """
    with tuple_cursor(conn) as cur:
        cur.execute(
            """
            SELECT status, store_id, issued_at
              FROM staging_receipts WHERE id = %s
            """,
            (receipt_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"staging receipt {receipt_id} not found")
        status, store_id, issued_at = row

        cur.execute(
            """
            SELECT review_state, count(*)
              FROM staging_lines
             WHERE receipt_id = %s AND NOT discarded
             GROUP BY review_state
            """,
            (receipt_id,),
        )
        by_state = {state: n for state, n in cur.fetchall()}
        pending = by_state.get("PENDING", 0) + by_state.get("SKIPPED", 0)

        cur.execute(
            """
            SELECT n.id, count(li.id)
              FROM purchase_notes n
              LEFT JOIN line_items li ON li.note_id = n.id
             WHERE n.staging_receipt_id = %s
             GROUP BY n.id
             ORDER BY n.created_at
             LIMIT 1
            """,
            (receipt_id,),
        )
        note_row = cur.fetchone()
        note_id = str(note_row[0]) if note_row else None
        consolidated = note_row[1] if note_row else 0

    confirmed = by_state.get("CONFIRMED", 0)
    # complete means: every confirmed line is already in the trusted layer
    # AND no line is still owed a decision. A blocked note whose confirmed
    # lines were never written is INCOMPLETE, however clean its header is.
    complete = note_id is not None and pending == 0 and confirmed == consolidated

    return {
        "receipt_id": receipt_id,
        "status": status,
        "store_known": store_id is not None,
        "declared_date": issued_at,
        "total_lines": sum(by_state.values()),
        "confirmed_lines": confirmed,
        "pending_lines": pending,
        "no_match_lines": by_state.get("NO_MATCH", 0),
        "purchase_note_id": note_id,
        "consolidated_line_count": consolidated,
        "has_note": note_id is not None,
        "complete": complete,
        "incomplete": not complete,
    }


def consolidate_receipt(
    conn: psycopg2.extensions.connection,
    receipt_id: str,
    *,
    actor_user_id: Optional[str] = None,
    tolerance: Decimal = DEFAULT_TOLERANCE,
) -> dict:
    """Consolidate the approved lines of one receipt into the trusted layer.

    Transactional by lot: the note, its lines and the receipt status move
    together -- a failure reverts the whole lot, never affecting lots
    consolidated before (ADR-0002 / ADR-0006).

    * Whole-note blockers (decision 2) stop everything; nothing is written.
    * Eligible lines (piece 2) are written; PENDING/SKIPPED stay in staging.
    * purchase_date is the DECLARED date (decision 3); amount_paid is the
      receipt's own total, registered once and never apportioned across the
      lines (decision 5); the access key is copied when the source ref is a
      44-digit NFC-e key.
    * The receipt ends DONE only when no line is still owed a decision,
      IN_REVIEW while any is (decision 1: partial is not incomplete-by-error).
    """
    blockers = header_blockers(conn, receipt_id, tolerance=tolerance)
    if blockers:
        progress = get_receipt_progress(conn, receipt_id)
        return {
            "receipt_id": receipt_id,
            "written": False,
            "status": progress["status"],
            "blockers": blockers,
            "purchase_note_id": None,
            "consolidated_lines": 0,
            "pending_lines": progress["pending_lines"],
            "complete": False,
        }

    progress = get_receipt_progress(conn, receipt_id)

    # -- the lot: eligibility, note, lines and status move together -----------
    # Eligibility runs INSIDE the transaction on purpose: a failure after
    # the first line was written must revert the whole lot (the lot is the
    # unit of consistency, not the line).
    with conn:
        with tuple_cursor(conn) as cur:
            cur.execute(
                """
                SELECT id, line_no, review_state FROM staging_lines
                 WHERE receipt_id = %s AND NOT discarded
                 ORDER BY line_no
                """,
                (receipt_id,),
            )
            linhas = cur.fetchall()
            line_ids = [str(r[0]) for r in linhas]
            line_no_por_id = {str(r[0]): r[1] for r in linhas}
            estado_por_id = {str(r[0]): r[2] for r in linhas}

            # Uma leitura de elegibilidade por linha: a mesma resposta decide o
            # que será escrito e o que precisa virar bloqueio.
            elegibilidade = {lid: line_eligibility(conn, lid) for lid in line_ids}
            eligible = [lid for lid in line_ids if elegibilidade[lid][0]]

            # Aprovada que a elegibilidade recusa não pode sumir: ela não entra
            # em `line_items`, não é PENDING e, sem este bloqueio, a nota fecharia
            # DONE com um item aprovado fora da camada confiável (R1).
            bloqueios_aprovadas = [
                f"linha {line_no_por_id[lid]} aprovada nao pode ser consolidada: "
                f"{elegibilidade[lid][1]}"
                for lid in line_ids
                if estado_por_id[lid] == DECISION_CONFIRMED and not elegibilidade[lid][0]
            ]
            if not eligible:
                # Nothing approved yet: the note stays under review. It is
                # marked incomplete by its own pending lines -- never
                # presented as done.
                if progress["status"] not in ("IN_REVIEW", "DONE"):
                    cur.execute(
                        "UPDATE staging_receipts SET status = 'IN_REVIEW' WHERE id = %s",
                        (receipt_id,),
                    )
                return {
                    "receipt_id": receipt_id,
                    "written": False,
                    "status": "IN_REVIEW",
                    "blockers": bloqueios_aprovadas,
                    "purchase_note_id": progress["purchase_note_id"],
                    "consolidated_lines": 0,
                    "pending_lines": progress["pending_lines"],
                    "complete": False,
                }

            cur.execute(
                """
                SELECT user_id, store_id, source_ref, issued_at,
                       amount_paid, total_gross, discount_total
                  FROM staging_receipts WHERE id = %s
                """,
                (receipt_id,),
            )
            (user_id, store_id, source_ref, issued_at,
             amount_paid, total_gross, discount) = cur.fetchone()

            # decision 5: the total paid is the receipt's own, registered
            # once. When the receipt did not state it, the honest value is
            # the declared gross minus the declared discount -- never an
            # invention, and never apportioned across the lines.
            paid = amount_paid
            if paid is None and total_gross is not None:
                paid = total_gross - (discount or Decimal("0"))

            digits = re.sub(r"\D", "", source_ref) if source_ref else ""
            access_key = digits if len(digits) == 44 else None

            # decision 4: the receipt's unique link (user_id, source,
            # source_ref_norm -- uq_staging_receipts_source, db/004) is the
            # identity the note inherits through staging_receipt_id. No new
            # column. The index uq_purchase_notes_staging_receipt (db/021)
            # is the arbiter: INSERT ... ON CONFLICT DO NOTHING makes the
            # second concurrent execution wait for the first, then the
            # SELECT below reads the note the first one wrote. FOR UPDATE
            # on an absent row takes no lock at all (no gap lock), so the
            # old pattern forked the note under concurrency.
            cur.execute(
                """
                INSERT INTO purchase_notes
                    (user_id, store_id, staging_receipt_id, access_key,
                     purchase_date, amount_paid)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (staging_receipt_id)
                WHERE staging_receipt_id IS NOT NULL
                DO NOTHING
                RETURNING id
                """,
                (user_id, store_id, receipt_id, access_key, issued_at, paid),
            )
            row = cur.fetchone()
            if row is None:
                # Either the note already existed (created by this transaction
                # or by a concurrent one that just committed) or the INSERT
                # was skipped by ON CONFLICT. The SELECT below reads it.
                cur.execute(
                    """
                    SELECT id FROM purchase_notes
                     WHERE staging_receipt_id = %s
                    """,
                    (receipt_id,),
                )
                note_id = cur.fetchone()[0]
            else:
                note_id = row[0]

            for lid in eligible:
                cur.execute(
                    """
                    SELECT line_no, product_id, presentation_id, unit_price,
                           quantity, discount_line, line_total
                      FROM staging_lines WHERE id = %s
                    """,
                    (lid,),
                )
                (line_no, product_id, presentation_id, unit_price,
                 quantity, discount_line, line_total) = cur.fetchone()
                # uk_line_items_note_line (db/002) is the line-level guard:
                # a retry of an already-written line conflicts on
                # (note_id, line_no) and is skipped, never duplicated.
                cur.execute(
                    """
                    INSERT INTO line_items
                        (note_id, product_id, presentation_id, line_no,
                         unit_price, quantity, discount_line, line_total)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (note_id, line_no) DO NOTHING
                    """,
                    (note_id, product_id, presentation_id, line_no,
                     unit_price, quantity, discount_line, line_total),
                )
                # base_price and base_unit come from the schema's own trigger
                # (tr_line_items_base_price); the service never computes or
                # overrides them.

            # the idempotent answer: how many lines the note carries NOW.
            # A retry that inserted nothing answers the same total as the
            # run that wrote them -- the operation converges (piece 4).
            cur.execute(
                "SELECT count(*) FROM line_items WHERE note_id = %s",
                (note_id,),
            )
            consolidated = cur.fetchone()[0]

            cur.execute(
                """
                SELECT review_state FROM staging_lines
                 WHERE receipt_id = %s AND NOT discarded
                """,
                (receipt_id,),
            )
            undecided = sum(
                1 for (state,) in cur.fetchall() if state in ("PENDING", "SKIPPED")
            )
            # DONE exige as duas condições: nenhuma linha devendo decisão E
            # nenhuma aprovada recusada pela elegibilidade.
            new_status = (
                "DONE" if undecided == 0 and not bloqueios_aprovadas else "IN_REVIEW"
            )
            cur.execute(
                "UPDATE staging_receipts SET status = %s WHERE id = %s",
                (new_status, receipt_id),
            )

    return {
        "receipt_id": receipt_id,
        "written": True,
        "status": new_status,
        "blockers": bloqueios_aprovadas,
        "purchase_note_id": str(note_id),
        "consolidated_lines": consolidated,
        "pending_lines": undecided,
        "complete": undecided == 0 and not bloqueios_aprovadas,
    }

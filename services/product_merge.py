#!/usr/bin/env python3
"""home_shopper -- fusao de produtos duplicados (soft-delete reversivel).

O QUE ESTA OPERACAO FAZ
    Recebe um `survivor` e uma lista de `duplicate_ids` e move TUDO que
    apontava para os duplicados para o survivor, numa transacao so:

        presentations           produto dono (colapsando formas identicas)
        presentation_sources    herdadas pelo form que sobreviveu
        presentation_identifiers GTINs, idem
        line_items              par (presentation_id, product_id)
        staging_lines           par (presentation_id, product_id)
        price_refs              observacao agregada
        price_alerts            alerta entregue
        product_attributes      atributo de categoria
        products                duplicado marcado com merged_into + merged_at

    `product_brand_audit` NAO e re-apontado: e trilha historica imutavel
    (db/026) e diz de QUEM era a marca quando ela foi escrita. Re-apontar a
    trilha reescreveria o passado -- o oposto de auditar.

O QUE ELA NAO FAZ
    Nao apaga produto (o duplicado fica com `merged_into`, db/030), nao funde
    automaticamente (`merged_into` so muda por chamada explicita de admin) e
    nao decide marca: a marca do survivor nao e sobrescrita nem completada --
    escrita de marca tem procedencia e caminho auditado proprios (db/026).

POR QUE UMA CONEXAO ADMINISTRATIVA
    `line_items`, `price_refs`, `price_alerts` e `staging_lines` estao sob RLS
    por titular (db/020). Fundir dois produtos significa re-apontar a compra
    de OUTRAS pessoas: o papel da aplicacao (`hs_app`) nao enxerga essas
    linhas. A rota abre `get_admin_connection()` e so pode ser chamada sob
    `require_catalog_admin`.

POR QUE O MOVIMENTO DE APRESENTACAO E UMA INSTRUCAO SO
    `line_items` e `staging_lines` tem FK COMPOSTA para
    `presentations (id, product_id)`. Trocar o produto da apresentacao e o
    produto da linha em instrucoes separadas quebra a FK em qualquer ordem:

        pai primeiro  -> fk_line_items_presentation recusa (filho ainda aponta
                         para o par antigo);
        filho primeiro -> o trigger compute_base_price nao acha o fator novo e
                         levanta.

    Um unico comando com CTEs que alteram dados resolve os dois lados dentro
    do mesmo statement: os triggers de FK sao AFTER ROW e so disparam no fim,
    quando o par novo ja existe. Verificado no banco antes de escrever isto.

    O `base_price` NAO muda: a apresentacao leva o proprio `factor_base`
    junto, e o trigger recalcula `unit_price / factor_base` com o MESMO
    divisor. Apresentacoes identicas (mesma forma) que divirjam no
    `factor_base` sao recusadas com 409 -- colapsar duas delas seria reescrever
    preco historico, que e exatamente o que db/005 proibe.

POR QUE price_refs PODE PERDER LINHA
    `price_refs` e DERIVADO: `scripts/load_price_refs.py` o escreve a partir de
    `v_price_aggregation`, que agrega `line_items`. Quando o duplicado tem uma
    observacao no mesmo (titular, loja, data) do survivor, a chave unica
    (`uk_price_refs_user_product_store_date`) nao aceita as duas: a do survivor
    fica e a do duplicado sai. Nada e perdido de verdade -- as `line_items`
    que a originaram ja foram movidas para o survivor e a proxima execucao do
    loader recalcula a linha a partir delas. Os alertas que apontavam para a
    linha removida sao religados ao `price_ref_id` que ficou, para nao perderem
    o vinculo.

ROLLBACK
    `UPDATE products SET merged_into = NULL, merged_at = NULL` (os dois juntos,
    ck_products_merged_coerente) e re-apontar as linhas de volta pelo mesmo
    caminho. O estado de fusao e reversivel; o que foi apenas derivado
    (`price_refs`) volta na proxima execucao do loader.

POR QUE A TRANSACAO CARREGA O ATOR
    `line_items` tem gatilho de auditoria (`tr_line_items_audit`, db/003) e ele
    assina a linha com `current_setting('app.user_id')`. A conexao
    administrativa nao passa por `set_config` (nao ha titular unico: a fusao
    atravessa varios), entao sem esta atribuicao os UPDATEs de `line_items`
    entrariam em `audit_log` com `user_id = NULL` -- uma trilha que registra o
    que mudou e nao registra quem mandou mudar. `set_config(..., true)` e local
    a transacao: morre no commit/rollback e nao vaza para outra conexao.
"""
from __future__ import annotations

import json
from typing import Any, Optional
from uuid import UUID

import psycopg2.extensions

from services.cursors import tuple_cursor

# Contadores que a resposta devolve. Toda tabela tocada aparece aqui: um numero
# que nao existe e mais honesto que um zero inventado, mas o contrato precisa do
# conjunto fixo para o consumidor nao adivinhar.
COUNT_KEYS = (
    "presentations_moved",
    "presentations_collapsed",
    "presentation_sources",
    "presentation_identifiers",
    "line_items",
    "staging_lines",
    "price_refs",
    "price_refs_collapsed",
    "price_alerts",
    "product_attributes",
    "product_attributes_collapsed",
)


class MergeError(Exception):
    """Erro de dominio da fusao. A rota traduz `status_code` para HTTP."""

    status_code = 500

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class MergeNotFound(MergeError):
    """Produto (survivor ou duplicado) inexistente."""

    status_code = 404


class MergeConflict(MergeError):
    """Conflito de dominio que o banco recusaria ou que perderia um fato."""

    status_code = 409


class MergeInvalid(MergeError):
    """Pedido incoerente antes de qualquer escrita."""

    status_code = 422


def _as_uuid(value: Any, *, field: str) -> UUID:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise MergeNotFound(f"Produto não encontrado: {field}") from None


def merge_products(
    conn: psycopg2.extensions.connection,
    survivor_id: Any,
    duplicate_ids: Any,
    *,
    actor_user_id: Optional[str] = None,
) -> dict:
    """Funde `duplicate_ids` no `survivor`, numa transacao so.

    Nao faz commit nem rollback: a transacao e do chamador (a rota fecha em
    `commit` apos o retorno, e em `rollback` no tratamento de erro). Levanta
    `MergeInvalid` (422), `MergeNotFound` (404) ou `MergeConflict` (409) com
    `detail` pronto para o fio.
    """
    survivor_uuid = _as_uuid(survivor_id, field="survivor_id")

    if not isinstance(duplicate_ids, (list, tuple)):
        raise MergeInvalid("duplicate_ids deve ser uma lista de ids de produto")
    if not duplicate_ids:
        raise MergeInvalid("Informe ao menos um produto duplicado em duplicate_ids")

    duplicates: list[UUID] = []
    for raw in duplicate_ids:
        candidate = _as_uuid(raw, field="duplicate_ids")
        if candidate == survivor_uuid:
            raise MergeInvalid(
                "O produto survivor não pode estar em duplicate_ids (auto-fusão)"
            )
        if candidate not in duplicates:
            duplicates.append(candidate)

    counts = {key: 0 for key in COUNT_KEYS}

    with tuple_cursor(conn) as cur:
        _attribute_session(cur, actor_user_id)
        rows = _lock_products(cur, [survivor_uuid, *duplicates])
        survivor = rows.get(survivor_uuid)
        if survivor is None:
            raise MergeNotFound(f"Produto não encontrado: {survivor_uuid}")

        missing = [str(uid) for uid in duplicates if uid not in rows]
        if missing:
            raise MergeNotFound(f"Produto não encontrado: {', '.join(missing)}")

        if survivor["merged_into"] is not None:
            raise MergeConflict(
                f"O produto {survivor_uuid} já foi fundido em {survivor['merged_into']}; "
                "use o survivor final"
            )

        for uid in duplicates:
            if rows[uid]["merged_into"] is not None:
                raise MergeConflict(
                    f"O produto {uid} já foi fundido em {rows[uid]['merged_into']}"
                )

        for uid in duplicates:
            _check_same_unit_and_brand(survivor, rows[uid])
            _check_attributes_compatible(cur, survivor, uid)

        per_duplicate: dict[UUID, dict[str, int]] = {}
        for uid in duplicates:
            local = {key: 0 for key in COUNT_KEYS}
            _move_presentations(cur, survivor_uuid, uid, local)
            _move_staging_without_presentation(cur, survivor_uuid, uid, local)
            _move_price_refs(cur, survivor_uuid, uid, local)
            _move_price_alerts(cur, survivor_uuid, uid, local)
            _move_attributes(cur, survivor_uuid, uid, local)
            per_duplicate[uid] = local
            for key in COUNT_KEYS:
                counts[key] += local[key]

        merged_at = _mark_merged(cur, survivor_uuid, duplicates, per_duplicate,
                                 actor_user_id, rows)

    merged = [
        {"id": str(uid), "name": rows[uid]["name"]} for uid in duplicates
    ]
    return {
        "survivor": {
            "id": str(survivor_uuid),
            "name": survivor["name"],
            "brand": survivor["brand"],
            "base_unit": survivor["base_unit"],
            "category_id": str(survivor["category_id"]) if survivor["category_id"] else None,
        },
        "merged": merged,
        "merged_at": merged_at,
        "counts": counts,
    }


# ---------------------------------------------------------------------------
# Validacoes anteriores a qualquer escrita
# ---------------------------------------------------------------------------

def _attribute_session(cur, actor_user_id: Optional[str]) -> None:
    """Assina a transacao com o ator, para os gatilhos de auditoria.

    `tr_line_items_audit` (db/003) grava `user_id = current_setting(
    'app.user_id')`. A conexao administrativa nao define esse ajuste (nao ha um
    titular unico: a fusao atravessa os titulares do catalogo), entao sem isto
    as linhas de auditoria geradas pelos UPDATEs de `line_items` nasceriam com
    ator nulo. `set_config(..., true)` vale ate o fim da transacao.

    Ator ausente ou fora do formato UUID apenas nao assina: o gatilho faz
    `current_setting(...)::UUID`, e um valor malformado derrubaria o UPDATE com
    22P02 -- recusar a fusao inteira por causa da assinatura seria pior.
    """
    if not actor_user_id:
        return
    try:
        UUID(str(actor_user_id))
    except (ValueError, AttributeError, TypeError):
        return
    cur.execute("SELECT set_config('app.user_id', %s, true)", (str(actor_user_id),))


_PRODUCT_COLUMNS = """
    SELECT id, name, brand, base_unit::text AS base_unit, category_id,
           merged_into, merged_at
      FROM products
     WHERE id = ANY(%s::uuid[])
     ORDER BY id
       FOR UPDATE
"""


def _lock_products(cur, ids: list[UUID]) -> dict[UUID, dict]:
    """Le e trava as linhas de `products` como DICT, na mesma transacao.

    `FOR UPDATE` e o que serializa duas chamadas concorrentes: a segunda espera
    a primeira terminar e ja ve `merged_into` preenchido (409) em vez de mover
    as mesmas linhas duas vezes.
    """
    cur.execute(_PRODUCT_COLUMNS, ([str(uid) for uid in ids],))
    columns = [desc[0] for desc in cur.description]
    # A chave e normalizada para UUID: o driver pode devolver `uuid` ou `str`
    # conforme o adaptador registrado, e o chamador procura por UUID.
    return {UUID(str(row[0])): dict(zip(columns, row)) for row in cur.fetchall()}


def _check_same_unit_and_brand(survivor: dict, duplicate: dict) -> None:
    if survivor["base_unit"] != duplicate["base_unit"]:
        raise MergeConflict(
            f"Unidade-base diverge entre {survivor['id']} ({survivor['base_unit']}) "
            f"e {duplicate['id']} ({duplicate['base_unit']}): preços em unidades "
            "diferentes não são comparáveis"
        )
    brand_a = (survivor["brand"] or "").strip().casefold() or None
    brand_b = (duplicate["brand"] or "").strip().casefold() or None
    if brand_a is not None and brand_b is not None and brand_a != brand_b:
        raise MergeConflict(
            f"Marca conflitante: survivor '{survivor['brand']}' vs duplicado "
            f"'{duplicate['brand']}' ({duplicate['id']}); resolver antes de fundir"
        )


_ATTRIBUTE_ROWS = """
    SELECT id, attribute, value_text, value_boolean
      FROM product_attributes
     WHERE product_id = %s
     ORDER BY attribute, id
"""


def _check_attributes_compatible(cur, survivor: dict, duplicate_id: UUID) -> None:
    """Recusa antes de escrever o que o banco recusaria no meio do caminho.

    Duas regras, e nenhuma delas inventa valor:
      * `uk_product_attributes_product_attribute` nao aceita o mesmo atributo
        duas vezes no survivor. Valores iguais sao redundancia (a linha do
        duplicado sai); valores diferentes sao um fato contraditorio e param a
        fusao com 409.
      * `fk_product_attributes_product (product_id, category_id)` obriga o
        atributo a viver na categoria do survivor, e o atributo tem de estar
        declarado nessa categoria (`fk_product_attributes_category_attribute`).
        Duplicado sem categoria ou com atributo nao declarado no destino -> 409
        com o nome do atributo, nunca um 500 de FK.
    """
    cur.execute(_ATTRIBUTE_ROWS, (str(survivor["id"]),))
    survivor_attributes = {row[1]: (row[2], row[3]) for row in cur.fetchall()}

    cur.execute(_ATTRIBUTE_ROWS, (str(duplicate_id),))
    duplicate_attributes = cur.fetchall()
    if not duplicate_attributes:
        return

    if survivor["category_id"] is None:
        raise MergeConflict(
            f"O survivor {survivor['id']} não tem categoria e o duplicado "
            f"{duplicate_id} tem atributos de categoria: atribuir categoria ao "
            "survivor antes de fundir"
        )

    for _row_id, attribute, value_text, value_boolean in duplicate_attributes:
        existing = survivor_attributes.get(attribute)
        if existing is not None:
            if existing != (value_text, value_boolean):
                raise MergeConflict(
                    f"Atributo '{attribute}' com valores conflitantes entre survivor "
                    f"e duplicado {duplicate_id}: resolver antes de fundir"
                )
            continue
        cur.execute(
            "SELECT 1 FROM category_attributes WHERE category_id = %s AND attribute = %s",
            (str(survivor["category_id"]), attribute),
        )
        if cur.fetchone() is None:
            raise MergeConflict(
                f"Atributo '{attribute}' do duplicado {duplicate_id} não está "
                "declarado para a categoria do survivor"
            )


# ---------------------------------------------------------------------------
# Movimento das apresentacoes (forma + linhas)
# ---------------------------------------------------------------------------

_FORM_FIELDS = (
    "sale_unit_recognized",
    "content_kind",
    "content_quantity",
    "content_unit",
    "container_type",
    "multipack_quantity",
)

_PRESENTATIONS_OF_PRODUCT = """
    SELECT id, factor_base,
           sale_unit_recognized::text AS sale_unit_recognized,
           content_kind::text         AS content_kind,
           content_quantity,
           content_unit::text         AS content_unit,
           container_type::text       AS container_type,
           multipack_quantity
      FROM presentations
     WHERE product_id = %s
     ORDER BY id
"""

_IDENTICAL_FORM = """
    SELECT id, factor_base
      FROM presentations
     WHERE product_id = %s
       AND sale_unit_recognized IS NOT DISTINCT FROM %s::sale_unit_recognized
       AND content_kind           IS NOT DISTINCT FROM %s::content_kind
       AND content_quantity       IS NOT DISTINCT FROM %s
       AND content_unit           IS NOT DISTINCT FROM %s::base_unit
       AND container_type         IS NOT DISTINCT FROM %s::container_type
       AND multipack_quantity     IS NOT DISTINCT FROM %s
"""

# O comando que move apresentacoes SEM colapso. Ver o cabecalho do modulo: os
# tres UPDATEs acontecem no mesmo statement porque as FKs compostas de
# line_items/staging_lines so podem ser validadas com o par novo completo.
_MOVE_PRESENTATIONS = """
WITH moved AS (
    UPDATE presentations
       SET product_id = %s
     WHERE id = ANY(%s::uuid[])
 RETURNING id
), items AS (
    UPDATE line_items
       SET product_id = %s
     WHERE presentation_id IN (SELECT id FROM moved)
 RETURNING id
), staged AS (
    UPDATE staging_lines
       SET product_id = %s
     WHERE presentation_id IN (SELECT id FROM moved)
 RETURNING id
)
SELECT (SELECT count(*) FROM moved),
       (SELECT count(*) FROM items),
       (SELECT count(*) FROM staged)
"""


def _move_presentations(cur, survivor_id: UUID, duplicate_id: UUID, counts: dict) -> None:
    cur.execute(_PRESENTATIONS_OF_PRODUCT, (str(duplicate_id),))
    presentations = cur.fetchall()

    to_move: list[UUID] = []
    for presentation in presentations:
        (presentation_id, factor_base, *form) = presentation
        cur.execute(_IDENTICAL_FORM, (str(survivor_id), *form))
        survivor_form = cur.fetchone()

        if survivor_form is None:
            to_move.append(presentation_id)
            continue

        survivor_presentation_id, survivor_factor = survivor_form
        if survivor_factor != factor_base:
            raise MergeConflict(
                f"Apresentações idênticas com factor_base divergente "
                f"({survivor_presentation_id}={survivor_factor} vs "
                f"{presentation_id}={factor_base}): colapsar reescreveria preço "
                "histórico; resolver antes de fundir"
            )
        _collapse_presentation(cur, survivor_id, survivor_presentation_id,
                               presentation_id, counts)

    if to_move:
        cur.execute(_MOVE_PRESENTATIONS,
                    (str(survivor_id), [str(uid) for uid in to_move],
                     str(survivor_id), str(survivor_id)))
        moved, items, staged = cur.fetchone()
        counts["presentations_moved"] += moved
        counts["line_items"] += items
        counts["staging_lines"] += staged


def _collapse_presentation(cur, survivor_id: UUID, survivor_presentation_id: UUID,
                           duplicate_presentation_id: UUID, counts: dict) -> None:
    """Funde o form do duplicado no form identico do survivor e o descarta.

    A ordem importa: filhos primeiro, apresentacao por ultimo. Cada statement e
    valido sozinho -- ao contrario do movimento (que troca o produto dos dois
    lados), aqui o `product_id` da apresentacao que fica NAO muda.
    """
    cur.execute(
        "UPDATE line_items SET presentation_id = %s, product_id = %s "
        "WHERE presentation_id = %s",
        (str(survivor_presentation_id), str(survivor_id),
         str(duplicate_presentation_id)),
    )
    counts["line_items"] += cur.rowcount

    cur.execute(
        "UPDATE staging_lines SET presentation_id = %s, product_id = %s "
        "WHERE presentation_id = %s",
        (str(survivor_presentation_id), str(survivor_id),
         str(duplicate_presentation_id)),
    )
    counts["staging_lines"] += cur.rowcount

    # `presentation_sources` e `presentation_identifiers` cairiam por CASCADE
    # com a apresentacao; re-apontar preserva a grafia de cada loja e os GTINs.
    cur.execute(
        "UPDATE presentation_sources SET presentation_id = %s WHERE presentation_id = %s",
        (str(survivor_presentation_id), str(duplicate_presentation_id)),
    )
    counts["presentation_sources"] += cur.rowcount

    cur.execute(
        "UPDATE presentation_identifiers SET presentation_id = %s "
        "WHERE presentation_id = %s",
        (str(survivor_presentation_id), str(duplicate_presentation_id)),
    )
    counts["presentation_identifiers"] += cur.rowcount

    cur.execute("DELETE FROM presentations WHERE id = %s",
                (str(duplicate_presentation_id),))
    counts["presentations_collapsed"] += 1


def _move_staging_without_presentation(cur, survivor_id: UUID, duplicate_id: UUID,
                                       counts: dict) -> None:
    """Linhas de staging presas so ao produto (sem apresentacao) tambem migram.

    A FK composta com `presentation_id` NULL nao e verificada; sem este passo a
    linha continuaria apontando para o produto fundido.
    """
    cur.execute(
        "UPDATE staging_lines SET product_id = %s "
        "WHERE product_id = %s AND presentation_id IS NULL",
        (str(survivor_id), str(duplicate_id)),
    )
    counts["staging_lines"] += cur.rowcount


# ---------------------------------------------------------------------------
# Observacoes agregadas e alertas
# ---------------------------------------------------------------------------

_COLLIDING_PRICE_REFS = """
    SELECT d.id, s.id
      FROM price_refs d
      JOIN price_refs s
        ON s.user_id  = d.user_id
       AND s.store_id = d.store_id
       AND s.ref_date = d.ref_date
       AND s.product_id = %s
     WHERE d.product_id = %s
"""


def _move_price_refs(cur, survivor_id: UUID, duplicate_id: UUID, counts: dict) -> None:
    cur.execute(_COLLIDING_PRICE_REFS, (str(survivor_id), str(duplicate_id)))
    for duplicate_ref, surviving_ref in cur.fetchall():
        # O alerta entregue nao perde o vinculo com a observacao que o disparou.
        cur.execute(
            "UPDATE price_alerts SET price_ref_id = %s WHERE price_ref_id = %s",
            (str(surviving_ref), str(duplicate_ref)),
        )
        cur.execute("DELETE FROM price_refs WHERE id = %s", (str(duplicate_ref),))
        counts["price_refs_collapsed"] += 1

    cur.execute(
        "UPDATE price_refs SET product_id = %s WHERE product_id = %s",
        (str(survivor_id), str(duplicate_id)),
    )
    counts["price_refs"] += cur.rowcount


def _move_price_alerts(cur, survivor_id: UUID, duplicate_id: UUID, counts: dict) -> None:
    # Sem chave unica aqui: o alerta e o registro de uma mensagem entregue e
    # todos seguem o produto que sobreviveu.
    cur.execute(
        "UPDATE price_alerts SET product_id = %s WHERE product_id = %s",
        (str(survivor_id), str(duplicate_id)),
    )
    counts["price_alerts"] += cur.rowcount


# ---------------------------------------------------------------------------
# Atributos de categoria
# ---------------------------------------------------------------------------


def _move_attributes(cur, survivor_id: UUID, duplicate_id: UUID, counts: dict) -> None:
    cur.execute(
        "SELECT id, category_id FROM products WHERE id = %s", (str(survivor_id),)
    )
    survivor_category = cur.fetchone()[1]

    cur.execute(_ATTRIBUTE_ROWS, (str(survivor_id),))
    survivor_attributes = {row[1]: (row[2], row[3]) for row in cur.fetchall()}

    cur.execute(_ATTRIBUTE_ROWS, (str(duplicate_id),))
    for row_id, attribute, value_text, value_boolean in cur.fetchall():
        existing = survivor_attributes.get(attribute)
        if existing == (value_text, value_boolean):
            # Mesmo fato nos dois produtos: a linha do duplicado e redundante.
            cur.execute("DELETE FROM product_attributes WHERE id = %s", (str(row_id),))
            counts["product_attributes_collapsed"] += 1
            continue
        if existing is not None:
            # `uk_product_attributes_product_attribute` nao aceita dois valores
            # para o mesmo fato -- e escolher um deles seria inventar dado. Pode
            # chegar aqui vindo de um duplicado anterior DESTA mesma chamada.
            raise MergeConflict(
                f"Atributo '{attribute}' com valores conflitantes entre survivor "
                f"e duplicado {duplicate_id}: resolver antes de fundir"
            )
        # A categoria do atributo acompanha o produto: a FK composta exige
        # `(product_id, category_id) = (survivor, categoria do survivor)`.
        cur.execute(
            "UPDATE product_attributes SET product_id = %s, category_id = %s WHERE id = %s",
            (str(survivor_id), survivor_category, str(row_id)),
        )
        survivor_attributes[attribute] = (value_text, value_boolean)
        counts["product_attributes"] += 1


# ---------------------------------------------------------------------------
# Marca da fusao + auditoria
# ---------------------------------------------------------------------------

_MARK_MERGED = """
    UPDATE products
       SET merged_into = %s, merged_at = now()
     WHERE id = ANY(%s::uuid[])
 RETURNING id, merged_at
"""


def _mark_merged(cur, survivor_id: UUID, duplicates: list[UUID],
                 per_duplicate: dict[UUID, dict], actor_user_id: Optional[str],
                 rows: dict[UUID, dict]) -> str:
    """Marca os duplicados e registra a fusao em `audit_log`.

    `merged_into` e `merged_at` vao na MESMA instrucao: separados, o primeiro
    UPDATE viola `ck_products_merged_coerente` (handoff do db/030).

    A auditoria e uma linha `UPDATE` em `products` por duplicado -- o mesmo
    formato que o resto do sistema usa (db/003/db/005), com o antes e o depois
    completos. `record_id` e o duplicado, nao o survivor: e nele que a mudanca
    aconteceu.
    """
    cur.execute(_MARK_MERGED, (str(survivor_id), [str(uid) for uid in duplicates]))
    marked = {UUID(str(row[0])): row[1] for row in cur.fetchall()}
    merged_at = marked[duplicates[0]]

    for uid in duplicates:
        row = rows[uid]
        before = {
            "id": str(uid),
            "name": row["name"],
            "brand": row["brand"],
            "base_unit": row["base_unit"],
            "category_id": str(row["category_id"]) if row["category_id"] else None,
            "merged_into": None,
            "merged_at": None,
        }
        after = {
            "merged_into": str(survivor_id),
            "merged_at": merged_at.isoformat(),
            "moved": per_duplicate[uid],
        }
        cur.execute(
            "INSERT INTO audit_log (user_id, table_name, operation, record_id, "
            "before_data, after_data) VALUES (%s, 'products', 'UPDATE', %s, "
            "%s::jsonb, %s::jsonb)",
            (actor_user_id, str(uid),
             json.dumps(before, ensure_ascii=False, default=str),
             json.dumps(after, ensure_ascii=False, default=str)),
        )

    return merged_at.isoformat()

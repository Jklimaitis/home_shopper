#!/usr/bin/env python3
"""Aplicação de um pedido de catálogo pela curadoria (tela de admin).

Um pedido `PRODUCT` aberto (`catalog_write_requests`, db/009) é a metade que
sobra de uma linha "não é nenhum": a nota disse que o item não está no
catálogo, e o pedido guarda o que ele era. Este módulo é a outra metade --
a decisão humana sobre o que aquele item **é** (nome canônico, marca,
categoria, eixos e apresentação) e a escrita que ela autoriza.

Aplicar, numa transação só:

1. cria o `product` (com a coerência de marca de db/039);
2. cria a `presentation`, derivando `base_unit` e `factor_base` do conteúdo;
3. grava os eixos em `product_attributes`;
4. fecha o pedido como `APPROVED`, com quem decidiu e quando;
5. **religa a linha**: `NO_MATCH` volta a `PENDING` e recebe `CONFIRMED` com o
   par novo, então o preço daquela compra passa a existir.

Recusar não cria nada: fecha o pedido como `REJECTED` com o motivo, e a linha
continua como estava.

Regra que não se contorna aqui: linha cujo recibo já está consolidado não é
religada sem `allow_consolidated=True`. O serviço de revisão recusa, e religar
por conta própria criaria duas verdades para o mesmo preço.

Leitura sempre por `tuple_cursor` e índice de POSIÇÃO: a API conecta com
`RealDictCursor` e o script com o cursor de tuplas -- misturar os dois faz a
mesma linha chegar como dicionário numa chamada e tupla na outra.
"""
from __future__ import annotations

import re
import uuid
from decimal import Decimal
from typing import Optional

import psycopg2.extensions

from services.consolidation import apply_review_decision, reopen_review_line
from services.cursors import tuple_cursor

REQUEST_KIND = "PRODUCT"

# Unidades em que a apresentação é medida pela própria base do produto: o fator
# é o conteúdo (200 g → 200). Em UN o fator é a quantidade de unidades da
# embalagem (pacote de 24 → 24).
BASE_UNITS = ("UN", "G", "ML")
MEASURED_UNITS = ("G", "ML")
SALE_UNITS = ("UN", "KG", "G", "ML", "L", "PC", "CX", "PCT", "SC", "LT", "FD", "DZ")
CONTENT_KINDS = ("FIXED", "VARIABLE", "UNKNOWN")

_STATUSES_IN_REVIEW = ("PENDING", "IN_REVIEW")


def open_requests(conn: psycopg2.extensions.connection, *, status: str = "OPEN") -> list[dict]:
    """Pedidos com o contexto que a curadoria precisa ver.

    Devolve, por pedido: o nome do cupom preservado, a loja, a data da nota e o
    que a linha dizia (descrição, quantidade, preço). Nada de dado pessoal: o
    e-mail de quem pediu não sai daqui.
    """
    with tuple_cursor(conn) as cur:
        cur.execute(
            """
            SELECT r.id::text, r.kind, r.status, r.created_at,
                   r.payload->>'name'               AS raw_name,
                   r.payload->>'sale_unit'          AS sale_unit,
                   r.payload->>'staging_line_id'    AS line_id,
                   r.payload->>'staging_receipt_id' AS receipt_id,
                   sl.line_no,
                   sl.description_raw,
                   sl.quantity,
                   sl.unit_price,
                   sl.line_total,
                   sl.review_state::text,
                   sr.status::text                  AS receipt_status,
                   sr.issued_at,
                   s.name                           AS store_name,
                   c.name                           AS existing_product_category
              FROM catalog_write_requests r
              LEFT JOIN staging_lines sl ON sl.id::text = r.payload->>'staging_line_id'
              LEFT JOIN staging_receipts sr ON sr.id = sl.receipt_id
              LEFT JOIN stores s ON s.id = sr.store_id
              LEFT JOIN products p ON p.id = sl.product_id
              LEFT JOIN categories c ON c.id = p.category_id
             WHERE r.kind = %s AND r.status = %s
             ORDER BY s.name NULLS LAST, sr.issued_at NULLS LAST, sl.line_no
            """,
            (REQUEST_KIND, status),
        )
        colunas = ("request_id", "kind", "status", "created_at", "raw_name", "sale_unit",
                   "line_id", "receipt_id", "line_no", "description_raw", "quantity",
                   "unit_price", "line_total", "review_state", "receipt_status",
                   "issued_at", "store_name", "existing_product_category")
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def list_categories(conn: psycopg2.extensions.connection) -> list[dict]:
    """Categorias com os eixos que cada uma declara (o formulário não inventa).

    `kind` vem de `category_attributes.value_kind`: BOOLEAN vira caixa de
    seleção (ex.: `lactose_free`), TEXT vira campo de texto (ex.: `variant`).
    """
    # Os valores existentes vêm junto: quem digita `product_type` deve poder
    # escolher entre os que o catálogo já usa, em vez de inventar um sinônimo
    # que separa produtos que deveriam agrupar. Medido: 23 combinações
    # categoria×eixo em ~5 ms, o maior conjunto com 66 valores.
    with tuple_cursor(conn) as cur:
        cur.execute(
            """
            SELECT c.id::text, c.name, ca.attribute, ca.value_kind,
                   (SELECT array_agg(DISTINCT pa.value_text ORDER BY pa.value_text)
                      FROM product_attributes pa
                     WHERE pa.category_id = c.id AND pa.attribute = ca.attribute
                       AND pa.value_text IS NOT NULL) AS valores
              FROM categories c
              LEFT JOIN category_attributes ca ON ca.category_id = c.id
             ORDER BY c.name, ca.attribute
            """
        )
        categorias: dict[str, dict] = {}
        for cid, nome, atributo, kind, valores in cur.fetchall():
            item = categorias.setdefault(cid, {"id": cid, "name": nome, "eixos": []})
            if atributo:
                item["eixos"].append({
                    "attribute": atributo,
                    "kind": kind or "TEXT",
                    "valores": list(valores or []),
                })
        return list(categorias.values())


def _earmark(cur, actor_user_id: str) -> None:
    """Identidade local da transação: a RLS e o audit_log leem daqui."""
    cur.execute("SELECT set_config('app.user_id', %s, true)", (actor_user_id,))


def _uuid_ou_erro(valor, mensagem: str) -> str:
    """Id de path que nao e UUID nao existe: vira o mesmo ValueError de "nao encontrado".

    Sem isso o psycopg2 levanta `InvalidTextRepresentation` ao comparar com a
    coluna uuid e a rota responde 500.
    """
    try:
        return str(uuid.UUID(str(valor)))
    except (ValueError, AttributeError, TypeError):
        raise ValueError(mensagem) from None


def _request_row(cur, request_id: str) -> dict:
    request_id = _uuid_ou_erro(request_id, "pedido de catalogo nao encontrado")
    cur.execute(
        "SELECT id::text, kind, status, payload FROM catalog_write_requests "
        " WHERE id = %s FOR UPDATE",
        (request_id,),
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError("pedido de catalogo nao encontrado")
    return {"id": row[0], "kind": row[1], "status": row[2], "payload": row[3] or {}}


def _category_id(cur, categoria: str) -> str:
    cur.execute("SELECT id::text FROM categories WHERE lower(btrim(name)) = lower(btrim(%s))",
                (categoria,))
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"categoria inexistente: {categoria}")
    return row[0]


def _validate_curation(conn, curation: dict, *, ignorar_produto: Optional[str] = None) -> dict:
    """Confere a curadoria contra o catálogo antes de qualquer escrita."""
    nome = normalize_name(curation.get("nome") or "")
    if not nome:
        raise ValueError("nome canonico obrigatorio")
    categoria = (curation.get("categoria") or "").strip()
    if not categoria:
        raise ValueError("categoria obrigatoria")
    marca = normalize_brand(curation.get("marca"))

    ap = curation.get("apresentacao") or {}
    sale_unit = ap.get("sale_unit") or "UN"
    if sale_unit not in SALE_UNITS:
        raise ValueError(f"unidade de venda nao reconhecida: {sale_unit}")
    content_kind = ap.get("content_kind") or "FIXED"
    if content_kind not in CONTENT_KINDS:
        raise ValueError(f"tipo de conteudo invalido: {content_kind}")
    quantity = ap.get("content_quantity")
    content_unit = (ap.get("content_unit") or "").strip().upper() or None
    multipack = ap.get("multipack_quantity")
    if multipack is not None and int(multipack) <= 1:
        raise ValueError("multipack_quantity precisa ser maior que 1")
    if content_kind == "FIXED":
        if quantity is None:
            raise ValueError("apresentacao FIXED exige content_quantity")
        quantity = Decimal(str(quantity))
        if quantity <= 0:
            raise ValueError("content_quantity precisa ser positivo")
        content_unit = content_unit or "UN"
        if content_unit not in BASE_UNITS:
            raise ValueError(f"unidade de conteudo invalida: {content_unit}")
    else:
        quantity = None
        content_unit = None

    # A base do produto e o fator saem do conteúdo, nunca da unidade de venda:
    # um pacote de 200 g vendido por UN é medido em gramas.
    base_unit = content_unit if content_unit in MEASURED_UNITS else "UN"
    factor = quantity if base_unit in MEASURED_UNITS else (
        Decimal(int(multipack)) if multipack else Decimal(1))

    eixos = curation.get("eixos") or {}
    with tuple_cursor(conn) as cur:
        categoria_id = _category_id(cur, categoria)
        cur.execute("SELECT attribute FROM category_attributes WHERE category_id = %s",
                    (categoria_id,))
        declarados = {row[0] for row in cur.fetchall()}
        desconhecidos = [e for e in eixos if e not in declarados]
        if desconhecidos:
            raise ValueError(
                f"eixo(s) nao declarados em {categoria}: {', '.join(sorted(desconhecidos))}"
            )
        cur.execute("SELECT 1 FROM products WHERE name = %s AND brand IS NOT DISTINCT FROM %s "
                    "  AND id IS DISTINCT FROM %s",
                    (nome, marca, ignorar_produto))
        if cur.fetchone() is not None:
            raise ValueError(f"produto ja existe: {nome}" + (f" ({marca})" if marca else ""))

    return {
        "nome": nome,
        "marca": marca,
        "categoria_id": categoria_id,
        # Eixo é dado de agrupamento: "Bala" e "bala" separam família. Mesma
        # regra do nome e da marca, minúscula, sem espaço dobrado.
        "eixos": {
            k: (v if isinstance(v, bool) else _minusculo(str(v)))
            for k, v in eixos.items() if v not in (None, "")
        },
        "base_unit": base_unit,
        "factor_base": factor,
        "presentation": {
            "sale_unit": sale_unit,
            "content_kind": content_kind,
            "content_quantity": quantity,
            "content_unit": content_unit,
            "container_type": ap.get("container_type") or None,
            "multipack_quantity": int(multipack) if multipack else None,
        },
    }


def _create_product(cur, plano: dict) -> tuple[str, str]:
    produto = str(uuid.uuid4())
    apresentacao = str(uuid.uuid4())
    marca = plano["marca"]
    cur.execute(
        "INSERT INTO products (id, name, brand, brand_status, brand_origem, "
        "                      category_id, base_unit, store_made) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, FALSE)",
        (produto, plano["nome"], marca,
         "com_marca" if marca else None,
         "informado" if marca else None,
         plano["categoria_id"], plano["base_unit"]),
    )
    ap = plano["presentation"]
    cur.execute(
        "INSERT INTO presentations (id, product_id, factor_base, content_kind, "
        "  content_quantity, content_unit, container_type, multipack_quantity, "
        "  sale_unit_recognized) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (apresentacao, produto, plano["factor_base"], ap["content_kind"],
         ap["content_quantity"], ap["content_unit"], ap["container_type"],
         ap["multipack_quantity"], ap["sale_unit"]),
    )
    for eixo, valor in plano["eixos"].items():
        if isinstance(valor, bool) or str(valor).lower() in ("true", "false"):
            cur.execute(
                "INSERT INTO product_attributes (product_id, category_id, attribute, value_boolean) "
                "VALUES (%s, %s, %s, %s)",
                (produto, plano["categoria_id"], eixo, str(valor).lower() == "true"),
            )
        else:
            cur.execute(
                "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
                "VALUES (%s, %s, %s, %s)",
                (produto, plano["categoria_id"], eixo, str(valor)),
            )
    return produto, apresentacao


def _close_request(cur, request_id: str, actor_user_id: str, note: str,
                   status: str = "APPROVED") -> None:
    cur.execute(
        "UPDATE catalog_write_requests SET status = %s, reviewed_by = %s, "
        "       decided_at = now(), review_note = %s "
        " WHERE id = %s AND status = 'OPEN'",
        (status, actor_user_id, note, request_id),
    )
    if cur.rowcount != 1:
        raise ValueError("pedido nao estava aberto: nada foi escrito")


def _relink_line(cur, line_id: Optional[str], product_id: str, presentation_id: str,
                 actor_user_id: str, *, allow_consolidated: bool) -> tuple[bool, str]:
    """Leva a linha de origem de NO_MATCH para CONFIRMED com o par novo."""
    if not line_id:
        return False, "pedido sem linha de origem: produto criado, nada a religar"
    cur.execute(
        "SELECT sl.review_state::text, sr.status::text "
        "  FROM staging_lines sl JOIN staging_receipts sr ON sr.id = sl.receipt_id "
        " WHERE sl.id = %s",
        (line_id,),
    )
    row = cur.fetchone()
    if row is None:
        return False, "linha de origem nao existe mais: produto criado"
    estado, receipt_status = row[0], row[1]
    if receipt_status not in _STATUSES_IN_REVIEW and not allow_consolidated:
        return False, (f"nota {receipt_status}: produto criado, linha NAO religada "
                       "(exige decisao explicita)")
    conn = cur.connection
    if estado == "NO_MATCH":
        reopen_review_line(conn, line_id, actor_user_id=actor_user_id)
    apply_review_decision(conn, line_id, "CONFIRMED",
                          product_id=product_id, presentation_id=presentation_id,
                          actor_user_id=actor_user_id)
    return True, "linha religada com o produto novo"


def apply_product_request(
    conn: psycopg2.extensions.connection,
    request_id: str,
    curation: dict,
    *,
    actor_user_id: str,
    allow_consolidated: bool = False,
) -> dict:
    """Cria o produto do pedido, fecha o pedido e religa a linha de origem."""
    plano = _validate_curation(conn, curation)
    with conn:
        with tuple_cursor(conn) as cur:
            _earmark(cur, actor_user_id)
            pedido = _request_row(cur, request_id)
            if pedido["kind"] != REQUEST_KIND:
                raise ValueError(f"pedido de tipo {pedido['kind']} nao e criacao de produto")
            if pedido["status"] != "OPEN":
                raise ValueError(f"pedido ja decidido ({pedido['status']})")
            produto, apresentacao = _create_product(cur, plano)
            _close_request(cur, request_id, actor_user_id,
                           f"criado no catalogo como {plano['nome']}")
            religada, nota = _relink_line(
                cur, pedido["payload"].get("staging_line_id"), produto, apresentacao,
                actor_user_id, allow_consolidated=allow_consolidated,
            )
    return {
        "request_id": request_id,
        "product_id": produto,
        "presentation_id": apresentacao,
        "relinked": religada,
        "note": nota,
    }


def reject_request(
    conn: psycopg2.extensions.connection,
    request_id: str,
    *,
    actor_user_id: str,
    note: str,
) -> dict:
    """Fecha o pedido como REJECTED. Não cria nada e não mexe na linha."""
    motivo = (note or "").strip()
    if not motivo:
        raise ValueError("motivo da recusa obrigatorio")
    with conn:
        with tuple_cursor(conn) as cur:
            _earmark(cur, actor_user_id)
            pedido = _request_row(cur, request_id)
            if pedido["status"] != "OPEN":
                raise ValueError(f"pedido ja decidido ({pedido['status']})")
            _close_request(cur, request_id, actor_user_id, motivo, status="REJECTED")
    return {"request_id": request_id, "relinked": False, "note": "pedido recusado"}


def link_existing_product(
    conn: psycopg2.extensions.connection,
    request_id: str,
    *,
    product_id: str,
    presentation_id: str,
    actor_user_id: str,
    allow_consolidated: bool = False,
) -> dict:
    """O produto já existia: fecha o pedido e religa a linha no par informado."""
    with conn:
        with tuple_cursor(conn) as cur:
            _earmark(cur, actor_user_id)
            pedido = _request_row(cur, request_id)
            if pedido["kind"] != REQUEST_KIND:
                raise ValueError(f"pedido de tipo {pedido['kind']} nao e criacao de produto")
            if pedido["status"] != "OPEN":
                raise ValueError(f"pedido ja decidido ({pedido['status']})")
            cur.execute("SELECT 1 FROM presentations WHERE id = %s AND product_id = %s",
                        (presentation_id, product_id))
            if cur.fetchone() is None:
                raise ValueError("apresentacao nao pertence ao produto informado")
            _close_request(cur, request_id, actor_user_id,
                           "vinculado a produto existente no catalogo")
            religada, nota = _relink_line(
                cur, pedido["payload"].get("staging_line_id"), product_id, presentation_id,
                actor_user_id, allow_consolidated=allow_consolidated,
            )
    return {
        "request_id": request_id,
        "product_id": product_id,
        "presentation_id": presentation_id,
        "relinked": religada,
        "note": nota,
    }


def decided_requests(
    conn: psycopg2.extensions.connection,
    receipt_id: str,
) -> list[dict]:
    """Pedidos já decididos de uma nota, com o produto que ficou no catálogo.

    A curadoria precisa rever o que aprovou: nome canônico errado só é
    percebido depois, olhando a lista. A ponte pedido→produto é a linha de
    origem (`payload.staging_line_id` → `staging_lines.product_id`), porque o
    pedido em si não guarda o id do produto criado.
    """
    with tuple_cursor(conn) as cur:
        cur.execute(
            """
            SELECT r.id::text, r.status, r.review_note, r.decided_at,
                   r.payload->>'name' AS raw_name,
                   sl.line_no,
                   p.id::text, p.name, p.brand, p.base_unit::text,
                   c.name,
                   pr.content_quantity, pr.content_unit::text, pr.factor_base,
                   pr.sale_unit_recognized::text,
                   (SELECT string_agg(pa.attribute || '=' ||
                                      coalesce(pa.value_text, pa.value_boolean::text), ', ')
                      FROM product_attributes pa WHERE pa.product_id = p.id) AS eixos
              FROM catalog_write_requests r
              LEFT JOIN staging_lines sl ON sl.id::text = r.payload->>'staging_line_id'
              LEFT JOIN products p ON p.id = sl.product_id
              LEFT JOIN categories c ON c.id = p.category_id
              LEFT JOIN presentations pr ON pr.product_id = p.id
             WHERE r.kind = 'PRODUCT'
               AND r.status IN ('APPROVED', 'REJECTED')
               AND r.payload->>'staging_receipt_id' = %s
             ORDER BY sl.line_no NULLS LAST, r.decided_at
            """,
            (receipt_id,),
        )
        colunas = ("request_id", "status", "review_note", "decided_at", "raw_name", "line_no",
                   "product_id", "product_name", "brand", "base_unit", "category",
                   "content_quantity", "content_unit", "factor_base", "sale_unit", "eixos")
        return [dict(zip(colunas, row)) for row in cur.fetchall()]


def rename_product(
    conn: psycopg2.extensions.connection,
    product_id: str,
    *,
    nome: str,
    marca: Optional[str],
    actor_user_id: str,
) -> dict:
    """Ajusta nome canônico e marca de um produto já criado.

    Só isso: medida, categoria e vínculos ficam como estão. Nome e marca são o
    que a curadoria erra na pressa (o cupom vem abreviado), e corrigir depois é
    mais barato que recriar o produto e religar linha.
    """
    alvo = normalize_name(nome or "")
    if not alvo:
        raise ValueError("nome canonico obrigatorio")
    product_id = _uuid_ou_erro(product_id, "produto nao encontrado")
    marca_limpa = normalize_brand(marca)
    with conn:
        with tuple_cursor(conn) as cur:
            _earmark(cur, actor_user_id)
            cur.execute("SELECT id::text, merged_into FROM products WHERE id = %s FOR UPDATE",
                        (product_id,))
            achado = cur.fetchone()
            if achado is None:
                raise ValueError("produto nao encontrado")
            if achado[1] is not None:
                raise ValueError("produto ja fundido em outro: edite o produto que ficou no catalogo")
            cur.execute(
                "SELECT 1 FROM products WHERE name = %s AND brand IS NOT DISTINCT FROM %s "
                "  AND id <> %s",
                (alvo, marca_limpa, product_id),
            )
            if cur.fetchone() is not None:
                raise ValueError(f"ja existe produto com esse nome e marca: {alvo}")
            cur.execute(
                "UPDATE products SET name = %s, brand = %s, brand_status = %s, "
                "       brand_origem = %s WHERE id = %s",
                (alvo, marca_limpa,
                 "com_marca" if marca_limpa else None,
                 "informado" if marca_limpa else None,
                 product_id),
            )
    return {"product_id": product_id, "name": alvo, "brand": marca_limpa}


# ─── Normalização de nome e marca ──────────────────────────────────────────
#
# Uma regra só: minúscula. Nome e marca são dado comparável, não texto de capa —
# "Valda", "valda" e "VALDA" têm de ser a mesma string, e qualquer heurística de
# capitalização (Title Case, sigla, preposição) é exatamente onde isso quebra
# (medido: "M. Dias Branco" e "Leite de Coco" na primeira tentativa).
# O espaço antes da unidade continua sendo normalizado no nome.

_UNIDADES = ("kg", "g", "mg", "ml", "l", "un", "unid", "cx", "pc", "pct")
# `(?<![a-z0-9])`: só normaliza número que começa palavra. Sem isso,
# "caroco200g" virava "caroco200 g" — espaço no meio do nome, que não é medida.
_SIZE_RE = re.compile(r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*(" + "|".join(_UNIDADES) + r")\b",
                      re.IGNORECASE)
_ESPACOS_RE = re.compile(r"\s+")


def _minusculo(texto: str) -> str:
    return _ESPACOS_RE.sub(" ", (texto or "").strip()).lower()


def normalize_name(nome: str) -> str:
    """Nome canônico: minúsculo, espaço simples e espaço antes da unidade.

    `500G` e `500 g` viram o mesmo texto; `COBERTURA   garoto` perde o espaço
    dobrado. Acentos ficam: a comparação é por unidade-base, não por ASCII.
    """
    texto = _ESPACOS_RE.sub(" ", (nome or "").strip().lower())
    texto = _SIZE_RE.sub(lambda m: f"{m.group(1)} {m.group(2).lower()}", texto)
    return texto.strip(" ,;.")


def normalize_brand(marca: Optional[str]) -> Optional[str]:
    """Marca em minúscula, espaço simples; vazio é ausência de marca."""
    texto = _minusculo(marca or "")
    return texto or None


def update_product_curation(
    conn: psycopg2.extensions.connection,
    product_id: str,
    curation: dict,
    *,
    actor_user_id: str,
) -> dict:
    """Reescreve a curadoria de um produto já criado: nome, marca, categoria,
    eixos e medida.

    A curadoria erra nos quatro campos, não só no nome: um `variant` errado
    separa o que deveria agrupar, e uma medida errada estraga o preço por
    unidade-base. Aqui todos entram, com a mesma validação da criação.

    Duas travas deliberadas:

    * medida (base/fator) só muda se o produto **não** tiver preço consolidado
      (`line_items`). `base_price` é calculado no insert e não é recalculado
      por UPDATE — mudar a medida com preço gravado deixaria o histórico
      mentindo. Nesse caso o caminho é `scripts/recomputar_base_price.py`,
      com decisão explícita;
    * o ajuste vale para a apresentação única do produto; com mais de uma, a
      tela recusa em vez de adivinhar qual delas o cupom usou.
    """
    product_id = _uuid_ou_erro(product_id, "produto nao encontrado")
    plano = _validate_curation(conn, curation, ignorar_produto=product_id)
    with conn:
        with tuple_cursor(conn) as cur:
            _earmark(cur, actor_user_id)
            cur.execute("SELECT id::text, base_unit::text, merged_into FROM products "
                        " WHERE id = %s FOR UPDATE", (product_id,))
            atual = cur.fetchone()
            if atual is None:
                raise ValueError("produto nao encontrado")
            if atual[2] is not None:
                raise ValueError("produto ja fundido em outro: edite o produto que ficou no catalogo")
            cur.execute("SELECT count(*) FROM line_items WHERE product_id = %s", (product_id,))
            if cur.fetchone()[0]:
                raise ValueError(
                    "produto ja tem preco consolidado: ajuste de nome/marca/categoria e livre, "
                    "mas medida exige recomputar base_price (scripts/recomputar_base_price.py)"
                )
            cur.execute("SELECT id::text FROM presentations WHERE product_id = %s", (product_id,))
            apresentacoes = [linha[0] for linha in cur.fetchall()]
            if len(apresentacoes) > 1:
                raise ValueError(
                    f"produto tem {len(apresentacoes)} apresentacoes: o ajuste pela curadoria so "
                    "cobre produto de apresentacao unica"
                )

            marca = plano["marca"]
            cur.execute(
                "UPDATE products SET name = %s, brand = %s, brand_status = %s, brand_origem = %s, "
                "       category_id = %s, base_unit = %s WHERE id = %s",
                (plano["nome"], marca,
                 "com_marca" if marca else None, "informado" if marca else None,
                 plano["categoria_id"], plano["base_unit"], product_id),
            )
            ap = plano["presentation"]
            if apresentacoes:
                cur.execute(
                    "UPDATE presentations SET factor_base = %s, content_kind = %s, "
                    "       content_quantity = %s, content_unit = %s, multipack_quantity = %s, "
                    "       sale_unit_recognized = %s WHERE id = %s",
                    (plano["factor_base"], ap["content_kind"], ap["content_quantity"],
                     ap["content_unit"], ap["multipack_quantity"], ap["sale_unit"],
                     apresentacoes[0]),
                )
            else:
                cur.execute(
                    "INSERT INTO presentations (product_id, factor_base, content_kind, "
                    "  content_quantity, content_unit, multipack_quantity, sale_unit_recognized) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (product_id, plano["factor_base"], ap["content_kind"], ap["content_quantity"],
                     ap["content_unit"], ap["multipack_quantity"], ap["sale_unit"]),
                )
            cur.execute("DELETE FROM product_attributes WHERE product_id = %s", (product_id,))
            for eixo, valor in plano["eixos"].items():
                if isinstance(valor, bool) or str(valor).lower() in ("true", "false"):
                    cur.execute(
                        "INSERT INTO product_attributes (product_id, category_id, attribute, value_boolean) "
                        "VALUES (%s,%s,%s,%s)",
                        (product_id, plano["categoria_id"], eixo, str(valor).lower() == "true"),
                    )
                else:
                    cur.execute(
                        "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
                        "VALUES (%s,%s,%s,%s)",
                        (product_id, plano["categoria_id"], eixo, str(valor)),
                    )
    return {"product_id": product_id, "name": plano["nome"], "brand": plano["marca"]}

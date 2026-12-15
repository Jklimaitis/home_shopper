import unicodedata
from dataclasses import dataclass
from typing import Optional
import psycopg2.extensions

from services.cursors import tuple_cursor


@dataclass
class MatchResult:
    product_id: Optional[str]        # UUID como string
    presentation_id: Optional[str]   # UUID como string
    match_source: str                # 'BARCODE', 'DESCRIPTION', 'ALIAS', 'MANUAL', 'NONE'
    confidence: float
    note: Optional[dict] = None      # auditoria do motivo; a persistência serializa


def normalize_text(text: str) -> str:  # reexportado de `services.text_norm`
    """Mantido aqui porque testes e `consolidation` importam deste módulo."""
    from services.text_norm import normalize_text as _normalize

    return _normalize(text)


def _medida_confere(descricao: str, kind, quantidade, unidade) -> bool:
    """O cupom contradiz a apresentação declarada?

    Só filtra quando há evidência dos dois lados: apresentação FIXED com conteúdo
    e cupom declarando medida da MESMA dimensão (UN contra UN, massa/volume
    contra massa/volume). Ausência de medida não é contradição — filtrar por
    falta de dado esconderia justamente os cupons abreviados.
    """
    from decimal import Decimal

    from services.presentation import declared_measures

    if (kind or "").upper() != "FIXED" or quantidade is None:
        return True
    medidas = declared_measures(descricao or "")
    if not medidas:
        return True
    alvo_unidade = (unidade or "").upper()
    compativeis = [(q, u) for q, u in medidas if (u == "UN") == (alvo_unidade == "UN")]
    if not compativeis:
        return True
    alvo = Decimal(str(quantidade)).normalize()
    return all(q == alvo and u == alvo_unidade for q, u in compativeis)


def _partir_por_medida(descricao: str, rows) -> tuple[list, list]:
    """Separa candidatos (compatíveis, contraditórios) pela medida impressa."""
    bons, ruins = [], []
    for row in rows:
        if _medida_confere(descricao, row[2], row[3], row[4]):
            bons.append(row)
        else:
            ruins.append(row)
    return bons, ruins


def barcode_note(source_field: str) -> dict:
    """Motivo do vínculo por código de barras, com a procedência do número.

    `gtin` é campo declarado da fonte e afirma identidade, por isso leva
    confiança 1.0. `store_code` é o código impresso pela loja que passou no crivo
    do GS1: é candidato verossímil, não confirmação — a incerteza está na origem
    do número, não no casamento, e por isso não recebe número de confiança. Um
    valor inventado aqui faria uma tela ordenada por confiança ler o candidato
    como certeza.
    """
    if source_field == "gtin":
        return {"reason": "barcode_declared", "confidence": 1.0, "source_field": "gtin"}
    return {"reason": "gtin_candidate_from_store_code",
            "source_field": source_field, "validation": "gs1_mod10"}


def match_staging_line(
    conn: psycopg2.extensions.connection,
    raw_description: str,
    barcode: Optional[str] = None,
    *,
    store_id: Optional[str] = None,
    sale_unit: Optional[str] = None,
    barcode_source: str = "gtin",
) -> MatchResult:
    # `tuple_cursor`: a função indexa por posição, e um cursor de dicionário
    # (`RealDictCursor`, o do `api/database.py`) quebraria com KeyError 0.
    with tuple_cursor(conn) as cur:
        # Unidade reconhecida para comparação: o emissor pode imprimir rótulo
        # opaco (`UN9`/`KG9`, `UND9`/`PCT9`). O mapa é por CNPJ da loja
        # (db/041); sem mapeamento, vale o próprio rótulo normalizado.
        effective_unit = (sale_unit or "").strip().upper()
        if store_id:
            cur.execute("""
                SELECT m.recognized_unit::text
                  FROM stores s
                  JOIN store_unit_map m ON m.store_cnpj = s.cnpj
                 WHERE s.id = %s
                   AND upper(btrim(m.printed_unit)) = upper(btrim(%s))
                 LIMIT 1
            """, (store_id, sale_unit or ""))
            mapped = cur.fetchone()
            if mapped is not None:
                effective_unit = str(mapped[0]).upper()

        # 1. Match por GTIN / Codigo de barra em presentation_identifiers
        if barcode and barcode.strip():
            cur.execute("""
                SELECT pi.presentation_id, pr.product_id
                FROM presentation_identifiers pi
                JOIN presentations pr ON pr.id = pi.presentation_id
                WHERE pi.gtin = %s
                LIMIT 1
            """, (barcode.strip(),))
            row = cur.fetchone()
            if row:
                return MatchResult(
                    presentation_id=str(row[0]),
                    product_id=str(row[1]),
                    match_source="BARCODE",
                    confidence=1.0,
                    note=barcode_note(barcode_source),
                )

        # 2. Match por descrição em presentation_sources
        # Candidatos distintos (loja e global) em conflito não são desempatados
        # por conta própria: escolher um gravaria o preço no produto errado.
        normalized_desc = normalize_text(raw_description)
        # Camada 1: o cupom abrevia (`maion hellmanns`). As formas expandidas e
        # contraídas valem para a frase aprendida e para o nome canônico; nenhuma
        # delas é escolhida em Python depois de ler — o recorte é do SQL.
        from services.synonyms import load as load_synonyms, variants

        formas_busca = variants(normalized_desc, load_synonyms(conn)) if normalized_desc else []
        if normalized_desc:
            cur.execute("""
                SELECT DISTINCT ps.presentation_id, pr.product_id,
                       pr.content_kind::text, pr.content_quantity,
                       pr.content_unit::text, pr.multipack_quantity
                FROM presentation_sources ps
                JOIN presentations pr ON pr.id = ps.presentation_id
                LEFT JOIN stores st ON st.id = ps.store_id
                LEFT JOIN store_unit_map m
                  ON m.store_cnpj = st.cnpj
                 AND upper(btrim(m.printed_unit)) = upper(btrim(ps.sale_unit))
                WHERE ps.description_search = ANY(%s)
                  AND (ps.store_id = %s OR ps.store_id IS NULL)
                  AND COALESCE(m.recognized_unit::text, upper(btrim(ps.sale_unit))) = %s
                ORDER BY 1
                LIMIT 2
            """, (formas_busca, store_id, effective_unit))
            rows = cur.fetchall()
            rows, recusados = _partir_por_medida(raw_description, rows)
            if not rows and recusados:
                return MatchResult(
                    product_id=None, presentation_id=None, match_source="NONE",
                    confidence=0.0,
                    note={
                        "reason": "measure_conflict",
                        "candidates": [
                            {"presentation_id": str(r[0]), "product_id": str(r[1])}
                            for r in recusados
                        ],
                    },
                )
            if len(rows) > 1:
                return MatchResult(
                    product_id=None,
                    presentation_id=None,
                    match_source="NONE",
                    confidence=0.0,
                    note={
                        "reason": "ambiguous_description",
                        "candidates": [
                            {"presentation_id": str(r[0]), "product_id": str(r[1])}
                            for r in rows
                        ],
                    },
                )
            if rows:
                row = rows[0]
                return MatchResult(
                    presentation_id=str(row[0]),
                    product_id=str(row[1]),
                    match_source="DESCRIPTION",
                    confidence=0.9,
                    note={"reason": "description", "confidence": 0.9},
                )

        # 2b. Camada 3a do desenho: o produto JÁ EXISTE com o mesmo nome
        # canônico e tem apresentação na mesma unidade de venda. Proposta, nunca
        # confirmação — a revisão decide. Antes disto o matcher só olhava frase
        # aprendida, então um produto criado na curadoria não virava candidato
        # nem para a própria descrição que o originou.
        if formas_busca:
            # Mesma normalização do nome canônico dos DOIS lados: o nome foi
            # gravado por `normalize_name` (espaço antes da unidade), então
            # comparar com `lower(btrim())` perdia `200ML` contra `200 ml`.
            from services.catalog_curation import normalize_name

            nomes_busca = sorted({normalize_name(formas) for formas in formas_busca}
                                 | {normalize_name(raw_description)})
            cur.execute("""
            SELECT pr.id, pr.product_id,
                   pr.content_kind::text, pr.content_quantity,
                   pr.content_unit::text, pr.multipack_quantity
              FROM products p
              JOIN presentations pr ON pr.product_id = p.id
             WHERE p.merged_into IS NULL
               AND app.normalize_name(p.name) = ANY(%s)
               AND (%s::text IS NULL
                    OR pr.sale_unit_recognized::text = upper(btrim(%s::text)))
             ORDER BY pr.created_at
             LIMIT 2
        """, (nomes_busca, sale_unit, effective_unit))
        por_nome = cur.fetchall()
        por_nome, recusados_nome = _partir_por_medida(raw_description, por_nome)
        if not por_nome and recusados_nome:
            return MatchResult(
                product_id=None, presentation_id=None, match_source="NONE",
                confidence=0.0,
                note={
                    "reason": "measure_conflict",
                    "candidates": [
                        {"presentation_id": str(r[0]), "product_id": str(r[1])}
                        for r in recusados_nome
                    ],
                },
            )
        if len(por_nome) > 1:
            return MatchResult(
                product_id=None,
                presentation_id=None,
                match_source="NONE",
                confidence=0.0,
                note={
                    "reason": "ambiguous_name",
                    "candidates": [
                        {"presentation_id": str(r[0]), "product_id": str(r[1])}
                        for r in por_nome
                    ],
                },
            )
        if por_nome:
            row = por_nome[0]
            return MatchResult(
                presentation_id=str(row[0]),
                product_id=str(row[1]),
                match_source="DESCRIPTION",
                confidence=0.8,
                note={"reason": "exact_name", "confidence": 0.8},
            )

    # 3. Nenhum match encontrado
    return MatchResult(
        product_id=None,
        presentation_id=None,
        match_source="NONE",
        confidence=0.0,
        note={"reason": "no_match"},
    )
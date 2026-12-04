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
        if normalized_desc:
            # Camada 1: o cupom abrevia (`maion hellmanns`). A frase aprendida
            # pode estar gravada na forma abreviada ou expandida, então as duas
            # (e as contrações) entram na mesma consulta — nenhuma delas é
            # escolhida em Python depois de ler: o recorte é do SQL.
            from services.synonyms import load as load_synonyms, variants

            formas_busca = variants(normalized_desc, load_synonyms(conn))
            cur.execute("""
                SELECT DISTINCT ps.presentation_id, pr.product_id
                FROM presentation_sources ps
                JOIN presentations pr ON pr.id = ps.presentation_id
                WHERE ps.description_search = ANY(%s)
                  AND (ps.store_id = %s OR ps.store_id IS NULL)
                  AND upper(btrim(ps.sale_unit)) = upper(btrim(%s))
                ORDER BY 1
                LIMIT 2
            """, (formas_busca, store_id, sale_unit))
            rows = cur.fetchall()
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

    # 3. Nenhum match encontrado
    return MatchResult(
        product_id=None,
        presentation_id=None,
        match_source="NONE",
        confidence=0.0,
        note={"reason": "no_match"},
    )
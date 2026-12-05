"""Exportação dos dados de preço do titular — LGPD art. 18, V e art. 19 §3º.

Contrato: `docs/lgpd/2026-12-04-export-portabilidade-spec.md`; plano:
`docs/lgpd/2026-12-04-export-portabilidade-plano.md` (T1–T5).

O que este módulo NÃO faz: não lê nota fiscal bruta, não toca dado de outro
titular, não monta o arquivo inteiro em memória. A leitura é por cursor com
nome (stream) e o recorte é `user_id` como parâmetro do SQL.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Iterable, Iterator, Sequence

import psycopg2.extensions
import psycopg2.extras

# Ordem e nome das colunas do CSV: o cabeçalho é parte do contrato.
CSV_COLUMNS = (
    "ref_date", "produto", "marca", "loja",
    "base_price", "base_unit", "price_change_pct", "observado_em",
)
# Só as colunas de TEXTO recebem a guarda de fórmula: número negativo é preço.
TEXT_COLUMNS = {"produto", "marca", "loja"}

_SQL = """
    SELECT pr.ref_date,
           p.name AS produto,
           p.brand AS marca,
           COALESCE(s.trade_name, s.name) AS loja,
           pr.base_price,
           pr.base_unit::text AS base_unit,
           pr.price_change_pct,
           pr.updated_at AS observado_em
      FROM price_refs pr
      JOIN products p ON p.id = pr.product_id
      JOIN stores  s ON s.id = pr.store_id
     WHERE pr.user_id = %s
       AND (%s::date IS NULL OR pr.ref_date >= %s::date)
       AND (%s::date IS NULL OR pr.ref_date <= %s::date)
     ORDER BY pr.ref_date DESC, p.name, s.name
"""


def count_rows(conn, user_id: str, de: date | None, ate: date | None) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) AS total FROM price_refs pr"
            " WHERE pr.user_id = %s"
            "   AND (%s::date IS NULL OR pr.ref_date >= %s::date)"
            "   AND (%s::date IS NULL OR pr.ref_date <= %s::date)",
            (user_id, de, de, ate, ate),
        )
        linha = cur.fetchone()
    if isinstance(linha, dict):
        return int(linha["total"])
    return int(linha[0])


def iter_rows(conn, user_id: str, de: date | None, ate: date | None) -> Iterator[dict]:
    """Linhas do recorte em cursor com nome: memória constante no servidor."""
    name = f"export_{user_id}_{datetime.now(timezone.utc).timestamp():.0f}"
    with conn.cursor(name=name, cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.itersize = 500
        cur.execute(_SQL, (user_id, de, de, ate, ate))
        for row in cur:
            yield dict(row)


def _decimal(value) -> str:
    """Decimal como string, sem notação científica e sem perder escala."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def _iso(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _safe_texto(value) -> str:
    """Guarda de fórmula: `=1+1` vira `'=1+1` em coluna de texto.

    Nome de produto vem de cupom de terceiro; planilha que executa fórmula é
    execução remota. Só texto recebe a guarda — preço negativo não é fórmula.
    """
    texto = "" if value is None else str(value)
    if texto[:1] in ("=", "+", "-", "@"):
        return "'" + texto
    return texto


def _csv_cell(value, coluna: str) -> str:
    texto = _safe_texto(value) if coluna in TEXT_COLUMNS else ("" if value is None else str(value))
    if any(c in texto for c in (",", '"', "\n", "\r")):
        return '"' + texto.replace('"', '""') + '"'
    return texto


def csv_header() -> str:
    return ",".join(CSV_COLUMNS) + "\n"


def csv_line(row: dict) -> str:
    valores = {
        "ref_date": _iso(row.get("ref_date")),
        "produto": row.get("produto"),
        "marca": row.get("marca"),
        "loja": row.get("loja"),
        "base_price": _decimal(row.get("base_price")),
        "base_unit": row.get("base_unit"),
        "price_change_pct": _decimal(row.get("price_change_pct")),
        "observado_em": _iso(row.get("observado_em")),
    }
    return ",".join(_csv_cell(valores[c], c) for c in CSV_COLUMNS) + "\n"


def json_linha(row: dict) -> dict:
    return {
        "ref_date": _iso(row.get("ref_date")),
        "produto": row.get("produto"),
        "marca": row.get("marca") or None,
        "loja": row.get("loja"),
        "base_price": _decimal(row.get("base_price")),
        "base_unit": row.get("base_unit"),
        "price_change_pct": _decimal(row.get("price_change_pct")) or None,
        "observado_em": _iso(row.get("observado_em")),
    }


def json_envelope(user_id: str, total: int, de: date | None, ate: date | None,
                  linhas: Iterable[dict]) -> str:
    corpo = {
        "titular": {"id": user_id,
                    "exportado_em": datetime.now(timezone.utc).isoformat(timespec="seconds")},
        "janela": {"de": _iso(de) or None, "ate": _iso(ate) or None,
                   "regra": "histórico completo do titular" if not de and not ate else "recorte pedido"},
        "unidade": {"preco": "por unidade-base", "moeda": "BRL"},
        "total": total,
        "dados": [json_linha(r) for r in linhas],
    }
    return json.dumps(corpo, ensure_ascii=False, indent=2)


def ndjson_cabecalho(user_id: str, total: int, de: date | None, ate: date | None) -> str:
    return json.dumps({
        "titular": {"id": user_id},
        "janela": {"de": _iso(de) or None, "ate": _iso(ate) or None},
        "total": total,
    }, ensure_ascii=False) + "\n"


def audit_export(conn, user_id: str, de: date | None, ate: date | None,
                 total: int, formato: str) -> None:
    """Uma linha por exportação: ator, recorte e total — nunca o conteúdo."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO audit_log (user_id, table_name, operation, record_id, after_data) "
            "VALUES (%s, 'price_export', 'INSERT', NULL, %s::jsonb)",
            (user_id, json.dumps({"de": _iso(de) or None, "ate": _iso(ate) or None,
                                  "total": total, "formato": formato})),
        )
    conn.commit()


def filename(user_id: str, formato: str, hoje: date | None = None) -> str:
    dia = (hoje or date.today()).isoformat()
    return f"home-shopper-precos-{dia}-{str(user_id)[:8]}.{formato}"


def stream(conn, user_id: str, de: date | None, ate: date | None,
           total: int, formato: str) -> Iterator[str]:
    """Corpo da resposta, linha a linha. Fecha a conexão no fim (ou no erro)."""
    try:
        # Contexto do titular de novo: a auditoria comita a própria transação, e
        # o `set_config(..., true)` da abertura é LOCAL — sem isto a RLS devolve
        # zero linha e o arquivo sai só com cabeçalho.
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
        if formato == "csv":
            yield csv_header()
            for row in iter_rows(conn, user_id, de, ate):
                yield csv_line(row)
        elif formato == "ndjson":
            yield ndjson_cabecalho(user_id, total, de, ate)
            for row in iter_rows(conn, user_id, de, ate):
                yield json.dumps(json_linha(row), ensure_ascii=False) + "\n"
        else:
            yield json_envelope(user_id, total, de, ate, iter_rows(conn, user_id, de, ate))
    finally:
        conn.close()

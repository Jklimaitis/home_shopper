#!/usr/bin/env python3
"""Ensina ao matcher o que a revisão já decidiu no histórico.

Cada linha `CONFIRMED` com produto é uma frase do cupom que a pessoa apontou para
um produto. Gravar essa frase em `presentation_sources` faz a próxima nota do
mesmo mercado casar sozinha — é o mesmo aprendizado que a revisão passa a fazer
a cada confirmação nova, aplicado ao que já foi decidido antes.

Regras (as mesmas do serviço):
  * escopo da loja (`store_id`), com a unidade de venda como veio;
  * não sobrescreve mapeamento que já existe — se a frase aponta para OUTRA
    apresentação nesta loja, é conflito e fica como está (o matcher trata como
    ambíguo e a pessoa decide);
  * grava `match_source = 'MANUAL'` e `reviewed = TRUE`: a linha veio de decisão
    humana, não de importação.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import os
import sys

import psycopg2
import psycopg2.extras

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.matcher import normalize_text  # noqa: E402

SQL_CANDIDATOS = """
    SELECT sl.description_raw, sl.sale_unit, sr.store_id, sl.presentation_id,
           ps.presentation_id AS ja_mapeado
      FROM staging_lines sl
      JOIN staging_receipts sr ON sr.id = sl.receipt_id
      LEFT JOIN presentation_sources ps
             ON ps.store_id = sr.store_id AND ps.description_search = %s
     WHERE sl.review_state = 'CONFIRMED' AND sl.product_id IS NOT NULL
       AND sl.discarded = FALSE AND sl.presentation_id IS NOT NULL
       AND btrim(sl.sale_unit) <> ''
       AND sl.description_raw = %s
"""


def conectar():
    dsn = os.environ.get("HS_DB_DSN")
    if dsn:
        return psycopg2.connect(dsn, cursor_factory=psycopg2.extras.RealDictCursor)
    env = dict(
        line.strip().split("=", 1)
        for line in open(os.path.expanduser("~/projects/home_shopper/.env"))
        if "=" in line and not line.strip().startswith("#")
    )
    return psycopg2.connect(
        host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), dbname="home_shopper", user="home_shopper",
        password=env["DB_PASSWORD"].strip('"'),
        cursor_factory=psycopg2.extras.RealDictCursor,
    )


def coletar(conn) -> tuple[list[dict], list[dict]]:
    """(novos, conflitos) — uma entrada por (loja, frase, unidade)."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT sl.description_raw, sl.sale_unit, sr.store_id, sl.presentation_id "
            "  FROM staging_lines sl JOIN staging_receipts sr ON sr.id = sl.receipt_id "
            " WHERE sl.review_state = 'CONFIRMED' AND sl.product_id IS NOT NULL "
            "   AND sl.discarded = FALSE AND sl.presentation_id IS NOT NULL "
            "   AND btrim(sl.sale_unit) <> '' AND btrim(sl.description_raw) <> ''"
        )
        linhas = cur.fetchall()

        vistos: set[tuple[str, str]] = set()
        novos, conflitos = [], []
        for linha in linhas:
            busca = normalize_text(linha["description_raw"])
            if not busca:
                continue
            chave = (str(linha["store_id"]), busca)
            if chave in vistos:
                continue
            vistos.add(chave)
            cur.execute(
                "SELECT presentation_id FROM presentation_sources "
                " WHERE store_id = %s AND description_search = %s",
                (linha["store_id"], busca),
            )
            existente = cur.fetchall()
            if existente:
                if any(str(r["presentation_id"]) != str(linha["presentation_id"]) for r in existente):
                    conflitos.append({**linha, "busca": busca})
                continue
            novos.append({**linha, "busca": busca})
    return novos, conflitos


def aplicar(conn, novos: list[dict]) -> int:
    gravados = 0
    with conn:
        with conn.cursor() as cur:
            for item in novos:
                cur.execute(
                    "INSERT INTO presentation_sources "
                    "  (presentation_id, store_id, sale_unit, description_raw, "
                    "   description_search, match_source, reviewed) "
                    "VALUES (%s, %s, %s, %s, %s, 'MANUAL', TRUE) "
                    "ON CONFLICT ON CONSTRAINT uk_presentation_sources_store_key DO NOTHING",
                    (item["presentation_id"], item["store_id"], item["sale_unit"],
                     item["description_raw"], item["busca"]),
                )
                gravados += cur.rowcount
    return gravados


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    args = ap.parse_args()

    conn = conectar()
    try:
        if args.verify:
            # A normalização é a do Python (`normalize_text`), não um regex de
            # SQL: acento não some igual, e a comparação tem de ser a MESMA que o
            # matcher faz, senão o verificador mente sobre a própria memória.
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT sl.description_raw, sr.store_id FROM staging_lines sl "
                    "  JOIN staging_receipts sr ON sr.id = sl.receipt_id "
                    " WHERE sl.review_state = 'CONFIRMED' AND sl.product_id IS NOT NULL "
                    "   AND sl.discarded = FALSE AND btrim(sl.description_raw) <> ''"
                )
                confirmadas = cur.fetchall()
                faltando = 0
                for linha in confirmadas:
                    cur.execute(
                        "SELECT 1 FROM presentation_sources "
                        " WHERE store_id = %s AND description_search = %s",
                        (linha["store_id"], normalize_text(linha["description_raw"])),
                    )
                    if cur.fetchone() is None:
                        faltando += 1
            print(f"linhas confirmadas sem mapeamento: {faltando}")
            print("RESULT: PASS" if faltando == 0 else "RESULT: FAIL")
            return 0 if faltando == 0 else 1

        # `coletar` custa uma consulta por loja+frase: só os modos que escrevem
        # (ou que mostram o plano) precisam dele. O `--verify` só lê.
        novos, conflitos = coletar(conn)
        print(f"mapeamentos novos: {len(novos)} | conflitos (não tocados): {len(conflitos)}")
        for c in conflitos:
            print(f"  conflito: {c['description_raw'][:40]!r} -> apresentação {c['presentation_id']}")
        if args.dry_run:
            for n in novos[:10]:
                print(f"  {n['description_raw'][:40]:<40} -> {str(n['presentation_id'])[:8]}")
            print("(dry-run: nada escrito)")
            return 0
        gravados = aplicar(conn, novos)
        print(f"gravados: {gravados}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Carga da tabela `synonyms` (camada 1 do matching).

Lê um TSV `abreviação<TAB>palavra[<TAB>escopo]` e faz upsert em `synonyms`.
Sem `--apply` só mostra o que faria — e mostra o **impacto na busca** antes de
gravar, porque sinônimo errado é pior que sinônimo ausente: ele faz `mel` deixar
de achar mel.

    python scripts/carregar_synonyms.py --file data/synonyms-seed.tsv --dry-run
    python scripts/carregar_synonyms.py --file data/synonyms-seed.tsv --apply
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psycopg2  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

from services.cursors import tuple_cursor  # noqa: E402
from services.text_norm import normalize_text  # noqa: E402
from services.synonyms import expand, load  # noqa: E402


def connect():
    load_dotenv(ROOT / ".env", override=False)
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "home_shopper"),
        user=os.getenv("DB_USER", "home_shopper"),
        password=os.getenv("DB_PASSWORD", ""),
    )


def ler_seed(caminho: Path) -> list[tuple[str, str, str | None]]:
    pares = []
    for numero, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), 1):
        if not linha.strip() or linha.startswith("#"):
            continue
        partes = [p.strip() for p in linha.split("\t")]
        if len(partes) < 2 or not partes[0] or not partes[1]:
            raise SystemExit(f"linha {numero}: esperado 'abreviação<TAB>palavra'")
        termo, palavra = normalize_text(partes[0]), normalize_text(partes[1])
        escopo = partes[2] if len(partes) > 2 and partes[2] else None
        if termo == palavra:
            print(f"linha {numero}: '{termo}' expande para si mesmo — ignorada")
            continue
        pares.append((termo, palavra, escopo))
    return pares


def impacto(cur, pares) -> None:
    """Mostra, por par, quantos produtos a abreviação passa a alcançar."""
    for termo, palavra, _escopo in pares:
        cur.execute(
            "SELECT count(*) FROM products WHERE name ILIKE %s OR coalesce(brand,'') ILIKE %s",
            (f"%{termo}%", f"%{termo}%"),
        )
        alcance = cur.fetchone()[0]
        exemplo = expand(palavra, {termo: palavra})
        print(f"  {termo} → {palavra:20} produtos com a abreviação: {alcance:>3} | busca expandida: {exemplo}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", type=Path, required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true",
                    help="explicitamente não grava (é o padrão)")
    args = ap.parse_args()

    pares = ler_seed(args.file)
    if not pares:
        print("nada a carregar")
        return 1

    conn = connect()
    try:
        with tuple_cursor(conn) as cur:
            print(f"{len(pares)} par(es) no arquivo; {len(load(conn))} já na tabela")
            impacto(cur, pares)
            if not args.apply:
                print("\n(dry-run) nada gravado. Use --apply para gravar.")
                return 0
            for termo, palavra, escopo in pares:
                cur.execute(
                    "INSERT INTO synonyms (term, expands_to, scope) VALUES (%s, %s, %s) "
                    "ON CONFLICT (term, scope) DO UPDATE SET expands_to = EXCLUDED.expands_to",
                    (termo, palavra, escopo),
                )
        conn.commit()
        print(f"gravados {len(pares)} par(es)")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

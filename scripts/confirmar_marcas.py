#!/usr/bin/env python3
"""Confirma a marca de produtos que estão sem procedência declarada.

Lê `v_products_brand_undeclared` (marca preenchida, `brand_status` e
`brand_origem` nulos), grava `com_marca` + `informado` e registra cada alteração
em `product_brand_audit`, tudo numa transação. A marca **não** é tocada: o
comando só declara a procedência de um valor que já estava lá e que foi
conferido por uma pessoa.

Uso:
    python scripts/confirmar_marcas.py --dry-run          (padrão: só lista)
    python scripts/confirmar_marcas.py --apply --autor jonas
    python scripts/confirmar_marcas.py --verify           (estado atual)
"""
from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

import psycopg2
import psycopg2.extras

# `python scripts/...` não põe a raiz do repositório no sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ENV_PATH = Path.home() / "projects" / "home_shopper" / ".env"


def conectar():
    env = dict(
        line.strip().split("=", 1)
        for line in ENV_PATH.read_text().splitlines()
        if "=" in line and not line.strip().startswith("#")
    )
    conn = psycopg2.connect(
        host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"),
        dbname="home_shopper",
        user="home_shopper",
        password=env["DB_PASSWORD"].strip('"').strip("'"),
        cursor_factory=psycopg2.extras.RealDictCursor,
    )
    return conn


def pendentes(cur):
    cur.execute(
        "SELECT id, name, brand FROM v_products_brand_undeclared ORDER BY name"
    )
    return cur.fetchall()


def confirmar(cur, autor: str, fonte: str) -> tuple[int, str]:
    lote = str(uuid.uuid4())
    linhas = pendentes(cur)
    atualizadas = 0
    for linha in linhas:
        # Trava a linha e relê: entre a listagem e o UPDATE alguém pode ter
        # classificado o produto, e sobrescrever apagaria a decisão da pessoa.
        cur.execute(
            "SELECT brand, brand_origem, brand_status FROM products WHERE id = %s FOR UPDATE",
            (linha["id"],),
        )
        atual = cur.fetchone()
        if atual["brand_origem"] is not None or atual["brand_status"] is not None:
            continue
        cur.execute(
            """
            UPDATE products
               SET brand_status = 'com_marca',
                   brand_origem = 'informado',
                   brand_updated_at = now(),
                   brand_updated_by = %s,
                   brand_lote = %s
             WHERE id = %s
            """,
            (autor, lote, linha["id"]),
        )
        cur.execute(
            """
            INSERT INTO product_brand_audit
                   (product_id, brand_antes, brand_depois, origem, lote, autor, fonte)
            VALUES (%s, %s, %s, 'informado', %s, %s, %s)
            """,
            (linha["id"], atual["brand"], linha["brand"], lote, autor, fonte),
        )
        atualizadas += 1
    return atualizadas, lote


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="grava as alterações")
    parser.add_argument("--dry-run", action="store_true", help="só lista (padrão)")
    parser.add_argument("--verify", action="store_true", help="mostra o estado atual")
    parser.add_argument("--autor", default=os.environ.get("USER", "hermes"))
    parser.add_argument("--fonte", default="conferencia-manual")
    args = parser.parse_args()

    conn = conectar()
    try:
        cur = conn.cursor()
        if args.verify:
            cur.execute(
                "SELECT coalesce(brand_status,'NULL') status, coalesce(brand_origem,'NULL') origem,"
                " count(*) n FROM products GROUP BY 1,2 ORDER BY 3 DESC"
            )
            for r in cur.fetchall():
                print(f"  status={r['status']:10s} origem={r['origem']:10s} {r['n']:4d}")
            cur.execute("SELECT count(*) n FROM v_products_brand_undeclared")
            print("sem procedencia:", cur.fetchone()["n"])
            conn.rollback()
            return 0

        linhas = pendentes(cur)
        if not linhas:
            print("nenhum produto sem procedencia")
            conn.rollback()
            return 0
        for linha in linhas:
            print(f"  {linha['name']:<48} {linha['brand']}")

        if not args.apply:
            print(f"\n{len(linhas)} produto(s) seriam marcados com com_marca/informado (dry-run)")
            conn.rollback()
            return 0

        total, lote = confirmar(cur, args.autor, args.fonte)
        conn.commit()
        print(f"\nlote {lote}: {total} produto(s) com procedencia declarada")
        return 0
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

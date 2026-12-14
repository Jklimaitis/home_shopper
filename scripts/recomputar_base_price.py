#!/usr/bin/env python3
"""Recalcula `line_items.base_price`/`base_unit` e regenera `price_refs`.

POR QUE EXISTE

    `line_items.base_price` é calculado por trigger (`compute_base_price`,
    db/003) **só na escrita**. Quando `products.base_unit` ou
    `presentations.factor_base` mudam por correção de catálogo, as linhas já
    gravadas ficam com o valor antigo — e `price_refs`, que é derivada, herda o
    erro. Foi o que aconteceu na correção de `base_unit` de nov/2026: 377 de 573
    linhas ficaram com unidade/preço velhos, e as referências continuaram em
    `UN` (preço de pacote) em vez de `G`/`ML`.

O QUE FAZ

    1. Toca (`unit_price = unit_price`) só as linhas divergentes do fator e da
       unidade atuais; o trigger recalcula `base_price = unit_price /
       factor_base` e `base_unit = products.base_unit`.
    2. Roda o batch `scripts/load_price_refs.py` (line_items →
       v_price_aggregation → price_refs) com o mesmo cliente.

    A escrita em `line_items` gera trilha em `audit_log` — é correção de dado de
    compra, tem de ficar registrada. `app.user_id` é fixado no ator para a
    trilha não ficar sem autor.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

import psycopg2

ROOT = os.path.expanduser("~/projects/home_shopper")
ATOR = "00000000-0000-0000-0000-000000000001"   # titular único do catálogo

DIVERGENTES = """
    SELECT li.id
      FROM line_items li
      JOIN products p ON p.id = li.product_id
      JOIN presentations pr ON pr.id = li.presentation_id
     WHERE li.base_unit IS DISTINCT FROM p.base_unit
        OR li.base_price <> round(li.unit_price / pr.factor_base, 8)
"""


def ler_env() -> dict[str, str]:
    """Config do `.env` lida uma vez, com o arquivo fechado.

    Antes o arquivo era lido dentro de um gerador: o descritor ficava aberto até
    o coletor de lixo passar, e o `--apply` (que chama o batch em seguida)
    mantinha dois `.env` abertos pelo processo inteiro.
    """
    caminho = os.path.join(ROOT, ".env")
    with open(caminho, encoding="utf-8") as arquivo:
        linhas = arquivo.readlines()
    return dict(
        linha.strip().split("=", 1)
        for linha in linhas
        if "=" in linha and not linha.strip().startswith("#")
    )


def conectar(readonly: bool = False):
    env = ler_env()
    conn = psycopg2.connect(host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), dbname="home_shopper",
                            user="home_shopper", password=env["DB_PASSWORD"].strip('"'))
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def contar_divergentes(conn) -> tuple[int, int]:
    with conn.cursor() as cur:
        cur.execute(f"SELECT count(*) FROM ({DIVERGENTES}) t")
        linhas = cur.fetchone()[0]
        cur.execute(
            "SELECT count(*) FROM price_refs r JOIN products p ON p.id = r.product_id "
            " WHERE r.base_unit IS DISTINCT FROM p.base_unit"
        )
        refs = cur.fetchone()[0]
    return linhas, refs


def dry_run() -> int:
    conn = conectar(readonly=True)
    try:
        linhas, refs = contar_divergentes(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT base_unit, count(*) FROM price_refs GROUP BY 1 ORDER BY 1")
            dist = cur.fetchall()
        print(f"line_items divergentes do fator/unidade atuais: {linhas}")
        print(f"price_refs com unidade diferente do produto: {refs}")
        print("price_refs por unidade:", ", ".join(f"{u}={n}" for u, n in dist))
        print("\nRESULT: PASS -- leitura feita, nada escrito")
        return 0
    finally:
        conn.close()


def apply() -> int:
    conn = conectar()
    try:
        linhas, _ = contar_divergentes(conn)
        if linhas:
            with conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.user_id', %s, true)", (ATOR,))
                    cur.execute(f"UPDATE line_items li SET unit_price = li.unit_price "
                                f"  FROM ({DIVERGENTES}) alvo WHERE li.id = alvo.id")
        print(f"line_items recalculados: {linhas}")
    finally:
        conn.close()

    # Batch de price_refs: o script imprime o SQL; aplica-se com o mesmo cliente.
    env = dict(os.environ)
    env.update({"LD_LIBRARY_PATH": "/home/hermes/pg16/usr/lib/x86_64-linux-gnu:"
                                  "/home/hermes/pg16/usr/lib/postgresql/16/lib"})
    env["PGPASSWORD"] = ler_env()["DB_PASSWORD"].strip('"')
    sql = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts/load_price_refs.py")],
        capture_output=True, text=True, env=env, check=True,
    ).stdout
    aplicado = subprocess.run(
        [os.path.expanduser("~/pg16/usr/lib/postgresql/16/bin/psql"),
         "-h", "/home/hermes", "-U", "home_shopper", "-d", "home_shopper",
         "-v", "ON_ERROR_STOP=1", "-q", "-f", "-"],
        input=sql, capture_output=True, text=True, env=env,
    )
    if aplicado.returncode != 0:
        print(aplicado.stderr[-800:])
        return 1
    print("price_refs regenerado")
    return 0


def verify() -> int:
    conn = conectar(readonly=True)
    try:
        linhas, refs = contar_divergentes(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT base_unit, count(*) FROM price_refs GROUP BY 1 ORDER BY 1")
            dist = cur.fetchall()
            cur.execute("SELECT count(*) FROM price_refs")
            total = cur.fetchone()[0]
        print(f"line_items divergentes={linhas} | price_refs com unidade errada={refs} "
              f"| total de refs={total}")
        print("price_refs por unidade:", ", ".join(f"{u}={n}" for u, n in dist))
        ok = linhas == 0 and refs == 0
        print("RESULT: PASS -- base e derivadas coerentes" if ok else "RESULT: FAIL")
        return 0 if ok else 1
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    if args.dry_run:
        return dry_run()
    if args.apply:
        return apply()
    return verify()


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Correção do base_unit (products) + factor_base e sale_unit (presentations).

Três pernas, todas inferidas da Etapa A (conteúdo carregado):
  1. products.base_unit  <- unidade de conteúdo (G/ML/UN); 267 produtos.
  2. presentations.factor_base <- content_quantity, para FIXED vendido por
     UN/PC (e os 12 NULL, que são embalagens); 1 caixinha = 1000 ML -> 1000.
  3. presentations.sale_unit_recognized <- 'UN' onde era NULL (1 embalagem).

KG (VARIABLE) já tem factor_base=1000 e não muda.

Modos: --dry-run (READ ONLY) / --apply / --verify.
"""
import csv
import sys
from collections import Counter

import psycopg2
from _comum import executar_comandos

DSN = "host=/home/hermes port=5432 dbname=home_shopper user=home_shopper"
CSV = "/home/hermes/.local/share/home_shopper/catalogo/base-unit-produtos-2026-11-27.csv"


def base_unit_plano():
    with open(CSV, encoding="utf-8-sig", newline="") as fh:
        return [
            (r["product_id"], r["name"], r["base_unit_atual"], r["base_unit_inferido"])
            for r in csv.DictReader(fh, delimiter=";")
            if r["base_unit_inferido"] != r["base_unit_atual"]
        ]


def cmd_dry_run():
    base = base_unit_plano()
    conn = psycopg2.connect(DSN)
    conn.set_session(readonly=True, autocommit=True)
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM presentations WHERE content_kind='FIXED' AND factor_base::text <> content_quantity::text")
    fator = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM presentations WHERE sale_unit_recognized IS NULL")
    nulos = cur.fetchone()[0]
    conn.close()

    print("== PLANO (nada foi escrito) ==")
    print(f"  1. products.base_unit: {len(base)} mudariam ({dict(Counter(f'{a}->{i}' for _,_,a,i in base))})")
    print(f"  2. presentations.factor_base (FIXED -> conteudo): {fator} mudariam")
    print(f"  3. presentations.sale_unit_recognized NULL -> UN: {nulos}")
    print("  NENHUMA ESCRITA: sessão READ ONLY.")


def cmd_apply():
    base = base_unit_plano()
    conn = psycopg2.connect(DSN)
    n1 = n2 = n3 = 0
    ausentes = []
    try:
        with conn:
            cur = conn.cursor()
            for pid, name, atual, alvo in base:
                cur.execute("UPDATE products SET base_unit=%s, updated_at=now() WHERE id=%s", (alvo, pid))
                # rowcount, nao "chamei execute": product_id do CSV que nao existe
                # mais atualiza 0 linhas e nao pode aparecer como alterado.
                if cur.rowcount:
                    n1 += cur.rowcount
                else:
                    ausentes.append((pid, name))
            cur.execute("""UPDATE presentations SET factor_base = content_quantity
                            WHERE content_kind='FIXED' AND factor_base::text <> content_quantity::text""")
            n2 = cur.rowcount
            cur.execute("UPDATE presentations SET sale_unit_recognized='UN' WHERE sale_unit_recognized IS NULL")
            n3 = cur.rowcount
    finally:
        conn.close()
    for pid, name in ausentes:
        print(f"AVISO: product_id {pid} ({name}) nao existe: 0 linhas atualizadas", file=sys.stderr)
    print(f"apply: base_unit={n1} (ids sem produto: {len(ausentes)}), factor_base={n2}, sale_unit NULL->UN={n3} (uma transação)")


def cmd_verify():
    conn = psycopg2.connect(DSN)
    conn.set_session(readonly=True, autocommit=True)
    cur = conn.cursor()
    cur.execute("SELECT base_unit, count(*) FROM products GROUP BY 1 ORDER BY 2 DESC")
    print("== products.base_unit ==")
    for r in cur.fetchall():
        print(f"   {r[0]}: {r[1]}")
    cur.execute("SELECT count(*) FROM presentations WHERE content_kind='FIXED' AND factor_base::text <> content_quantity::text")
    print("FIXED com factor_base <> conteudo (deveria ser 0):", cur.fetchone()[0])
    cur.execute("SELECT count(*) FROM presentations WHERE sale_unit_recognized IS NULL")
    print("sale_unit NULL (deveria ser 0):", cur.fetchone()[0])
    conn.close()


def main():
    return executar_comandos(cmd_dry_run, cmd_apply, cmd_verify)


if __name__ == "__main__":
    main()

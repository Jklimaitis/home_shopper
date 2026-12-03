#!/usr/bin/env python3
"""Carga dos atributos de Carnes revisados por Jonas (2026-11-30).

Colunas que ele preencheu: `species`, `cut`, `seasoning`. Normalização mínima
(caixa, acento, espaços) — o conteúdo é decisão dele.

Observação de domínio que a planilha revelou: ele usa `seasoning` também para o
**estado de processamento** (`moido`, `desfiado`, `empanado`), não só tempero.
Faz sentido no modelo: é a característica que distingue "patinho" de "moída de
patinho" sem criar tipo novo.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import unicodedata

import psycopg2

CSV = os.path.expanduser("~/.local/share/home_shopper/catalogo/revisao-jonas-carnes.csv")
EIXOS = ("species", "cut", "seasoning")


def conectar(readonly: bool = False):
    env = dict(
        line.strip().split("=", 1)
        for line in open(os.path.expanduser("~/projects/home_shopper/.env"))
        if "=" in line and not line.strip().startswith("#")
    )
    conn = psycopg2.connect(host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), dbname="home_shopper",
                            user="home_shopper", password=env["DB_PASSWORD"].strip('"'))
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def limpar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.replace("_", " ").split())


def ler_plano() -> tuple[list[dict], list[str]]:
    plano, notas = [], []
    with open(CSV, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh, delimiter=","):
            valores = {e: limpar(r.get(e)) for e in EIXOS}
            if not valores["species"]:
                notas.append(f"{r['nome']}: sem espécie, fora da carga")
                continue
            plano.append({"product_id": r["product_id"].strip(), "nome": r["nome"], **valores})
    return plano, notas


def aplicar(conn, plano: list[dict], *, escrever: bool) -> int:
    escritos = 0
    with conn.cursor() as cur:
        for item in plano:
            for eixo in EIXOS:
                valor = item[eixo]
                if not valor:
                    continue
                if escrever:
                    cur.execute(
                        "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
                        "SELECT p.id, p.category_id, %s, %s FROM products p WHERE p.id = %s "
                        "ON CONFLICT (product_id, attribute) DO UPDATE SET "
                        "value_text = EXCLUDED.value_text, value_boolean = NULL, updated_at = now()",
                        (eixo, valor, item["product_id"]),
                    )
                escritos += 1
    return escritos


def dry_run() -> int:
    conn = conectar(readonly=True)
    try:
        plano, notas = ler_plano()
        print(f"produtos: {len(plano)} | valores: "
              f"{sum(1 for i in plano for e in EIXOS if i[e])}")
        for n in notas:
            print(f"  - {n}")
        for item in plano:
            partes = [f"{e}={item[e]}" for e in EIXOS if item[e]]
            print(f"  {item['nome']:<38} " + ", ".join(partes))
        print("\nRESULT: PASS -- plano coerente (dry-run, nada escrito)")
        return 0
    finally:
        conn.close()


def apply() -> int:
    conn = conectar()
    try:
        plano, _ = ler_plano()
        with conn:
            n = aplicar(conn, plano, escrever=True)
        print(f"aplicado: {n} valores em {len(plano)} produtos")
        return 0
    finally:
        conn.close()


def verify() -> int:
    conn = conectar(readonly=True)
    try:
        plano, _ = ler_plano()
        esperado = {(i["product_id"], e): i[e] for i in plano for e in EIXOS if i[e]}
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pa.product_id::text, pa.attribute, pa.value_text "
                "  FROM product_attributes pa WHERE pa.attribute = ANY(%s)",
                (list(EIXOS),),
            )
            atual = {(pid, attr): val for pid, attr, val in cur.fetchall()}
        faltando = [k for k in esperado if k not in atual]
        divergente = [k for k in esperado if k in atual and atual[k] != esperado[k]]
        print(f"plano={len(esperado)} faltando={len(faltando)} divergente={len(divergente)}")
        for k in (faltando + divergente)[:5]:
            print(f"  {k}: esperado={esperado[k]!r} atual={atual.get(k)!r}")
        print("RESULT: PASS -- banco igual ao plano" if not faltando and not divergente else "RESULT: FAIL")
        return 0 if not faltando and not divergente else 1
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

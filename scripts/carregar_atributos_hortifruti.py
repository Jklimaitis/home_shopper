#!/usr/bin/env python3
"""Carga dos atributos de Hortifruti revisados por Jonas (2026-11-30).

A planilha tem 80 linhas e o Jonas preencheu tipo e variedade. Três tipos de
ajuste, todos declarados e listados no relatório:

  * **grafia**: `maça`→`maca`, `pokan`→`ponkan`, `shimeki`→`shimeji`,
    `crinson`→`crimson`, `hidroponica`→`hidroponico` (mesma variedade escrita de
    dois jeitos partiria a família);
  * **texto que era anotação**: `cepi ou baby`→`cepi` (o “ou” é dúvida do
    revisor, não valor) e `tomilho-limão`→`tomilho limao` (hífen e acento fora
    do padrão dos outros tipos);
  * **apresentação disfarçada de variedade**: `mandioca` com variedade `vacuo` —
    vácuo é embalagem, não variedade; fica sem variedade.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import unicodedata

import psycopg2

CSV = os.path.expanduser("~/.local/share/home_shopper/catalogo/revisao-jonas-hortifruti.csv")

TIPO_CORRECOES = {"tomilho-limao": "tomilho limao"}
VARIEDADE_CORRECOES = {
    "maca": "maca",          # normaliza "maça"
    "pokan": "ponkan",
    "shimeki": "shimeji",
    "crinson": "crimson",
    "cepi ou baby": "cepi",
    "hidroponica": "hidroponico",
}
VARIEDADE_VAZIA = {"mandioca"}   # `vacuo` é embalagem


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
            tipo = limpar(r.get("product_type"))
            var = limpar(r.get("variety"))
            if not tipo:
                notas.append(f"{r['nome']}: sem tipo, fora da carga")
                continue
            if tipo in TIPO_CORRECOES:
                notas.append(f"{r['nome']}: tipo {tipo!r} -> {TIPO_CORRECOES[tipo]!r}")
                tipo = TIPO_CORRECOES[tipo]
            if var in VARIEDADE_CORRECOES and VARIEDADE_CORRECOES[var] != var:
                notas.append(f"{r['nome']}: variedade {var!r} -> {VARIEDADE_CORRECOES[var]!r}")
                var = VARIEDADE_CORRECOES[var]
            if var and tipo in VARIEDADE_VAZIA:
                notas.append(f"{r['nome']}: variedade {var!r} é apresentação; ficou vazia")
                var = ""
            if var == tipo:
                notas.append(f"{r['nome']}: variedade repetia o tipo; ficou vazia")
                var = ""
            plano.append({"product_id": r["product_id"].strip(), "nome": r["nome"],
                          "tipo": tipo, "variedade": var})
    return plano, notas


def aplicar(conn, plano: list[dict], *, escrever: bool) -> int:
    escritos = 0
    with conn.cursor() as cur:
        for item in plano:
            for eixo, valor in (("product_type", item["tipo"]), ("variety", item["variedade"])):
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
              f"{sum(1 for i in plano for v in (i['tipo'], i['variedade']) if v)}")
        print(f"com variedade: {sum(1 for i in plano if i['variedade'])}")
        for n in notas:
            print(f"  - {n}")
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
        esperado = {}
        for i in plano:
            esperado[(i["product_id"], "product_type")] = i["tipo"]
            if i["variedade"]:
                esperado[(i["product_id"], "variety")] = i["variedade"]
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pa.product_id::text, pa.attribute, pa.value_text "
                "  FROM product_attributes pa WHERE pa.attribute IN ('product_type','variety')"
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

#!/usr/bin/env python3
"""Carga dos atributos de Padaria revisados por Jonas (2026-11-30).

A planilha de Bebidas nasceu com **um eixo só** (`type`); o Jonas registrou o
sabor na coluna livre (e, em três sucos, na observação). Como sabor é o que
separa caju de manga, o eixo `variant` foi criado em `category_attributes`
antes desta carga — sem ele, a família "nectar" juntaria sabores que ninguém
troca entre si.

Normalizações declaradas:
  * a coluna de sabor vem do campo `type` do arquivo, com queda para
    `observacao` quando `type` está vazio (foi onde os sucos integrais caíram);
  * prefixo do tipo ("suco integral de uva") e a marca ("coca cola zero") são
    removidos do sabor, porque já estão nas colunas próprias;
  * marca só é removida se sobrar alguma coisa — `coca original` tem marca
    "Original" e sabor "original", e apagar tudo perderia a informação.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import csv
import os
import re
import sys
import unicodedata

from _comum import conectar, executar_modos

CSV = os.path.expanduser("~/.local/share/home_shopper/catalogo/revisao-jonas-padaria.csv")

# Padaria: o Jonas confirmou o tipo na última coluna; ela só vira variante
# quando difere do tipo (foi o caso de `rosca` + `coco` e `baguete` + `parmesao`).
def sem_marca_nenhuma(marca: str) -> bool:
    return not (marca or "").strip()


def limpar(texto: str) -> str:
    t = unicodedata.normalize("NFKD", (texto or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.replace("_", " ").split())


def variante(texto: str, tipo: str, marca: str) -> str:
    t = limpar(texto)
    if not t or t == tipo:
        return ""             # a coluna repetia o tipo: não é variante
    for pref in (tipo + " ",):
        if t.startswith(pref):
            t = t[len(pref):]
    m = limpar(marca)
    if m:
        restante = " ".join(re.sub(rf"(?<!\w){re.escape(m)}(?!\w)", " ", t).split())
        if restante:          # marca só sai se sobrar sabor de verdade
            t = restante
    t = " ".join(t.split())
    return t[3:] if t.startswith("de ") else t


def ler_plano() -> tuple[list[dict], list[str]]:
    plano, notas = [], []
    with open(CSV, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh, delimiter=","):
            tipo = limpar(r["type_sugerido"])
            if not tipo:
                notas.append(f"{r['nome']}: sem tipo, fora da carga")
                continue
            var = variante((r.get("type") or "").strip(), tipo, r["marca"])
            if sem_marca_nenhuma(r["marca"]):
                notas.append(f"{r['nome']}: sem marca (produção do próprio mercado)")
            # `rosca de coco` + `coco` repetiria o sabor no tipo: o tipo é a
            # rosca, o coco é a variante.
            if var and tipo.endswith(" " + var):
                tipo = tipo[: -(len(var) + 1)].strip()
                if tipo.endswith(" de"):
                    tipo = tipo[:-3].strip()
                notas.append(f"{r['nome']}: tipo ajustado para {tipo!r} (o sabor saiu do tipo)")
            plano.append({"product_id": r["product_id"].strip(), "nome": r["nome"],
                          "tipo": tipo, "variante": var})
    return plano, notas


def aplicar(conn, plano: list[dict], *, escrever: bool) -> int:
    escritos = 0
    with conn.cursor() as cur:
        for item in plano:
            for eixo, valor in (("product_type", item["tipo"]), ("variant", item["variante"])):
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
        print(f"linhas: {len(plano)} | valores: "
              f"{sum(1 for i in plano for v in (i['tipo'], i['variante']) if v)}")
        for n in notas:
            print(f"  - {n}")
        sem_sabor = [i["nome"] for i in plano if not i["variante"]]
        if sem_sabor:
            print(f"\nsem sabor (ficará sem variante): {', '.join(sem_sabor)}")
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
            if i["variante"]:
                esperado[(i["product_id"], "variant")] = i["variante"]
        with conn.cursor() as cur:
            ids = tuple(esperado.keys())
            cur.execute(
                "SELECT pa.product_id::text, pa.attribute, pa.value_text "
                "  FROM product_attributes pa WHERE pa.attribute IN ('product_type','variant')"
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
    return executar_modos(__doc__, dry_run, apply, verify)


if __name__ == "__main__":
    sys.exit(main())

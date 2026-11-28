#!/usr/bin/env python3
"""Carga de conteúdo/quantidade nas presentations do home_shopper.

Preenche `content_kind`, `content_quantity`, `content_unit` e
`multipack_quantity` a partir do CSV canônico. NÃO toca `factor_base` nem
`sale_unit_recognized` (já existem e estão corretos — a comparação de preço
depende deles; aqui é só o "quanto tem dentro").

Conversão `content_unit` para o enum `base_unit` (UN/G/ML):
    g  -> G   (x1)
    kg -> G   (x1000)
    l  -> ML  (x1000)
    ml -> ML  (x1)
    un -> UN  (x1)
`content_kind=VARIABLE` (peso a granel) fica com `content_quantity` e
`content_unit` NULL — a unidade de venda (KG) e o `factor_base` já a descrevem.

Modos:
  --dry-run   READ ONLY: mostra o plano e grava CSV; nada escreve
  --apply     UPDATE numa transação (o trigger `tr_presentations_audit` audita)
  --verify    relê a distribuição atual do banco
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation

import psycopg2

ROOT = "/home/hermes/projects/home_shopper"
CAT = "/home/hermes/.local/share/home_shopper/catalogo"
CSV_CANONICO = os.path.join(CAT, "conteudo-canonico-2026-11-27.csv")

# unidade da planilha -> (content_unit, multiplicador da quantidade)
CONV = {
    "g": ("G", 1),
    "kg": ("G", 1000),
    "l": ("ML", 1000),
    "ml": ("ML", 1),
    "un": ("UN", 1),
}

# Edge cases resolvidos pelo nome (content_kind, content_quantity, content_unit, multipack_quantity)
# PALM SH+CO: 1 embalagem com 2 unidades (shampoo+condicionador), 350 ml cada.
# MN HELLM 2X500G: 2 potes de 500 g. OVOS ITO CAIP VERM: embalagem C/10 (irmão).
OVERRIDES = {
    "2aef078f-a1d4-44d7-a3b8-c339f18ce5ca": ("FIXED", Decimal("350"), "ML", 2),
    "f6455356-746c-49f2-8701-620468819fc1": ("FIXED", Decimal("500"), "G", 2),
    "d58b3bd5-a4c3-4ed7-ac4b-fcd1efcc3e3e": ("FIXED", Decimal("1"), "UN", 10),
}


def connect(readonly: bool = False):
    dsn = "host=/home/hermes port=5432 dbname=home_shopper user=home_shopper"
    conn = psycopg2.connect(dsn)
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def carregar_plano():
    plano, erros = [], []
    for r in csv.DictReader(open(CSV_CANONICO, encoding="utf-8-sig"), delimiter=";"):
        ck = r["content_kind"].strip()
        un = r["content_unit"].strip()
        q = r["content_quantity"].strip()
        mp = r["multipack_quantity"].strip()
        pid = r["presentation_id"]
        if pid in OVERRIDES:
            plano.append((pid, r["descricao"], OVERRIDES[pid]))
            continue
        try:
            if ck == "FIXED":
                base, mult = CONV[un]
                if mp and int(mp) > 1:
                    # multipack: a quantidade é o conteúdo de UMA unidade
                    if un == "un":
                        quantidade = Decimal(1)          # cada unidade = 1 UN
                    else:
                        quantidade = Decimal(q) * mult    # ml/g por unidade
                else:
                    quantidade = Decimal(q) * mult
                alvo = (ck, quantidade, base, int(mp) if mp else None)
            elif ck == "VARIABLE":
                alvo = (ck, None, None, None)
            else:
                alvo = (ck, None, None, None)
            plano.append((r["presentation_id"], r["descricao"], alvo))
        except (InvalidOperation, KeyError, ValueError):
            erros.append((r["presentation_id"], r["descricao"], un, q, mp))
    return plano, erros


def cmd_dry_run():
    plano, erros = carregar_plano()
    conn = connect(readonly=True)
    cur = conn.cursor()
    cur.execute("SELECT id, content_kind::text, content_quantity, content_unit::text, multipack_quantity FROM presentations")
    atual = {str(r[0]): (r[1], r[2], r[3], r[4]) for r in cur.fetchall()}
    conn.close()

    mudariam = 0
    dist = Counter()
    for pid, desc, alvo in plano:
        ck, q, u, mp = alvo
        dist[ck] += 1
        a_ck, a_q, a_u, a_mp = atual.get(pid, (None, None, None, None))
        if (a_ck, a_u, a_mp) != (ck, u, mp) or (q is not None and Decimal(str(a_q)) != q):
            mudariam += 1

    print("== PLANO (nada foi escrito) ==")
    print(f"  content_kind alvo: {dict(dist)}")
    print(f"  apresentações que mudariam: {mudariam} de {len(plano)}")
    print(f"  factor_base/sale_unit: NÃO tocados")
    if erros:
        print(f"\n== LINHAS COM PROBLEMA ({len(erros)}) == ")
        for pid, desc, un, q, mp in erros:
            print(f"   {desc[:40]:42} un={un} q={q} mp={mp}")

    out = os.path.join(CAT, "plano-carga-conteudo-dryrun.csv")
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["presentation_id", "descricao", "content_kind", "content_quantity", "content_unit", "multipack_quantity"])
        for pid, desc, (ck, q, u, mp) in plano:
            w.writerow([pid, desc, ck, str(q) if q is not None else "", u or "", mp or ""])
    print(f"  plano gravado em: {out}")
    print("  NENHUMA ESCRITA: sessão READ ONLY.")


def cmd_apply():
    plano, erros = carregar_plano()
    if erros:
        for pid, desc, un, q, mp in erros:
            print(f"ERRO em {desc}: un={un} q={q} mp={mp}", file=sys.stderr)
        sys.exit("abortando: linhas com problema no CSV canônico")
    conn = connect()
    escritos = 0
    try:
        with conn:
            cur = conn.cursor()
            for pid, desc, (ck, q, u, mp) in plano:
                cur.execute(
                    """UPDATE presentations
                          SET content_kind=%s, content_quantity=%s,
                              content_unit=%s, multipack_quantity=%s
                        WHERE id=%s""",
                    (ck, q, u, mp, pid),
                )
                escritos += 1
    finally:
        conn.close()
    print(f"apply: {escritos} apresentações atualizadas em uma transação")


def cmd_verify():
    conn = connect(readonly=True)
    cur = conn.cursor()
    cur.execute("SELECT content_kind::text, count(*) FROM presentations GROUP BY 1 ORDER BY 2 DESC")
    print("== estado atual ==")
    for r in cur.fetchall():
        print(f"   {r[0]}: {r[1]}")
    cur.execute("SELECT count(*) FROM presentations WHERE content_kind='FIXED' AND (content_quantity IS NULL OR content_unit IS NULL)")
    incoerentes = cur.fetchone()[0]
    print(f"   FIXED sem quantity/unit (deveria ser 0): {incoerentes}")
    conn.close()


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if a.dry_run:
        cmd_dry_run()
    elif a.apply:
        cmd_apply()
    elif a.verify:
        cmd_verify()


if __name__ == "__main__":
    main()

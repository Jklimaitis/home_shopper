#!/usr/bin/env python3
"""Carga dos atributos de Laticínios revisados por Jonas (Fase 2, P02=P03=A).

O CSV é a planilha revisada à mão: `produto`, `gordura`, `variante`,
`sem_lactose`. O script NÃO deriva nada -- ele grava o que a pessoa decidiu, com
as três correções declaradas abaixo (aprovadas em 2026-11-30).

Regras:
  * `product_type` e `fat_content` e `variant` viram `value_text`;
    `lactose_free` vira `value_boolean` (sim -> TRUE, não -> FALSE);
  * campo vazio = NÃO escreve a linha (desconhecido; nunca "igual");
  * produto fora de Laticínios, fundido ou inexistente é erro, não aviso;
  * eixo que a categoria não declara é erro (a FK também recusaria).

Modos:
  --dry-run   READ ONLY: plano, erros e as famílias que sairiam
  --apply     UPSERT numa transação (`ON CONFLICT (product_id, attribute)`)
  --verify    relê o banco e compara com o plano, e remonta as famílias

Uso:
  PYTHONPATH= ~/.cache/hermes-verif/hs-venv/bin/python \
      ~/projects/home_shopper/scripts/carregar_atributos.py --dry-run
"""
from __future__ import annotations

import argparse
import collections
import csv
import os
import sys

import psycopg2

CAT = os.path.expanduser("~/.local/share/home_shopper/catalogo")
CSV_PLANO = os.path.join(CAT, "plano-atributos-laticinios-2026-11-30.csv")
CATEGORIA = "laticínios"

# Eixos que a carga toca, na ordem em que são escritos.
EIXOS_TEXTO = ("product_type", "fat_content", "variant")
EIXO_BOOLEANO = "lactose_free"


def connect(readonly: bool = False):
    conn = psycopg2.connect(host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), port=5432,
                            dbname="home_shopper", user="home_shopper")
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def ler_plano() -> list[dict]:
    with open(CSV_PLANO, encoding="utf-8-sig", newline="") as fh:
        return [
            {k: (v or "").strip() for k, v in r.items()}
            for r in csv.DictReader(fh, delimiter=";")
        ]


def valores_da_linha(r: dict) -> dict[str, tuple[str, object]]:
    """`{atributo: (coluna, valor)}` -- só o que a pessoa preencheu."""
    saida: dict[str, tuple[str, object]] = {}
    for eixo, coluna in (("product_type", "produto"), ("fat_content", "gordura"),
                         ("variant", "variante")):
        if r[coluna]:
            saida[eixo] = ("value_text", r[coluna])
    if r["sem_lactose"]:
        if r["sem_lactose"] not in ("TRUE", "FALSE"):
            raise ValueError(f"sem_lactose inválido: {r['sem_lactose']!r}")
        saida[EIXO_BOOLEANO] = ("value_boolean", r["sem_lactose"] == "TRUE")
    return saida


def diagnosticar(conn, plano: list[dict]) -> list[str]:
    """Produto existe, é de Laticínios, não está fundido, eixo declarado."""
    erros: list[str] = []
    with conn.cursor() as cur:
        for r in plano:
            cur.execute(
                "SELECT p.name, p.merged_into, lower(btrim(c.name)) AS categoria "
                "  FROM products p LEFT JOIN categories c ON c.id = p.category_id "
                " WHERE p.id = %s",
                (r["product_id"],),
            )
            row = cur.fetchone()
            if row is None:
                erros.append(f"produto inexistente: {r['product_id']} ({r['nome']})")
                continue
            nome, fundido, categoria = row
            if categoria != CATEGORIA:
                erros.append(f"fora de Laticínios: {nome} (categoria={categoria})")
            if fundido is not None:
                erros.append(f"produto fundido: {nome}")
            try:
                valores = valores_da_linha(r)
            except ValueError as exc:
                erros.append(f"{nome}: {exc}")
                continue
            for eixo in valores:
                cur.execute(
                    "SELECT 1 FROM category_attributes ca "
                    "  JOIN products p ON p.category_id = ca.category_id "
                    " WHERE p.id = %s AND ca.attribute = %s",
                    (r["product_id"], eixo),
                )
                if cur.fetchone() is None:
                    erros.append(f"eixo não declarado na categoria: {nome} -> {eixo}")
    return erros


def familias(linhas: list[dict]) -> list[tuple[tuple, list[str]]]:
    """Agrupa pelo que DEFINE a família: tipo, gordura, variante e lactose."""
    grupos: dict[tuple, list[str]] = collections.defaultdict(list)
    for r in linhas:
        chave = (
            r["produto"] or "(vazio)",
            r["gordura"] or "(vazio)",
            r["variante"] or "(vazio)",
            r["sem_lactose"] or "(vazio)",
        )
        grupos[chave].append(f"{r['nome']} ({r['marca']})" if r["marca"] else r["nome"])
    return sorted(grupos.items(), key=lambda kv: (-len(kv[1]), kv[0]))


def resumo_familias(linhas: list[dict]) -> str:
    partes = []
    for chave, membros in familias(linhas):
        if len(membros) > 1:
            partes.append(f"  {len(membros):2d}  {chave[0]} | gordura={chave[1]} | "
                          f"variante={chave[2]} | sem_lactose={chave[3]}")
    unicas = sum(1 for _, m in familias(linhas) if len(m) == 1)
    return "\n".join(partes) + f"\n  ({unicas} grupos de 1 produto — não viram família)"


def dry_run() -> int:
    conn = connect(readonly=True)
    try:
        plano = ler_plano()
        erros = diagnosticar(conn, plano)
        contagem = collections.Counter()
        for r in plano:
            for eixo in valores_da_linha(r):
                contagem[eixo] += 1
        print(f"plano: {len(plano)} produtos | {sum(contagem.values())} valores")
        for eixo, n in sorted(contagem.items()):
            print(f"  {eixo:14s} {n}")
        if erros:
            print(f"\nERROS ({len(erros)}):")
            for e in erros:
                print(f"  - {e}")
            return 1
        print("\nfamílias que a carga produz:")
        print(resumo_familias(plano))
        print("\nRESULT: PASS -- plano coerente (dry-run, nada escrito)")
        return 0
    finally:
        conn.close()


def apply() -> int:
    conn = connect()
    try:
        plano = ler_plano()
        erros = diagnosticar(conn, plano)
        if erros:
            print("recusado: o plano tem erro e nada foi escrito")
            for e in erros:
                print(f"  - {e}")
            return 1
        escritos = 0
        with conn:  # transação única
            with conn.cursor() as cur:
                for r in plano:
                    for eixo, (coluna, valor) in valores_da_linha(r).items():
                        outro = "value_boolean" if coluna == "value_text" else "value_text"
                        cur.execute(
                            f"INSERT INTO product_attributes "
                            f"(product_id, category_id, attribute, {coluna}) "
                            f"SELECT p.id, p.category_id, %s, %s FROM products p WHERE p.id = %s "
                            f"ON CONFLICT (product_id, attribute) DO UPDATE SET "
                            f"{coluna} = EXCLUDED.{coluna}, {outro} = NULL, updated_at = now()",
                            (eixo, valor, r["product_id"]),
                        )
                        escritos += 1
        print(f"aplicado: {escritos} valores em {len(plano)} produtos")
        return 0
    finally:
        conn.close()


def verify() -> int:
    conn = connect(readonly=True)
    try:
        plano = ler_plano()
        esperado: dict[tuple[str, str], object] = {}
        for r in plano:
            for eixo, (coluna, valor) in valores_da_linha(r).items():
                esperado[(r["product_id"], eixo)] = valor
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pa.product_id::text, pa.attribute, pa.value_text, pa.value_boolean "
                "  FROM product_attributes pa "
                "  JOIN products p ON p.id = pa.product_id "
                "  JOIN categories c ON c.id = p.category_id "
                " WHERE lower(btrim(c.name)) = %s",
                (CATEGORIA,),
            )
            atual = {(pid, atributo): (texto if texto is not None else flag)
                     for pid, atributo, texto, flag in cur.fetchall()}
        faltando = [k for k in esperado if k not in atual]
        divergente = [k for k in esperado if k in atual and atual[k] != esperado[k]]
        extra = [k for k in atual if k not in esperado]
        print(f"plano={len(esperado)} banco={len(atual)} "
              f"faltando={len(faltando)} divergente={len(divergente)} extra={len(extra)}")
        for k in faltando[:5]:
            print(f"  faltando: {k}")
        for k in divergente[:5]:
            print(f"  divergente: {k} esperado={esperado[k]!r} atual={atual[k]!r}")
        if not faltando and not divergente:
            linhas = [{**r, "sem_lactose": {"TRUE": "TRUE", "FALSE": "FALSE"}.get(r["sem_lactose"], "")}
                      for r in plano]
            print("\nfamílias lidas do banco (mesmo plano):")
            print(resumo_familias(linhas))
            print("RESULT: PASS -- banco igual ao plano revisado")
            return 0
        return 1
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    modo = ap.add_mutually_exclusive_group(required=True)
    modo.add_argument("--dry-run", action="store_true")
    modo.add_argument("--apply", action="store_true")
    modo.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    if args.dry_run:
        return dry_run()
    if args.apply:
        return apply()
    return verify()


if __name__ == "__main__":
    sys.exit(main())

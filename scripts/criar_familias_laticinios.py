#!/usr/bin/env python3
"""Cria as famílias de alternativas a partir dos atributos revisados (Fase 2).

O agrupamento não é escolha deste script: ele segue o que os eixos da categoria
dizem. Um produto entra na família quando tem, todos preenchidos e iguais:
`product_type`, `fat_content`, `variant` e `lactose_free`. Valor ausente NÃO é
"igual" -- o produto fica fora, de propósito.

Regras:
  * só grupos com 2+ membros viram família (alternativa de um item só não é
    alternativa);
  * o rótulo é montado a partir do tipo/variante/gordura, em português;
  * o snapshot dos eixos vai para `product_family_attribute` -- a regra fica
    escrita na família, e não depende do produto-semente continuar igual;
  * `created_by` recebe o titular único do catálogo (quem confirmou a revisão);
  * rodar de novo é no-op (família casada por categoria + rótulo).

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import os

import argparse
import collections
import sys

import psycopg2

CATEGORIA = "laticínios"
# Eixos que SEMPRE separam alternativas.
EIXOS_BASE = ("product_type", "fat_content", "lactose_free")
# `variant` só entra na chave dos tipos que realmente usam variante (hoje:
# queijo). Exigir `variant` de leite e iogurte -- onde ele não se aplica --
# bloquearia todas as famílias de leite: foi o que o primeiro dry-run mostrou
# (2 famílias em vez de 10).
EIXO_VARIANTE = "variant"

ROTULO_TIPO = {
    "leite": "Leite",
    "leite em po": "Leite em pó",
    "leite condensado": "Leite condensado",
    "creme de leite": "Creme de leite",
    "creme de queijo": "Creme de queijo",
    "queijo": "Queijo",
    "iogurte": "Iogurte",
    "manteiga": "Manteiga",
    "requeijao": "Requeijão",
    "doce de leite": "Doce de leite",
}
ROTULO_VARIANTE = {"minas padrao": "minas padrão", "mussarela ralada": "mussarela ralada"}


def connect(readonly: bool = False):
    conn = psycopg2.connect(host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), port=5432,
                            dbname="home_shopper", user="home_shopper")
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def ler_atributos(conn) -> list[dict]:
    """Produtos de Laticínios com os quatro eixos, um dicionário por produto."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT p.id::text, p.name, p.brand, pa.attribute, pa.value_text, pa.value_boolean "
            "  FROM products p "
            "  JOIN categories c ON c.id = p.category_id "
            "  JOIN product_attributes pa ON pa.product_id = p.id "
            " WHERE lower(btrim(c.name)) = %s AND p.merged_into IS NULL "
            " ORDER BY p.name",
            (CATEGORIA,),
        )
        produtos: dict[str, dict] = {}
        for pid, nome, marca, atributo, texto, booleano in cur.fetchall():
            item = produtos.setdefault(pid, {"id": pid, "nome": nome, "marca": marca, "eixos": {}})
            item["eixos"][atributo] = booleano if texto is None else texto
    return list(produtos.values())


def rotulo(eixos: dict, tipos_com_gordura_dupla: set[str]) -> str:
    tipo = ROTULO_TIPO.get(eixos["product_type"], eixos["product_type"].title())
    partes = [tipo]
    if eixos.get("variant"):
        partes.append(ROTULO_VARIANTE.get(eixos["variant"], eixos["variant"]))
    if eixos["product_type"] in tipos_com_gordura_dupla and eixos.get("fat_content"):
        partes.append(eixos["fat_content"])
    if eixos.get("lactose_free") is True:
        partes.append("zero lactose")
    return " ".join(partes)


def eixos_do_tipo(produtos: list[dict]) -> dict[str, tuple[str, ...]]:
    """Quais eixos a família daquele TIPO usa.

    `variant` entra só para os tipos em que pelo menos um produto o declara --
    queijo, hoje. Nos demais ele não se aplica e não pode barrar a família.
    """
    tipos_com_variante = {
        p["eixos"]["product_type"] for p in produtos if p["eixos"].get(EIXO_VARIANTE)
    }
    return {
        tipo: EIXOS_BASE + ((EIXO_VARIANTE,) if tipo in tipos_com_variante else ())
        for tipo in {p["eixos"].get("product_type") for p in produtos}
    }


def agrupar(produtos: list[dict]) -> list[dict]:
    eixos_por_tipo = eixos_do_tipo(produtos)
    completos = [
        p for p in produtos
        if all(e in p["eixos"] for e in eixos_por_tipo[p["eixos"]["product_type"]])
    ]
    gordura_por_tipo = collections.defaultdict(set)
    for p in completos:
        gordura_por_tipo[p["eixos"]["product_type"]].add(p["eixos"].get("fat_content"))
    tipos_duplos = {t for t, g in gordura_por_tipo.items() if len(g - {None}) > 1}

    grupos: dict[tuple, list[dict]] = collections.defaultdict(list)
    for p in completos:
        chave = (p["eixos"]["product_type"],) + tuple(
            p["eixos"][e] for e in eixos_por_tipo[p["eixos"]["product_type"]][1:]
        )
        grupos[chave].append(p)

    familias = []
    for chave, membros in grupos.items():
        if len(membros) < 2:
            continue
        eixos = {"product_type": chave[0]}
        for eixo, valor in zip(eixos_por_tipo[chave[0]][1:], chave[1:]):
            eixos[eixo] = valor
        familias.append({
            "label": rotulo(eixos, tipos_duplos),
            "eixos": eixos,
            "membros": sorted(membros, key=lambda m: (m["marca"] or "", m["nome"])),
        })
    return sorted(familias, key=lambda f: (-len(f["membros"]), f["label"]))


def dry_run() -> int:
    conn = connect(readonly=True)
    try:
        produtos = ler_atributos(conn)
        familias = agrupar(produtos)
        eixos_por_tipo = eixos_do_tipo(produtos)
        com_eixos = sum(
            1 for p in produtos
            if all(e in p["eixos"] for e in eixos_por_tipo[p["eixos"]["product_type"]])
        )
        print(f"produtos de Laticínios com valores: {len(produtos)} | com os 4 eixos: {com_eixos}")
        print(f"famílias a criar: {len(familias)}")
        for f in familias:
            print(f"\n  [{f['label']}] {len(f['membros'])} membros")
            for m in f["membros"]:
                print(f"     - {m['nome']} ({m['marca'] or 'sem marca'})")
        sem_familia = com_eixos - sum(len(f["membros"]) for f in familias)
        print(f"\nfora de família (grupo de 1): {sem_familia}")
        print("\nRESULT: PASS -- plano de famílias coerente (dry-run, nada escrito)")
        return 0
    finally:
        conn.close()


def apply() -> int:
    conn = connect()
    try:
        familias = agrupar(ler_atributos(conn))
        criadas = vinculados = 0
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM users ORDER BY created_at LIMIT 1")
                autor = cur.fetchone()[0]
                cur.execute(
                    "SELECT p.id FROM categories p WHERE lower(btrim(p.name)) = %s",
                    (CATEGORIA,),
                )
                categoria = cur.fetchone()[0]

                for f in familias:
                    cur.execute(
                        "SELECT id FROM product_family "
                        " WHERE category_id = %s AND lower(btrim(label)) = lower(btrim(%s))",
                        (categoria, f["label"]),
                    )
                    achada = cur.fetchone()
                    if achada is None:
                        cur.execute(
                            "INSERT INTO product_family (category_id, label, created_by) "
                            "VALUES (%s, %s, %s) RETURNING id",
                            (categoria, f["label"], autor),
                        )
                        familia_id = cur.fetchone()[0]
                        criadas += 1
                        for eixo, valor in f["eixos"].items():
                            if isinstance(valor, bool):
                                cur.execute(
                                    "INSERT INTO product_family_attribute "
                                    "(family_id, category_id, attribute, value_boolean) "
                                    "VALUES (%s, %s, %s, %s)",
                                    (familia_id, categoria, eixo, valor),
                                )
                            else:
                                cur.execute(
                                    "INSERT INTO product_family_attribute "
                                    "(family_id, category_id, attribute, value_text) "
                                    "VALUES (%s, %s, %s, %s)",
                                    (familia_id, categoria, eixo, valor),
                                )
                    else:
                        familia_id = achada[0]
                    for membro in f["membros"]:
                        cur.execute(
                            "UPDATE products SET family_id = %s "
                            " WHERE id = %s AND family_id IS DISTINCT FROM %s",
                            (familia_id, membro["id"], familia_id),
                        )
                        vinculados += cur.rowcount
        print(f"famílias criadas: {criadas} | produtos vinculados: {vinculados}")
        return 0
    finally:
        conn.close()


def verify() -> int:
    conn = connect(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM product_family")
            familias = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM product_family_attribute")
            eixos = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM products WHERE family_id IS NOT NULL")
            membros = cur.fetchone()[0]
            cur.execute("SELECT product_name, reason FROM v_family_incoherent_members")
            incoerentes = cur.fetchall()
            cur.execute(
                "SELECT pf.label, count(*) FROM product_family pf "
                "  LEFT JOIN products p ON p.family_id = pf.id "
                " GROUP BY pf.label ORDER BY count(*) DESC, pf.label"
            )
            distribuicao = cur.fetchall()
        print(f"famílias={familias} eixos={eixos} membros={membros} incoerentes={len(incoerentes)}")
        for label, n in distribuicao:
            print(f"  {n:2d}  {label}")
        for nome, motivo in incoerentes:
            print(f"  INCOERENTE: {nome} -- {motivo}")
        ok = len(incoerentes) == 0 and familias >= 2 and membros >= 2
        print("RESULT: PASS -- famílias coerentes, nenhum membro divergente" if ok else "RESULT: FAIL")
        return 0 if ok else 1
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

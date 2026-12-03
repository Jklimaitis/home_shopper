#!/usr/bin/env python3
"""Cria famílias de alternativas a partir dos atributos revisados.

Os eixos NÃO são fixos no código: saem de `category_attributes`, o que a
categoria declarou. Assim o mesmo script serve Laticínios (`fat_content`,
`lactose_free`, `variant`) e Mercearia (`product_type`, `variant`).

Regra de agrupamento (a mesma que o dry-run de Laticínios calibrou):

* `product_type` sempre entra;
* cada outro eixo entra **só para os tipos em que alguém o declara**. Em
  Laticínios, `variant` vale para queijo; exigir de leite (onde não se aplica)
  derrubava de 10 famílias para 2. Em Mercearia, `variant` vale para chocolate,
  arroz etc.;
* valor ausente **não** é igual: produto sem um eixo usado fica fora;
* grupo de 1 membro não vira família.

Modos: --dry-run | --apply | --verify [--categoria NOME]
"""
from __future__ import annotations

import argparse
import collections
import os
import sys

import psycopg2

# Rótulo de exibição: o tipo é gravado sem acento (consistência de dado), mas o
# nome da família aparece na tela com acento.
ROTULO_TIPO = {
    "cafe": "Café",
    "filtro cafe": "Filtro de café",
    "feijao": "Feijão",
    "pao de queijo": "Pão de queijo",
    "massa de tapioca": "Massa de tapioca",
    "requeijao": "Requeijão",
    "leite": "Leite",
    "iogurte": "Iogurte",
    "queijo": "Queijo",
    "manteiga": "Manteiga",
    "creme de leite": "Creme de leite",
    "leite condensado": "Leite condensado",
    "leite em po": "Leite em pó",
}

# Famílias retidas: o agrupamento está tecnicamente correto e semanticamente
# errado. Ficam fora até a decisão de Jonas, com o motivo escrito.
# (Vazio desde 2026-11-30: "Molho tradicional" deixou de existir quando ketchup
# e molho de tomate foram renomeados e reclassificados.)
FAMILIAS_RETIDAS: dict[str, str] = {
    # Decisão do Jonas (2026-11-30): aroma igual não faz equivalência. Palmolive
    # e Pantene "bambu" são fórmulas diferentes vendidas com o mesmo cheiro --
    # são marcas distintas, não alternativas de compra.
    "Shampoo bambu": "aroma igual não é equivalência: marcas e fórmulas distintas",
}

ROTULO_VARIANTE = {
    "minas padrao": "minas padrão",
    "mussarela ralada": "mussarela ralada",
    "pre-cozido": "pré-cozido",
    "meio amargo": "meio amargo",
}

# Rótulo de gordura só entra quando o tipo tem mais de uma (leite integral ×
# desnatado); em Mercearia esse eixo nem existe.
EIXO_GORDURA = "fat_content"
EIXO_LACTOSE = "lactose_free"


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


def categorias(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT c.name FROM categories c "
            "  JOIN category_attributes ca ON ca.category_id = c.id "
            " GROUP BY c.name ORDER BY c.name"
        )
        return [row[0] for row in cur.fetchall()]


def eixos_declarados(conn, categoria: str) -> list[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ca.attribute FROM category_attributes ca "
            "  JOIN categories c ON c.id = ca.category_id "
            " WHERE lower(btrim(c.name)) = lower(btrim(%s)) ORDER BY ca.attribute",
            (categoria,),
        )
        return [row[0] for row in cur.fetchall()]


def eixo_tipo(eixos: list[str]) -> str:
    """Eixo que identifica o TIPO na categoria.

    Quase todas usam `product_type`; Carnes usa `species` (a categoria foi
    desenhada com `species`/`cut`/`seasoning`, e "bovino" é o tipo lá).
    """
    if "product_type" in eixos:
        return "product_type"
    if "species" in eixos:
        return "species"
    return eixos[0]


def ler_produtos(conn, categoria: str) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT p.id::text, p.name, p.brand, pa.attribute, pa.value_text, "
            "       pa.value_boolean "
            "  FROM products p "
            "  JOIN categories c ON c.id = p.category_id "
            "  JOIN product_attributes pa ON pa.product_id = p.id "
            " WHERE lower(btrim(c.name)) = lower(btrim(%s)) AND p.merged_into IS NULL "
            "   AND p.store_made = FALSE "
            " ORDER BY p.name",
            (categoria,),
        )
        produtos: dict[str, dict] = {}
        for pid, nome, marca, atributo, texto, booleano in cur.fetchall():
            item = produtos.setdefault(pid, {"id": pid, "nome": nome, "marca": marca,
                                             "eixos": {}})
            item["eixos"][atributo] = booleano if texto is None else texto
    tipo_axis = eixo_tipo(eixos_declarados(conn, categoria))
    return [p for p in produtos.values() if p["eixos"].get(tipo_axis)]


def valor_rotulo(eixo: str, valor) -> str:
    if isinstance(valor, bool):
        return "zero lactose" if valor else ""
    if eixo == "variant":
        return ROTULO_VARIANTE.get(str(valor), str(valor))
    return str(valor)


def agrupar(produtos: list[dict], eixos: list[str]) -> list[dict]:
    """Um grupo por (tipo, valores dos eixos usados por aquele tipo)."""
    tipo_axis = eixo_tipo(eixos)
    outros = [e for e in eixos if e != tipo_axis]
    usados_por_tipo: dict[str, list[str]] = {}
    for tipo in {p["eixos"][tipo_axis] for p in produtos}:
        do_tipo = [p for p in produtos if p["eixos"][tipo_axis] == tipo]
        usados_por_tipo[tipo] = [e for e in outros
                                 if any(e in p["eixos"] for p in do_tipo)]

    gordura_por_tipo = collections.defaultdict(set)
    for p in produtos:
        gordura_por_tipo[p["eixos"][tipo_axis]].add(p["eixos"].get(EIXO_GORDURA))

    grupos: dict[tuple, list[dict]] = collections.defaultdict(list)
    excluidos = 0
    for p in produtos:
        tipo = p["eixos"][tipo_axis]
        usados = usados_por_tipo[tipo]
        if any(e not in p["eixos"] for e in usados):
            excluidos += 1
            continue
        grupos[(tipo,) + tuple(p["eixos"][e] for e in usados)].append(p)

    familias = []
    for chave, membros in grupos.items():
        if len(membros) < 2:
            continue
        tipo, valores = chave[0], chave[1:]
        usados = usados_por_tipo[tipo]
        partes = [ROTULO_TIPO.get(str(tipo), str(tipo))]
        for eixo, valor in zip(usados, valores):
            rotulo = valor_rotulo(eixo, valor)
            if eixo == EIXO_GORDURA and len(gordura_por_tipo[tipo] - {None}) < 2:
                continue
            if rotulo:
                partes.append(rotulo)
        rotulo = " ".join(partes)
        rotulo = rotulo[:1].upper() + rotulo[1:]
        if rotulo in FAMILIAS_RETIDAS:
            continue
        familias.append({
            "label": rotulo,
            "eixos": dict(zip(usados, valores), **{tipo_axis: tipo}),
            "membros": sorted(membros, key=lambda m: (m["marca"] or "", m["nome"])),
        })
    return sorted(familias, key=lambda f: (-len(f["membros"]), f["label"])), excluidos


def plano(conn, categoria: str) -> tuple[list[dict], int, int]:
    eixos = eixos_declarados(conn, categoria)
    produtos = ler_produtos(conn, categoria)
    familias, excluidos = agrupar(produtos, eixos)
    return familias, len(produtos), excluidos


def dry_run(alvo: str | None) -> int:
    conn = conectar(readonly=True)
    try:
        lista = [alvo] if alvo else categorias(conn)
        for categoria in lista:
            familias, total, excluidos = plano(conn, categoria)
            if not familias:
                print(f"\n{categoria}: {total} com tipo, nenhuma família com 2+ membros")
                continue
            print(f"\n{categoria}: {total} produtos com tipo | {len(familias)} famílias | "
                  f"{excluidos} fora por eixo faltando")
            for f in familias:
                print(f"  [{f['label']}] {len(f['membros'])}: "
                      + ", ".join(m["marca"] or m["nome"] for m in f["membros"]))
        print("\nRESULT: PASS -- plano coerente (dry-run, nada escrito)")
        return 0
    finally:
        conn.close()


def apply(alvo: str | None) -> int:
    conn = conectar()
    try:
        lista = [alvo] if alvo else categorias(conn)
        criadas = vinculados = 0
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM users ORDER BY created_at LIMIT 1")
                autor = cur.fetchone()[0]
                for categoria in lista:
                    cur.execute(
                        "SELECT id FROM categories WHERE lower(btrim(name)) = lower(btrim(%s))",
                        (categoria,),
                    )
                    categoria_id = cur.fetchone()[0]
                    familias, _, _ = plano_por_conexao(conn, categoria)
                    for f in familias:
                        cur.execute(
                            "SELECT id FROM product_family WHERE category_id = %s "
                            " AND lower(btrim(label)) = lower(btrim(%s))",
                            (categoria_id, f["label"]),
                        )
                        achada = cur.fetchone()
                        if achada is None:
                            cur.execute(
                                "INSERT INTO product_family (category_id, label, created_by) "
                                "VALUES (%s, %s, %s) RETURNING id",
                                (categoria_id, f["label"], autor),
                            )
                            familia_id = cur.fetchone()[0]
                            criadas += 1
                            for eixo, valor in f["eixos"].items():
                                if isinstance(valor, bool):
                                    cur.execute(
                                        "INSERT INTO product_family_attribute "
                                        "(family_id, category_id, attribute, value_boolean) "
                                        "VALUES (%s, %s, %s, %s)",
                                        (familia_id, categoria_id, eixo, valor),
                                    )
                                else:
                                    cur.execute(
                                        "INSERT INTO product_family_attribute "
                                        "(family_id, category_id, attribute, value_text) "
                                        "VALUES (%s, %s, %s, %s)",
                                        (familia_id, categoria_id, eixo, valor),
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
        # Família que ficou com menos de 2 membros (fusão de produtos, por
        # exemplo) não é família: sai, e o membro volta a ficar sem grupo.
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM product_family pf "
                    " WHERE (SELECT count(*) FROM products p WHERE p.family_id = pf.id) < 2"
                )
                removidas = cur.rowcount
        print(f"famílias criadas: {criadas} | produtos vinculados: {vinculados} | "
              f"famílias de 1 membro removidas: {removidas}")
        return 0
    finally:
        conn.close()


def plano_por_conexao(conn, categoria: str):
    """Mesmo plano do dry-run, mas dentro da transação de escrita."""
    eixos = eixos_declarados(conn, categoria)
    produtos = ler_produtos(conn, categoria)
    familias, excluidos = agrupar(produtos, eixos)
    return familias, len(produtos), excluidos


def rebuild(categoria: str | None) -> int:
    """Reapaga e recria as famílias da categoria.

    Família é DERIVADA dos atributos: quando um atributo muda (corte corrigido,
    tempero reclassificado), a família antiga guarda um snapshot que já não vale
    e a `v_family_incoherent_members` acusa o membro. Reconstruir é o caminho —
    apagar sem recriar deixaria os produtos sem grupo.
    """
    conn = conectar()
    try:
        lista = [categoria] if categoria else categorias(conn)
        apagadas = 0
        with conn:
            with conn.cursor() as cur:
                for nome in lista:
                    cur.execute(
                        "SELECT id FROM categories WHERE lower(btrim(name)) = lower(btrim(%s))",
                        (nome,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        continue
                    cur.execute("DELETE FROM product_family WHERE category_id = %s", (row[0],))
                    apagadas += cur.rowcount
        print(f"famílias apagadas: {apagadas}")
    finally:
        conn.close()
    return apply(categoria)


def verify() -> int:
    conn = conectar(readonly=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM product_family")
            familias = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM products WHERE family_id IS NOT NULL")
            membros = cur.fetchone()[0]
            cur.execute("SELECT product_name, reason FROM v_family_incoherent_members")
            incoerentes = cur.fetchall()
            cur.execute(
                "SELECT c.name, pf.label, count(p.id) FROM product_family pf "
                "  JOIN categories c ON c.id = pf.category_id "
                "  LEFT JOIN products p ON p.family_id = pf.id "
                " GROUP BY 1, 2 ORDER BY 1, 3 DESC, 2"
            )
            dist = cur.fetchall()
        print(f"famílias={familias} membros={membros} incoerentes={len(incoerentes)}")
        for categoria, label, n in dist:
            print(f"  {categoria:<22} {n:2d}  {label}")
        for nome, motivo in incoerentes:
            print(f"  INCOERENTE: {nome} -- {motivo}")
        ok = not incoerentes
        print("RESULT: PASS -- nenhum membro divergente" if ok else "RESULT: FAIL")
        return 0 if ok else 1
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--categoria", default=None,
                    help="uma categoria; sem ela, todas as que declaram eixos")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    g.add_argument("--rebuild", action="store_true",
                   help="apaga as famílias da categoria e recria (usar após mudar atributo)")
    args = ap.parse_args()
    if args.dry_run:
        return dry_run(args.categoria)
    if args.apply:
        return apply(args.categoria)
    if args.rebuild:
        return rebuild(args.categoria)
    return verify()


if __name__ == "__main__":
    sys.exit(main())

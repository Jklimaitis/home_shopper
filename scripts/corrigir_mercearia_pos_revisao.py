#!/usr/bin/env python3
"""Ajustes de catálogo decididos por Jonas na revisão de Mercearia (2026-11-30).

Cada linha abaixo é uma decisão dele, não uma inferência do script:

  * `nozes mariposa` -- marca dentro do tipo: `noz mariposa` -> `noz`;
  * os 3 Nissin -- macarrão instantâneo não é macarrão seco: `macarrao` ->
    `macarrao instantaneo` (as variantes de sabor continuam separando);
  * `feijao kicaldo car.org` -- variante `carioca` **e** `organico`, porque os
    dois atributos distinguem o item;
  * `gelatina` -- `diet morango` é a variante (diet + sabor), decisão dele;
  * espátula -- tipo `espatula` em Utilidades domésticas;
  * `molho heinz` é **ketchup** e `mol to fugini` é **molho de tomate**: nome e
    tipo corrigidos juntos (era o que segurava a família "Molho tradicional");
  * `chiksupre300gr` -- frango empanado vai para **Carnes**, com species/cut/
    seasoning.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import os
import sys

import psycopg2

# nome atual -> {"nome": novo nome?, "categoria": nova categoria?, "eixos": {...}}
AJUSTES = {
    "nozes mariposa l kg": {"eixos": {"product_type": "noz", "variant": ""}},
    "mac nissin mon 85g t": {"eixos": {"product_type": "macarrao instantaneo"}},
    "mac nissin lam 85g g": {"eixos": {"product_type": "macarrao instantaneo"}},
    "mac nissin cup 69g g": {"eixos": {"product_type": "macarrao instantaneo"}},
    "feijao kicaldo car.org.500g": {"eixos": {"product_type": "feijao",
                                             "variant": "carioca organico"}},
    "gelat oetker d 12g a": {"eixos": {"product_type": "gelatina",
                                       "variant": "diet morango"}},
    "l.seki espatula b un": {"eixos": {"product_type": "espatula"}},
    "molho heinz 240g tra": {"nome": "ketchup heinz 240g",
                             "eixos": {"product_type": "ketchup", "variant": "tradicional"}},
    "mol to fugini 300g t": {"nome": "molho de tomate fugini 300g",
                             "eixos": {"product_type": "molho de tomate",
                                       "variant": "tradicional"}},
    "chiksupre300gr": {
        "nome": "chicken supreme seara 300g",
        "categoria": "Carnes",
        "eixos": {"species": "frango", "cut": "peito", "seasoning": "empanado"},
    },
}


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


def resolver(conn) -> tuple[list[dict], list[str]]:
    """Confere cada ajuste contra o banco: produto existe? eixo é declarado?"""
    plano, erros = [], []
    with conn.cursor() as cur:
        for nome_atual, ajuste in AJUSTES.items():
            # O produto pode já ter sido renomeado numa execução anterior: a
            # busca aceita o nome atual e o novo, então o script é reexecutável.
            cur.execute(
                "SELECT p.id, p.category_id, c.name FROM products p "
                "  LEFT JOIN categories c ON c.id = p.category_id "
                " WHERE p.name IN (%s, %s)",
                (nome_atual, ajuste.get("nome") or nome_atual),
            )
            row = cur.fetchone()
            if row is None:
                erros.append(f"produto inexistente: {nome_atual}")
                continue
            pid, categoria_id, categoria_atual = row
            destino_categoria = ajuste.get("categoria") or categoria_atual
            cur.execute(
                "SELECT id FROM categories WHERE lower(btrim(name)) = lower(btrim(%s))",
                (destino_categoria,),
            )
            cat = cur.fetchone()
            if cat is None:
                erros.append(f"categoria inexistente: {destino_categoria}")
                continue
            for eixo in ajuste["eixos"]:
                cur.execute(
                    "SELECT 1 FROM category_attributes WHERE category_id = %s AND attribute = %s",
                    (cat[0], eixo),
                )
                if cur.fetchone() is None:
                    erros.append(f"eixo {eixo} não declarado em {destino_categoria} "
                                 f"(produto {nome_atual})")
            plano.append({"id": str(pid), "nome_atual": nome_atual,
                          "categoria_id": str(cat[0]), "categoria": destino_categoria,
                          **ajuste})
    return plano, erros


def aplicar(conn, plano: list[dict], *, escrever: bool) -> dict:
    resumo = {"renomeados": 0, "movidos": 0, "valores": 0, "limpos": 0}
    with conn.cursor() as cur:
        for item in plano:
            if escrever and item.get("nome") and item["nome"] != item["nome_atual"]:
                cur.execute("UPDATE products SET name = %s, updated_at = now() WHERE id = %s",
                            (item["nome"], item["id"]))
            if escrever and item["categoria_id"]:
                cur.execute(
                    "UPDATE products SET category_id = %s, updated_at = now() "
                    " WHERE id = %s AND category_id IS DISTINCT FROM %s",
                    (item["categoria_id"], item["id"], item["categoria_id"]),
                )
                resumo["movidos"] += cur.rowcount
            for eixo, valor in item["eixos"].items():
                if escrever:
                    if valor == "":
                        cur.execute(
                            "DELETE FROM product_attributes WHERE product_id = %s AND attribute = %s",
                            (item["id"], eixo),
                        )
                        resumo["limpos"] += 1
                        continue
                    cur.execute(
                        "INSERT INTO product_attributes (product_id, category_id, attribute, value_text) "
                        "SELECT p.id, p.category_id, %s, %s FROM products p WHERE p.id = %s "
                        "ON CONFLICT (product_id, attribute) DO UPDATE SET "
                        "value_text = EXCLUDED.value_text, value_boolean = NULL, updated_at = now()",
                        (eixo, valor, item["id"]),
                    )
                resumo["valores"] += 1
    return resumo


def dry_run() -> int:
    conn = conectar(readonly=True)
    try:
        plano, erros = resolver(conn)
        for item in plano:
            mudancas = []
            if item.get("nome"):
                mudancas.append(f"nome -> {item['nome']!r}")
            if item.get("categoria"):
                mudancas.append(f"categoria -> {item['categoria']}")
            mudancas += [f"{k}={v!r}" for k, v in item["eixos"].items()]
            print(f"{item['nome_atual']}: " + ", ".join(mudancas))
        if erros:
            print("\nERROS:")
            for e in erros:
                print(f"  - {e}")
            return 1
        print(f"\n{len(plano)} produtos, {sum(len(i['eixos']) for i in plano)} valores")
        print("RESULT: PASS -- plano coerente (dry-run, nada escrito)")
        return 0
    finally:
        conn.close()


def apply() -> int:
    conn = conectar()
    try:
        plano, erros = resolver(conn)
        if erros:
            print("recusado: o plano tem erro e nada foi escrito")
            for e in erros:
                print(f"  - {e}")
            return 1
        with conn:
            resumo = aplicar(conn, plano, escrever=True)
        print(f"aplicado: {resumo['valores']} valores, {resumo['limpos']} removidos, "
              f"categorias trocadas: {resumo['movidos']}")
        return 0
    finally:
        conn.close()


def verify() -> int:
    conn = conectar(readonly=True)
    try:
        plano, _ = resolver(conn)
        erros = []
        with conn.cursor() as cur:
            for item in plano:
                for eixo, valor in item["eixos"].items():
                    cur.execute(
                        "SELECT coalesce(value_text, value_boolean::text) FROM product_attributes "
                        " WHERE product_id = %s AND attribute = %s",
                        (item["id"], eixo),
                    )
                    row = cur.fetchone()
                    atual = row[0] if row else ""
                    if atual != valor:
                        erros.append(f"{item['nome_atual']} {eixo}: esperado {valor!r} "
                                     f"atual {atual!r}")
                if item.get("categoria"):
                    cur.execute(
                        "SELECT c.name FROM products p JOIN categories c ON c.id = p.category_id "
                        " WHERE p.id = %s", (item["id"],))
                    if cur.fetchone()[0] != item["categoria"]:
                        erros.append(f"{item['nome_atual']}: categoria não aplicada")
        print(f"conferidos: {len(plano)} produtos | divergências: {len(erros)}")
        for e in erros:
            print(f"  - {e}")
        print("RESULT: PASS -- banco igual às decisões" if not erros else "RESULT: FAIL")
        return 0 if not erros else 1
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

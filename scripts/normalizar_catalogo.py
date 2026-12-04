#!/usr/bin/env python3
"""Normaliza nome e marca do catálogo pela regra única: minúscula.

Por que existe: a curadoria passou a gravar minúsculo (2026-12-04), mas o
catálogo anterior tem "Valda", "GAROTO", "Leite Integral". Com duas grafias, a
mesma marca vira duas — exatamente o que a normalização queria evitar. Este
script aplica a regra ao que já existe, uma vez.

O que faz:
  * `products.brand` → minúscula, espaço simples (NULL continua NULL);
  * `products.name`  → minúscula, espaço simples e espaço antes da unidade
    (`500G` → `500 g`), com a mesma função que a curadoria usa;
  * coerência de marca preservada: `brand_status = 'com_marca'` só com marca.

O que NÃO faz: não funde produto, não mexe em apresentação, preço, família nem
linha de nota. Nome/marca são texto; o vínculo continua o mesmo id.

Modos: --dry-run (padrão) | --apply | --verify
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

import psycopg2  # noqa: E402

from services.catalog_curation import (  # noqa: E402
    _minusculo, normalize_brand, normalize_name,
)

ADMIN_ID = "00000000-0000-0000-0000-000000000001"


def conectar(readonly: bool = False):
    env = dict(
        line.strip().split("=", 1)
        for line in open(os.path.expanduser("~/projects/home_shopper/.env"))
        if "=" in line and not line.strip().startswith("#")
    )
    conn = psycopg2.connect(host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"),
                            dbname="home_shopper", user="home_shopper",
                            password=env["DB_PASSWORD"].strip('"'))
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def coletar(conn) -> tuple[list[dict], list[dict], list[dict]]:
    marcas, nomes, eixos = [], [], []
    with conn.cursor() as cur:
        cur.execute("SELECT id::text, name, brand FROM products ORDER BY name")
        for pid, nome, marca in cur.fetchall():
            nova_marca = normalize_brand(marca)
            novo_nome = normalize_name(nome)
            if nova_marca != marca:
                marcas.append({"id": pid, "antes": marca, "depois": nova_marca})
            if novo_nome != nome:
                nomes.append({"id": pid, "antes": nome, "depois": novo_nome})
        cur.execute("SELECT id::text, product_id::text, attribute, value_text "
                    "  FROM product_attributes WHERE value_text IS NOT NULL")
        for aid, pid, atributo, valor in cur.fetchall():
            novo_valor = _minusculo(valor)
            if novo_valor != valor:
                eixos.append({"id": aid, "produto": pid, "eixo": atributo,
                              "antes": valor, "depois": novo_valor})
    return marcas, nomes, eixos


def relatorio(marcas: list[dict], nomes: list[dict], eixos: list[dict]) -> None:
    def exemplo(linhas, campo):
        vistos = {}
        for linha in linhas:
            vistos.setdefault((linha["antes"], linha["depois"]), 0)
            vistos[(linha["antes"], linha["depois"])] += 1
        for (antes, depois), quantos in sorted(vistos.items())[:12]:
            print(f"    {antes!r} -> {depois!r}  ({quantos} produto(s))")

    print(f"marcas a normalizar: {len(marcas)}")
    exemplo(marcas, "brand")
    print(f"nomes a normalizar:  {len(nomes)}")
    exemplo(nomes, "name")
    print(f"valores de eixo:     {len(eixos)}")
    for linha in eixos[:12]:
        print(f"    {linha['eixo']}: {linha['antes']!r} -> {linha['depois']!r}")


def aplicar(conn) -> int:
    marcas, nomes, eixos = coletar(conn)
    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true)", (ADMIN_ID,))
            for linha in marcas:
                cur.execute(
                    "UPDATE products SET brand = %s, brand_status = %s WHERE id = %s",
                    (linha["depois"],
                     "com_marca" if linha["depois"] else None,
                     linha["id"]),
                )
            for linha in nomes:
                cur.execute("UPDATE products SET name = %s WHERE id = %s",
                            (linha["depois"], linha["id"]))
            for linha in eixos:
                cur.execute("UPDATE product_attributes SET value_text = %s WHERE id = %s",
                            (linha["depois"], linha["id"]))
    print(f"aplicado: {len(marcas)} marca(s), {len(nomes)} nome(s) e {len(eixos)} eixo(s)")
    return 0


def verificar(conn) -> int:
    marcas, nomes, eixos = coletar(conn)
    print(f"ainda fora da regra: marcas {len(marcas)} | nomes {len(nomes)} | eixos {len(eixos)}")
    for linha in marcas[:5]:
        print(f"  marca: {linha['antes']!r} -> {linha['depois']!r}")
    for linha in nomes[:5]:
        print(f"  nome:  {linha['antes']!r} -> {linha['depois']!r}")
    ok = not marcas and not nomes and not eixos
    print("RESULT: PASS" if ok else "RESULT: FAIL")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    conn = conectar(readonly=not args.apply)
    try:
        if args.apply:
            return aplicar(conn)
        if args.verify:
            return verificar(conn)
        marcas, nomes, eixos = coletar(conn)
        relatorio(marcas, nomes, eixos)
        print("\n(dry-run: nada foi escrito)")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

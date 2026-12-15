#!/usr/bin/env python3
"""Peças comuns aos scripts de lote do catálogo.

O script de lote nasce de um molde só: escolher um modo entre `--dry-run`,
`--apply` e `--verify`, e receber a conexão com o banco (somente leitura quando o
modo é de leitura). Esse molde estava copiado em 15 scripts — o mesmo `conectar`
em 10, o mesmo `main` em 13, o mesmo `limpar` em 3 — e uma cópia que divergisse
deixaria um script gravando sem readonly ou aceitando dois modos ao mesmo tempo.

O que mora aqui:
  * `conectar(readonly=False)` — a única forma de abrir a conexão dos scripts
    (`.env` do projeto, `DB_SOCKET_DIR` opcional, `readonly` para modo de leitura);
  * `executar_modos(doc, dry_run, apply, verify)` — o `main` que aceita
    exatamente um dos três modos e devolve o inteiro do modo (o `sys.exit` é do
    chamador), usado por 11 scripts;
  * `executar_comandos(dry_run, apply, verify)` — o mesmo despacho sem
    descrição nem valor de retorno, o dos scripts `carregar_conteudo` e
    `corrigir_base_unit` (mantido porque é o comportamento deles: `main()`
    não é usado como código de saída);
  * `limpar(texto)` — caixa baixa, sem acento, `_` vira espaço, espaços
    colapsados; é a normalização de `product_type`/`variant` de 3 carregadores.

Não é framework: não esconde decisão de negócio. Quem precisa de outro modo ou
de outra conexão continua com o próprio `main`/`conectar` no script.
"""
from __future__ import annotations

import argparse
import os
import unicodedata

import psycopg2


def conectar(readonly: bool = False):
    with open(os.path.expanduser("~/projects/home_shopper/.env")) as fh:
        env = dict(
            line.strip().split("=", 1)
            for line in fh
            if "=" in line and not line.strip().startswith("#")
        )
    conn = psycopg2.connect(host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), dbname="home_shopper",
                            user="home_shopper", password=env["DB_PASSWORD"].strip('"'))
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def limpar(texto: str) -> str:
    t = (texto or "").strip().replace("_", " ")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.lower().split())


def executar_modos(doc, dry_run, apply, verify) -> int:
    """Um modo obrigatório entre --dry-run, --apply e --verify; devolve o rc."""
    ap = argparse.ArgumentParser(description=doc)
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


def executar_comandos(dry_run, apply, verify) -> None:
    """Despacho dos scripts cujo `main` não é código de saída (legado)."""
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    if a.dry_run:
        dry_run()
    elif a.apply:
        apply()
    elif a.verify:
        verify()

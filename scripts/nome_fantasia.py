#!/usr/bin/env python3
"""Nome fantasia da loja: o nome que a pessoa usa, não o da Receita.

A nota fiscal traz a razão social ("ARMAZEM BRASIL COM ALIMENTOS LTDA"); o nome
do dia a dia é a fantasia ("Sacolão"). A tela mostra a fantasia quando existe e
cai na razão social quando não — `COALESCE(trade_name, name)`, no `db/035`.

Modos:
  --list                    todas as lojas: CNPJ, razão social, fantasia, notas
  --set CNPJ NOME           grava a fantasia (recusa nome vazio)
  --clear CNPJ              volta a usar a razão social
  --verify                  confere que nenhuma fantasia ficou em branco

Cada escrita deixa rastro em `audit_log` (razão social → fantasia): renomear a
loja muda o que aparece em todo histórico de preço, então tem de ser auditável.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import psycopg2
import psycopg2.extras

ENV = os.path.expanduser("~/projects/home_shopper/.env")
ATOR = "00000000-0000-0000-0000-000000000001"


def conectar():
    # Nos testes o alvo é o banco descartável (HS_DB_DSN); em produção, o
    # socket local do servidor com a senha do `.env`.
    dsn = os.environ.get("HS_DB_DSN")
    if dsn:
        conn = psycopg2.connect(dsn, cursor_factory=psycopg2.extras.RealDictCursor)
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, false)", (ATOR,))
        conn.commit()
        return conn
    env = dict(
        line.strip().split("=", 1)
        for line in open(ENV)
        if "=" in line and not line.strip().startswith("#")
    )
    return psycopg2.connect(
        host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), dbname="home_shopper", user="home_shopper",
        password=env["DB_PASSWORD"].strip('"'),
        cursor_factory=psycopg2.extras.RealDictCursor,
    )


def listar(conn) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT s.cnpj, s.name AS razao_social, s.trade_name AS fantasia,
                   (SELECT count(*) FROM purchase_notes pn WHERE pn.store_id = s.id)
                 + (SELECT count(*) FROM staging_receipts sr WHERE sr.store_id = s.id)
                   AS notas
              FROM stores s
             ORDER BY coalesce(s.trade_name, s.name)
            """
        )
        rows = cur.fetchall()
    largura = max((len(r["razao_social"]) for r in rows), default=20)
    for r in rows:
        fantasia = r["fantasia"] or "—"
        print(f"{r['cnpj']}  {r['razao_social']:<{largura}}  {fantasia:<20} {r['notas']:>3} nota(s)")
    print(f"\n{len(rows)} loja(s) | com fantasia: {sum(1 for r in rows if r['fantasia'])}")
    return 0


def definir(conn, cnpj: str, nome: str | None) -> int:
    if nome is not None and not nome.strip():
        print("recusado: nome fantasia vazio (use --clear para voltar à razão social)")
        return 2
    # Normaliza UMA vez: o banco, o rastro de auditoria e a mensagem final têm
    # de dizer a mesma coisa. Antes o UPDATE gravava `nome.strip()` e o
    # `audit_log` guardava o valor cru — com "  Sacolão  " o rastro mentia.
    fantasia = nome.strip() if nome else None
    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, name, trade_name FROM stores WHERE cnpj = %s FOR UPDATE", (cnpj,))
            loja = cur.fetchone()
            if loja is None:
                print(f"recusado: nenhuma loja com CNPJ {cnpj}")
                return 2
            cur.execute("UPDATE stores SET trade_name = %s WHERE id = %s",
                        (fantasia, loja["id"]))
            cur.execute(
                "INSERT INTO audit_log (user_id, table_name, operation, record_id, "
                "  before_data, after_data) "
                "VALUES (%s, 'stores', 'UPDATE', %s, %s::jsonb, %s::jsonb)",
                (ATOR, str(loja["id"]),
                 json.dumps({"trade_name": loja["trade_name"]}, ensure_ascii=False),
                 json.dumps({"trade_name": fantasia}, ensure_ascii=False)),
            )
    print(f"{loja['name']}: fantasia = {fantasia or '(razão social)'}")
    return 0


def verificar(conn) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM stores WHERE trade_name IS NOT NULL AND btrim(trade_name) = ''")
        vazias = cur.fetchone()["n"]
        cur.execute("SELECT count(*) AS n FROM stores")
        total = cur.fetchone()["n"]
    print(f"lojas: {total} | fantasias em branco: {vazias}")
    if vazias:
        print("RESULT: FAIL")
        return 1
    print("RESULT: PASS -- nenhuma fantasia em branco")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true")
    g.add_argument("--set", nargs=2, metavar=("CNPJ", "NOME"))
    g.add_argument("--clear", metavar="CNPJ")
    g.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    conn = conectar()
    try:
        if args.list:
            return listar(conn)
        if args.set:
            return definir(conn, args.set[0], args.set[1])
        if args.clear:
            return definir(conn, args.clear, None)
        return verificar(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

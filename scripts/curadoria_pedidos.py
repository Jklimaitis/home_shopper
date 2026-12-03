#!/usr/bin/env python3
"""Curadoria dos pedidos de catálogo abertos: cria o produto e religa a linha.

Fonte: `~/.local/share/home_shopper/catalogo/curadoria-pedidos-2026-12-01.json`
(proposta revisada). Cada entrada casa por **prefixo do nome do cupom** com um
`catalog_write_requests` OPEN.

O que faz por item, numa transação:
  1. cria o product (nome, marca, categoria, unidade-base);
  2. cria a presentation (venda, conteúdo, fator, multipack);
  3. grava os eixos da categoria (texto ou booleano);
  4. fecha o pedido como APPROVED, com a nota "criado no catalogo";
  5. **religa a linha**: `NO_MATCH` volta a `PENDING` e recebe `CONFIRMED` com o
     par novo — o preço daquela compra passa a existir.

O que NÃO faz: não apaga produto, não mexe em pedido de outro tipo, não decide
por conta própria nenhum campo que não esteja no JSON.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import uuid

import psycopg2
import psycopg2.extras

# `python scripts/...` não põe a raiz do repositório no sys.path: sem isto o
# import de `services` falha (mesmo defeito já corrigido nos scripts de SMTP).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.consolidation import apply_review_decision, reopen_review_line  # noqa: E402

JSON = os.path.expanduser("~/.local/share/home_shopper/catalogo/curadoria-pedidos-2026-12-01.json")


def catalogo_admin() -> str:
    """Ator administrativo que assina o aprendizado.

    Desde o P3 o aprendizado de descricao e global e exige admin do catalogo;
    um UUID sintetico faria a religacao acontecer sem ensinar nada, em
    silencio. Entao o ator vem da mesma allowlist da API, do .env do servidor.
    """
    env = dict(
        line.strip().split("=", 1)
        for line in open(os.path.expanduser("~/projects/home_shopper/.env"))
        if "=" in line and not line.strip().startswith("#")
    )
    bruto = env.get("CATALOG_ADMIN_USER_IDS", "").strip()
    primeiro = bruto.split(",")[0].strip().strip('"').strip("'")
    if not primeiro:
        raise SystemExit(
            "CATALOG_ADMIN_USER_IDS vazio no .env: a curadoria religa linhas mas nao "
            "tem admin para assinar o aprendizado. Configure o UUID e repita."
        )
    try:
        return str(uuid.UUID(primeiro))
    except ValueError:
        raise SystemExit("CATALOG_ADMIN_USER_IDS invalido no .env: esperado UUID") from None


def conectar(readonly: bool = False):
    env = dict(
        line.strip().split("=", 1)
        for line in open(os.path.expanduser("~/projects/home_shopper/.env"))
        if "=" in line and not line.strip().startswith("#")
    )
    conn = psycopg2.connect(host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), dbname="home_shopper",
                            user="home_shopper", password=env["DB_PASSWORD"].strip('"'),
                            cursor_factory=psycopg2.extras.RealDictCursor)
    if readonly:
        conn.set_session(readonly=True, autocommit=True)
    return conn


def ler_proposta() -> list[dict]:
    with open(JSON, encoding="utf-8") as fh:
        return json.load(fh)["itens"]


def diagnosticar(conn, itens: list[dict]) -> tuple[list[dict], list[str]]:
    """Confere cada item contra o banco antes de qualquer escrita."""
    plano, erros = [], []
    with conn.cursor() as cur:
        for item in itens:
            ap = item["apresentacao"]
            cur.execute("SELECT id FROM categories WHERE lower(btrim(name)) = lower(btrim(%s))",
                        (item["categoria"],))
            cat = cur.fetchone()
            if cat is None:
                erros.append(f"{item['chave']}: categoria inexistente ({item['categoria']})")
                continue
            for eixo in item["eixos"]:
                cur.execute("SELECT 1 FROM category_attributes WHERE category_id = %s AND attribute = %s",
                            (cat["id"], eixo))
                if cur.fetchone() is None:
                    erros.append(f"{item['chave']}: eixo '{eixo}' não declarado em {item['categoria']}")
            cur.execute("SELECT 1 FROM products WHERE name = %s AND brand IS NOT DISTINCT FROM %s",
                        (item["nome"], item["marca"]))
            if cur.fetchone() is not None:
                erros.append(f"{item['chave']}: produto já existe ({item['nome']})")
            if ap["content_kind"] == "FIXED" and ap["content_quantity"] is None:
                erros.append(f"{item['chave']}: FIXED sem content_quantity")
            if ap.get("multipack_quantity") and ap["multipack_quantity"] <= 1:
                erros.append(f"{item['chave']}: multipack_quantity deve ser > 1")
            pedidos = []
            for prefixo in item["casa"]:
                cur.execute(
                    "SELECT id, payload->>'name' AS nome FROM catalog_write_requests "
                    " WHERE kind='PRODUCT' AND status='OPEN' AND payload->>'name' ILIKE %s",
                    (prefixo + "%",),
                )
                achados = cur.fetchall()
                if not achados:
                    erros.append(f"{item['chave']}: nenhum pedido OPEN casa com {prefixo!r}")
                pedidos.extend(achados)
            plano.append({"item": item, "categoria_id": str(cat["id"]),
                          "pedidos": [{"id": str(p["id"]), "nome": p["nome"]} for p in pedidos]})
    cobertos = sum(len(p["pedidos"]) for p in plano)
    abertos = conn.cursor()
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM catalog_write_requests WHERE kind='PRODUCT' AND status='OPEN'")
        total_abertos = cur.fetchone()["n"]
    if cobertos != total_abertos:
        erros.append(f"cobertura: {cobertos} pedidos cobertos de {total_abertos} abertos — "
                     "a proposta não cobre todos; ajustar o JSON antes de aplicar")
    return plano, erros


def criar(conn, plano: list[dict], religar_consolidadas: bool = False) -> dict:
    """Cria produtos/apresentações, fecha pedidos e religa as linhas."""
    resumo = {"produtos": 0, "pedidos": 0, "religadas": 0, "consolidadas": 0,
              "puladas": [], "falhas": []}
    with conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true)", (catalogo_admin(),))
            for entrada in plano:
                item = entrada["item"]
                ap = item["apresentacao"]
                base_unit = "G" if ap["sale_unit"] == "KG" else "UN"
                produto = str(uuid.uuid4())
                apresentacao = str(uuid.uuid4())
                cur.execute(
                    # `db/039`: marca exige status e origem; a curadoria informa
                    # a marca, então a procedência é "informado".
                    "INSERT INTO products (id, name, brand, brand_status, brand_origem, "
                    "                      category_id, base_unit, store_made) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (produto, item["nome"], item["marca"],
                     "com_marca" if item.get("marca") else None,
                     "informado" if item.get("marca") else None,
                     entrada["categoria_id"], base_unit,
                     bool(item.get("store_made", False))),
                )
                cur.execute(
                    "INSERT INTO presentations (id, product_id, factor_base, content_kind, "
                    "  content_quantity, content_unit, container_type, multipack_quantity, "
                    "  sale_unit_recognized) "
                    "VALUES (%s, %s, %s, %s, %s, %s, NULL, %s, %s)",
                    (apresentacao, produto, ap["factor_base"], ap["content_kind"],
                     ap["content_quantity"], ap["content_unit"],
                     ap.get("multipack_quantity"), ap["sale_unit"]),
                )
                for eixo, valor in item["eixos"].items():
                    if str(valor).lower() in ("true", "false"):
                        cur.execute(
                            "INSERT INTO product_attributes "
                            "(product_id, category_id, attribute, value_boolean) VALUES (%s,%s,%s,%s)",
                            (produto, entrada["categoria_id"], eixo, str(valor).lower() == "true"),
                        )
                    else:
                        cur.execute(
                            "INSERT INTO product_attributes "
                            "(product_id, category_id, attribute, value_text) VALUES (%s,%s,%s,%s)",
                            (produto, entrada["categoria_id"], eixo, valor),
                        )
                resumo["produtos"] += 1

                for pedido in entrada["pedidos"]:
                    cur.execute(
                        "UPDATE catalog_write_requests SET status='APPROVED', reviewed_by=%s, "
                        "       decided_at=now(), review_note=%s "
                        " WHERE id = %s AND status = 'OPEN'",
                        (catalogo_admin(), f"criado no catalogo como {item['nome']} (curadoria 2026-12-01)",
                         pedido["id"]),
                    )
                    resumo["pedidos"] += 1
                    # a linha que originou o pedido volta a PENDING e é vinculada
                    cur.execute(
                        "SELECT sl.id, sl.receipt_id, sl.review_state, sr.status AS receipt_status "
                        "  FROM staging_lines sl "
                        "  JOIN catalog_write_requests r ON r.payload->>'staging_line_id' = sl.id::text "
                        "  JOIN staging_receipts sr ON sr.id = sl.receipt_id "
                        " WHERE r.id = %s",
                        (pedido["id"],),
                    )
                    linha = cur.fetchone()
                    if linha is None:
                        continue
                    # Nota já consolidada: a linha não volta a ser decidida sem uma
                    # ação explícita — é o invariante que impede duas verdades para
                    # o mesmo item. Sem a permissão, o produto é criado e a linha
                    # fica como está.
                    if linha["receipt_status"] not in ("PENDING", "IN_REVIEW"):
                        if not religar_consolidadas:
                            resumo["puladas"].append(
                                f"{pedido['nome']}: nota {linha['receipt_status']} — produto criado, linha não religada"
                            )
                            continue
                        resumo["consolidadas"] += 1
                    try:
                        if linha["review_state"] == "NO_MATCH":
                            reopen_review_line(conn, str(linha["id"]), actor_user_id=catalogo_admin())
                        apply_review_decision(conn, str(linha["id"]), "CONFIRMED",
                                              product_id=produto, presentation_id=apresentacao,
                                              actor_user_id=catalogo_admin())
                        resumo["religadas"] += 1
                    except ValueError as exc:
                        resumo["falhas"].append(f"{pedido['nome']}: {exc}")
    return resumo


def dry_run() -> int:
    conn = conectar(readonly=True)
    try:
        itens = ler_proposta()
        plano, erros = diagnosticar(conn, itens)
        print(f"itens na proposta: {len(itens)} | pedidos cobertos: "
              f"{sum(len(p['pedidos']) for p in plano)}")
        for p in plano:
            i = p["item"]
            print(f"  {i['nome']:<46} {i['categoria']:<18} "
                  f"{i['apresentacao']['content_quantity'] or 'peso'} "
                  f"{i['apresentacao']['content_unit'] or i['apresentacao']['sale_unit']}"
                  f" | pedidos={len(p['pedidos'])}")
        if erros:
            print("\nERROS:")
            for e in erros:
                print(f"  - {e}")
            return 1
        print("\nRESULT: PASS -- proposta coerente (dry-run, nada escrito)")
        return 0
    finally:
        conn.close()


def apply(religar_consolidadas: bool = False) -> int:
    conn = conectar()
    try:
        itens = ler_proposta()
        plano, erros = diagnosticar(conn, itens)
        if erros:
            print("recusado: a proposta tem erro e nada foi escrito")
            for e in erros:
                print(f"  - {e}")
            return 1
        resumo = criar(conn, plano, religar_consolidadas)
        print(f"produtos: {resumo['produtos']} | pedidos fechados: {resumo['pedidos']} | "
              f"linhas religadas: {resumo['religadas']} | em nota consolidada: {resumo['consolidadas']}")
        for p in resumo["puladas"]:
            print(f"  NAO RELIGADA: {p}")
        for f in resumo["falhas"]:
            print(f"  FALHA: {f}")
        return 0 if not resumo["falhas"] else 1
    finally:
        conn.close()


def verify() -> int:
    conn = conectar(readonly=True)
    try:
        itens = ler_proposta()
        falhas = []
        with conn.cursor() as cur:
            for item in itens:
                cur.execute(
                    "SELECT p.id, c.name, "
                    "  (SELECT count(*) FROM presentations pr WHERE pr.product_id=p.id) apre, "
                    "  (SELECT count(*) FROM product_attributes pa WHERE pa.product_id=p.id) eixos "
                    "  FROM products p JOIN categories c ON c.id=p.category_id "
                    " WHERE p.name = %s AND p.merged_into IS NULL",
                    (item["nome"],),
                )
                row = cur.fetchone()
                if row is None:
                    falhas.append(f"{item['nome']}: não existe")
                    continue
                if row["name"] != item["categoria"]:
                    falhas.append(f"{item['nome']}: categoria {row['name']} ≠ {item['categoria']}")
                if row["apre"] < 1:
                    falhas.append(f"{item['nome']}: sem apresentação")
                if row["eixos"] < len(item["eixos"]):
                    falhas.append(f"{item['nome']}: {row['eixos']} eixos de {len(item['eixos'])}")
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) AS n FROM catalog_write_requests "
                        " WHERE kind='PRODUCT' AND status='OPEN'")
            abertos = cur.fetchone()["n"]
        print(f"produtos conferidos: {len(itens)} | pedidos ainda abertos: {abertos}")
        for f in falhas:
            print(f"  - {f}")
        ok = not falhas and abertos == 0
        print("RESULT: PASS -- catalogo criado e nenhum pedido aberto" if ok else "RESULT: FAIL")
        return 0 if ok else 1
    finally:
        conn.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    ap.add_argument("--religar-consolidadas", action="store_true",
                    help="permite religar linha de nota já consolidada (quebra o invariante: só com decisão explícita)")
    args = ap.parse_args()
    if args.dry_run:
        return dry_run()
    if args.apply:
        return apply(args.religar_consolidadas)
    return verify()


if __name__ == "__main__":
    sys.exit(main())

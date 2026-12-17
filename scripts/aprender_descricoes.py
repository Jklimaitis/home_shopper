#!/usr/bin/env python3
"""Ensina ao matcher o que a revisão já decidiu no histórico.

Cada linha `CONFIRMED` com produto é uma frase do cupom que a pessoa apontou para
um produto. Gravar essa frase em `presentation_sources` faz a próxima nota do
mesmo mercado casar sozinha — é o mesmo aprendizado que a revisão passa a fazer
a cada confirmação nova, aplicado ao que já foi decidido antes.

Regras (as mesmas do serviço):
  * escopo da loja (`store_id`), com a unidade de venda como veio;
  * não sobrescreve mapeamento que já existe — se a frase aponta para OUTRA
    apresentação nesta loja, é conflito e fica como está (o matcher trata como
    ambíguo e a pessoa decide);
  * grava `match_source = 'MANUAL'` e `reviewed = TRUE`: a linha veio de decisão
    humana, não de importação;
  * só aprende de confirmação feita por ADMIN DO CATÁLOGO. `presentation_sources`
    é global (vale para toda nota daquela loja, de qualquer titular), então é
    escrita de catálogo. O serviço (`services/consolidation.py`) só aprende
    quando `is_catalog_admin(actor_user_id)`; aqui o ator é o dono do cupom
    (`staging_receipts.user_id`) e as linhas são filtradas aos ids de
    `CATALOG_ADMIN_USER_IDS` (`configured_catalog_admin_ids()`). O script roda
    como dono do banco, sem RLS: sem o filtro, a confirmação de qualquer titular
    viraria memória global. Configuração vazia ou inválida não vira "todo mundo":
    o script recusa (exit 2) nos três modos, antes de conectar.

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import os
import sys

import psycopg2
import psycopg2.extras

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.catalog_access import configured_catalog_admin_ids  # noqa: E402
from services.matcher import normalize_text  # noqa: E402

FILTRO_ADMIN = " AND sr.user_id = ANY(%s::uuid[])"


class ConfiguracaoAdminInvalida(RuntimeError):
    """Sem admin do catálogo configurado não há de quem aprender."""


def ids_admin_catalogo() -> list[str]:
    """Ids de `CATALOG_ADMIN_USER_IDS`, ordenados; recusa vazio ou inválido."""
    try:
        ids = configured_catalog_admin_ids()
    except RuntimeError as exc:
        raise ConfiguracaoAdminInvalida(str(exc)) from None
    if not ids:
        raise ConfiguracaoAdminInvalida(
            "CATALOG_ADMIN_USER_IDS vazio: o aprendizado é escrita global de catálogo "
            "e só vale para confirmação de admin; recuso aprender de todos os titulares"
        )
    return sorted(ids)

SQL_CANDIDATOS = """
    SELECT sl.description_raw, sl.sale_unit, sr.store_id, sl.presentation_id,
           ps.presentation_id AS ja_mapeado
      FROM staging_lines sl
      JOIN staging_receipts sr ON sr.id = sl.receipt_id
      LEFT JOIN presentation_sources ps
             ON ps.store_id = sr.store_id AND ps.description_search = %s
     WHERE sl.review_state = 'CONFIRMED' AND sl.product_id IS NOT NULL
       AND sl.discarded = FALSE AND sl.presentation_id IS NOT NULL
       AND btrim(sl.sale_unit) <> ''
       AND sl.description_raw = %s
"""


def conectar():
    dsn = os.environ.get("HS_DB_DSN")
    if dsn:
        return psycopg2.connect(dsn, cursor_factory=psycopg2.extras.RealDictCursor)
    env = dict(
        line.strip().split("=", 1)
        for line in open(os.path.expanduser("~/projects/home_shopper/.env"))
        if "=" in line and not line.strip().startswith("#")
    )
    return psycopg2.connect(
        host=os.environ.get("DB_SOCKET_DIR", "/home/hermes"), dbname="home_shopper", user="home_shopper",
        password=env["DB_PASSWORD"].strip('"'),
        cursor_factory=psycopg2.extras.RealDictCursor,
    )


def coletar(conn, admin_ids: list[str]) -> tuple[list[dict], list[dict]]:
    """(novos, conflitos) — uma entrada por (loja, frase, unidade).

    Só linhas de cupom de admin do catálogo (`admin_ids`, não vazio).
    """
    if not admin_ids:
        raise ConfiguracaoAdminInvalida("coletar exige ao menos um admin do catálogo")
    with conn.cursor() as cur:
        cur.execute(
            "SELECT sl.description_raw, sl.sale_unit, sr.store_id, sl.presentation_id "
            "  FROM staging_lines sl JOIN staging_receipts sr ON sr.id = sl.receipt_id "
            " WHERE sl.review_state = 'CONFIRMED' AND sl.product_id IS NOT NULL "
            "   AND sl.discarded = FALSE AND sl.presentation_id IS NOT NULL "
            "   AND btrim(sl.sale_unit) <> '' AND btrim(sl.description_raw) <> ''"
            + FILTRO_ADMIN,
            (list(admin_ids),),
        )
        linhas = cur.fetchall()

        vistos: set[tuple[str, str]] = set()
        novos, conflitos = [], []
        for linha in linhas:
            busca = normalize_text(linha["description_raw"])
            if not busca:
                continue
            chave = (str(linha["store_id"]), busca)
            if chave in vistos:
                continue
            vistos.add(chave)
            cur.execute(
                "SELECT presentation_id FROM presentation_sources "
                " WHERE store_id = %s AND description_search = %s",
                (linha["store_id"], busca),
            )
            existente = cur.fetchall()
            if existente:
                if any(str(r["presentation_id"]) != str(linha["presentation_id"]) for r in existente):
                    conflitos.append({**linha, "busca": busca})
                continue
            novos.append({**linha, "busca": busca})
    return novos, conflitos


def aplicar(conn, novos: list[dict]) -> int:
    gravados = 0
    with conn:
        with conn.cursor() as cur:
            for item in novos:
                cur.execute(
                    "INSERT INTO presentation_sources "
                    "  (presentation_id, store_id, sale_unit, description_raw, "
                    "   description_search, match_source, reviewed) "
                    "VALUES (%s, %s, %s, %s, %s, 'MANUAL', TRUE) "
                    "ON CONFLICT ON CONSTRAINT uk_presentation_sources_store_key DO NOTHING",
                    (item["presentation_id"], item["store_id"], item["sale_unit"],
                     item["description_raw"], item["busca"]),
                )
                gravados += cur.rowcount
    return gravados


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    args = ap.parse_args()

    # Antes de conectar: sem admin configurado não há o que ler nem gravar.
    try:
        admin_ids = ids_admin_catalogo()
    except ConfiguracaoAdminInvalida as exc:
        print(f"FALHA: {exc}", file=sys.stderr)
        return 2

    conn = conectar()
    try:
        if args.verify:
            # A normalização é a do Python (`normalize_text`), não um regex de
            # SQL: acento não some igual, e a comparação tem de ser a MESMA que o
            # matcher faz, senão o verificador mente sobre a própria memória.
            # O universo é o mesmo do aprendizado: só confirmação de admin.
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT sl.description_raw, sr.store_id FROM staging_lines sl "
                    "  JOIN staging_receipts sr ON sr.id = sl.receipt_id "
                    " WHERE sl.review_state = 'CONFIRMED' AND sl.product_id IS NOT NULL "
                    "   AND sl.discarded = FALSE AND btrim(sl.description_raw) <> ''"
                    + FILTRO_ADMIN,
                    (admin_ids,),
                )
                confirmadas = cur.fetchall()
                faltando = 0
                for linha in confirmadas:
                    cur.execute(
                        "SELECT 1 FROM presentation_sources "
                        " WHERE store_id = %s AND description_search = %s",
                        (linha["store_id"], normalize_text(linha["description_raw"])),
                    )
                    if cur.fetchone() is None:
                        faltando += 1
            print(f"linhas confirmadas sem mapeamento: {faltando}")
            print("RESULT: PASS" if faltando == 0 else "RESULT: FAIL")
            return 0 if faltando == 0 else 1

        # `coletar` custa uma consulta por loja+frase: só os modos que escrevem
        # (ou que mostram o plano) precisam dele. O `--verify` só lê.
        novos, conflitos = coletar(conn, admin_ids)
        print(f"mapeamentos novos: {len(novos)} | conflitos (não tocados): {len(conflitos)}")
        for c in conflitos:
            print(f"  conflito: {c['description_raw'][:40]!r} -> apresentação {c['presentation_id']}")
        if args.dry_run:
            for n in novos[:10]:
                print(f"  {n['description_raw'][:40]:<40} -> {str(n['presentation_id'])[:8]}")
            print("(dry-run: nada escrito)")
            return 0
        gravados = aplicar(conn, novos)
        print(f"gravados: {gravados}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())

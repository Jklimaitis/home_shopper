#!/usr/bin/env python3
"""Carga dos atributos de Mercearia revisados por Jonas (2026-11-30).

Fonte: planilha revisada à mão (`revisao-jonas-limpeza.csv`, separador vírgula
porque veio do Excel). O script lê o que ele decidiu, normaliza e grava.

Normalizações declaradas (todas idempotentes e sem inventar conteúdo):
  * `product_type`/`variant`: minúsculo, sem acento, `_` vira espaço, espaços
    colapsados. É o mesmo texto em qualquer planilha futura.
  * variante igual ao tipo é descartada (`biscoito`/`biscoito` não distingue).
  * grafias corrigidas, com o motivo no relatório:
      - `fraldinha` -> `fradinho` (feijão fradinho; fraldinha é corte de carne)
      - `amendoin`  -> `amendoim`
  * linhas em que o produto muda de categoria saem da carga de Mercearia e são
    tratadas na categoria nova (Pratos prontos / Utilidades domésticas).

Modos: --dry-run | --apply | --verify
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import unicodedata

import psycopg2

CSV = os.path.expanduser("~/.local/share/home_shopper/catalogo/revisao-jonas-limpeza.csv")

# Nenhuma mudança de categoria em Limpeza.
MUDANCA_CATEGORIA: dict[str, str] = {}

# Normalizações declaradas: o tipo/variante que Jonas escreveu, ajustado para
# não fragmentar família. Cada uma tem motivo.
NORMALIZACOES = {
    # `limpador` sozinho juntaria multiuso e piso; e `limpador piso madeira` é
    # tipo+variante na mesma string.
    "veja pesada 950ml cl": {"produto": "limpador multiuso"},
    "limpador veja m.uso gold emb.econ.750ml": {"produto": "limpador multiuso"},
    "limpador azulim pisos lamin.750ml": {"produto": "limpador de piso",
                                          "variante": "laminado"},
    "destac 750ml madeira": {"produto": "limpador de piso", "variante": "madeira"},
    # sacola biodegradável reutilizável e sacola retornável são a mesma coisa.
    "sacola biopl.reut.cza.": {"produto": "sacola reutilizavel"},
    "sacola biopl.reut.vde.": {"produto": "sacola reutilizavel"},
    "sacola ret b4u 35x40": {"produto": "sacola reutilizavel"},
}

# Correções de grafia declaradas
CORRECOES = {"fraldinha": "fradinho", "amendoin": "amendoim"}

# Linha que NÃO é carregada nesta rodada: categoria em decisão (Carnes).
RETIDAS = {
    "chiksupre300gr": "produto de frango empanado: categoria Carnes aguardando decisão",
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


def limpar(texto: str) -> str:
    t = (texto or "").strip().replace("_", " ")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.lower().split())


def ler_plano() -> tuple[list[dict], list[str], list[str]]:
    plano: list[dict] = []
    notas: list[str] = []
    retidas: list[str] = []
    with open(CSV, encoding="utf-8-sig", newline="") as fh:
        for r in csv.DictReader(fh, delimiter=","):
            nome = (r["nome"] or "").strip()
            # A planilha de Limpeza usa os nomes dos eixos
            # (`product_type`/`variant`), diferente da de Mercearia.
            tipo = limpar(r.get("produto") or r.get("product_type") or "")
            variante = limpar(r.get("variante") or r.get("variant") or "")
            if nome in RETIDAS:
                retidas.append(f"{nome}: {RETIDAS[nome]}")
                continue
            if not tipo:
                if nome in MUDANCA_CATEGORIA:
                    # Sem atributo, mas com casa certa: a categoria muda e o tipo
                    # fica vazio, à espera (não inventamos `espatula`).
                    plano.append({"product_id": r["product_id"].strip(), "nome": nome,
                                  "tipo": "", "variante": "",
                                  "categoria": MUDANCA_CATEGORIA[nome]})
                    notas.append(f"{nome}: movido de categoria sem tipo preenchido")
                    continue
                retidas.append(f"{nome}: sem produto preenchido")
                continue
            corrigida = variante
            for errado, certo in CORRECOES.items():
                corrigida = corrigida.replace(errado, certo)
            if corrigida != variante:
                notas.append(f"{nome}: variante {variante!r} -> {corrigida!r}")
                variante = corrigida
            ajuste = NORMALIZACOES.get(nome)
            if ajuste:
                if ajuste.get("produto") and ajuste["produto"] != tipo:
                    notas.append(f"{nome}: tipo {tipo!r} -> {ajuste['produto']!r}")
                    tipo = ajuste["produto"]
                if ajuste.get("variante") is not None:
                    notas.append(f"{nome}: variante {variante!r} -> {ajuste['variante']!r}")
                    variante = ajuste["variante"]
            if variante == tipo:
                notas.append(f"{nome}: variante repetia o tipo; ficou vazia")
                variante = ""
            plano.append({
                "product_id": r["product_id"].strip(),
                "nome": nome,
                "tipo": tipo,
                "variante": variante,
                "categoria": MUDANCA_CATEGORIA.get(nome),
            })
    return plano, notas, retidas


def aplicar(conn, plano: list[dict], *, escrever: bool) -> dict:
    resumo = {"movidos": 0, "valores": 0, "erros": []}
    with conn.cursor() as cur:
        for item in plano:
            if item["categoria"]:
                cur.execute(
                    "SELECT c.id, c.name FROM categories c "
                    " WHERE lower(btrim(c.name)) = lower(btrim(%s))",
                    (item["categoria"],),
                )
                alvo = cur.fetchone()
                if alvo is None:
                    resumo["erros"].append(f"categoria ausente: {item['categoria']}")
                    continue
                cur.execute(
                    "SELECT category_id FROM products WHERE id = %s", (item["product_id"],)
                )
                atual = cur.fetchone()
                if atual is None:
                    resumo["erros"].append(f"produto inexistente: {item['nome']}")
                    continue
                if str(atual[0]) != str(alvo[0]):
                    resumo["movidos"] += 1
                    if escrever:
                        cur.execute(
                            "UPDATE products SET category_id = %s, updated_at = now() "
                            " WHERE id = %s",
                            (alvo[0], item["product_id"]),
                        )
            if escrever:
                for eixo, valor, coluna in (
                    ("product_type", item["tipo"], "value_text"),
                    ("variant", item["variante"], "value_text"),
                ):
                    if not valor:
                        continue
                    cur.execute(
                        f"INSERT INTO product_attributes "
                        f"(product_id, category_id, attribute, {coluna}) "
                        f"SELECT p.id, p.category_id, %s, %s FROM products p WHERE p.id = %s "
                        f"ON CONFLICT (product_id, attribute) DO UPDATE SET "
                        f"{coluna} = EXCLUDED.{coluna}, updated_at = now()",
                        (eixo, valor, item["product_id"]),
                    )
            for eixo, valor in (("product_type", item["tipo"]), ("variant", item["variante"])):
                if valor:
                    resumo["valores"] += 1
    return resumo


def dry_run() -> int:
    conn = conectar(readonly=True)
    try:
        plano, notas, retidas = ler_plano()
        resumo = aplicar(conn, plano, escrever=False)
        print(f"linhas no plano: {len(plano)} | valores: {resumo['valores']} | "
              f"mudanças de categoria: {resumo['movidos']}")
        print(f"retidas: {len(retidas)}")
        for r in retidas:
            print(f"  - {r}")
        print(f"\ncorreções e normalizações: {len(notas)}")
        for n in notas:
            print(f"  - {n}")
        if resumo["erros"]:
            print("\nERROS:")
            for e in resumo["erros"]:
                print(f"  - {e}")
            return 1
        print("\nRESULT: PASS -- plano coerente (dry-run, nada escrito)")
        return 0
    finally:
        conn.close()


def apply() -> int:
    conn = conectar()
    try:
        plano, _, _ = ler_plano()
        with conn:
            resumo = aplicar(conn, plano, escrever=True)
        print(f"aplicado: {resumo['valores']} valores | categorias trocadas: {resumo['movidos']}")
        for e in resumo["erros"]:
            print(f"  ERRO: {e}")
        return 0 if not resumo["erros"] else 1
    finally:
        conn.close()


def verify() -> int:
    conn = conectar(readonly=True)
    try:
        plano, _, _ = ler_plano()
        esperado: dict[tuple[str, str], str] = {}
        for item in plano:
            if item["tipo"]:
                esperado[(item["product_id"], "product_type")] = item["tipo"]
            if item["variante"]:
                esperado[(item["product_id"], "variant")] = item["variante"]
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pa.product_id::text, pa.attribute, pa.value_text "
                "  FROM product_attributes pa WHERE pa.attribute IN ('product_type','variant')"
            )
            atual = {(pid, attr): valor for pid, attr, valor in cur.fetchall()}
        faltando = [k for k in esperado if k not in atual]
        divergente = [k for k in esperado if k in atual and atual[k] != esperado[k]]
        print(f"plano={len(esperado)} banco={len(atual)} faltando={len(faltando)} "
              f"divergente={len(divergente)}")
        for k in (faltando + divergente)[:5]:
            print(f"  {k}: esperado={esperado[k]!r} atual={atual.get(k)!r}")
        print("RESULT: PASS -- banco igual ao plano revisado" if not faltando and not divergente
              else "RESULT: FAIL")
        return 0 if not faltando and not divergente else 1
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

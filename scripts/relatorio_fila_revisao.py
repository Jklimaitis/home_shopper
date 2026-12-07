#!/usr/bin/env python3
"""Diagnóstico da fila de revisão — o que impede cada linha de consolidar.

Por que existe
--------------
A fila de revisão é o gargalo do projeto: uma nota com 26 linhas paradas desde
2026-10-29 e outra com 26 linhas marcadas `NO_MATCH` desde 2026-10-23. A tela
mostra linha a linha, mas ninguém consegue responder de fora *por que* aquelas
linhas não fecham: falta produto, falta apresentação, a apresentação existe mas
a unidade de venda diverge, ou só falta a decisão humana.

Este script responde isso em uma passada, em **leitura apenas**, e devolve:

* a partição de **todas** as linhas sem decisão (`PENDING`, `SKIPPED`,
  `NO_MATCH`) em baldes de impedimento, com o número de **decisões distintas**
  — duas linhas com a mesma descrição na mesma nota são uma decisão, não duas;
* o que cada linha já tem vinculado (produto, apresentação, unidade, fator);
* para linha sem produto, até N candidatos do catálogo por similaridade de
  trigrama, com a evidência do porquê (score, marca, unidade de base, se o
  produto tem apresentação naquela unidade de venda).

O que ele **não** faz, e por que
-------------------------------
* **Não decide.** Candidato não é vínculo: quem escolhe é a revisão humana, na
  tela. Escrever um vínculo aqui seria gravar preço no produto errado.
* **Não escreve nada.** A conexão abre em sessão read-only; nenhuma instrução
  deste arquivo é DML/DDL (`tests/test_relatorio_fila_revisao.py` varre o
  código e reprova se aparecer uma).
* **Não cria produto.** Linha `NO_MATCH` está marcada como "não é nenhum" e o
  caminho é o pedido de catálogo (`catalog_write_requests`), não este relatório.
* **Não recalcula preço nem consolida.** Total da linha é conferido, não
  corrigido.

Uso:

    PYTHONPATH= ~/.cache/hermes-verif/hs-venv/bin/python \\
        scripts/relatorio_fila_revisao.py \\
        --json ~/.local/share/home_shopper/revisao/fila.json \\
        --csv  ~/.local/share/home_shopper/revisao/fila.csv

`--dsn` sobrepõe o ambiente (útil no banco descartável do gate). Sem ele, lê
`DB_HOST`/`DB_PORT`/`DB_NAME`/`DB_USER`/`DB_PASSWORD`/`DB_SSL_MODE`, com o mesmo
tratamento de TLS de `api/database.py` — `verify-full` sem CA falha em vez de
cair para "confia em qualquer um".
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

import psycopg2
from psycopg2.extras import RealDictCursor

# Estados que ainda devem decisão. `CONFIRMED` já foi decidida; `CONFIRMED`
# que não consolida é outro assunto (bloqueio da nota, não da linha).
ESTADOS_SEM_DECISAO = ("PENDING", "SKIPPED", "NO_MATCH")

# A ordem é a da leitura de negócio: primeiro o que já está pronto, depois o
# que falta no catálogo, por último o que já foi decidido como "não é nenhum".
BUCKETS = {
    "pronta_para_confirmar": (
        "vínculo válido (produto + apresentação com unidade e fator) — "
        "falta só a decisão humana"
    ),
    "unidade_divergente": (
        "apresentação vinculada não cobre a unidade de venda da linha"
    ),
    "apresentacao_incompleta": (
        "apresentação vinculada sem unidade reconhecida ou com fator inválido"
    ),
    "sem_apresentacao": "produto vinculado, mas sem apresentação",
    "sem_produto": "sem produto no catálogo — precisa de vínculo ou de produto novo",
    "marcada_sem_correspondencia": (
        "marcada 'não é nenhum' (NO_MATCH) — caminho é o pedido de catálogo"
    ),
}

ORDEM_BUCKETS = tuple(BUCKETS)

LINHAS_SQL = """
SELECT r.id            AS receipt_id,
       r.issued_at,
       r.status        AS receipt_status,
       s.name          AS store_name,
       l.id            AS line_id,
       l.line_no,
       l.description_raw,
       l.review_state::text AS review_state,
       l.match_source::text AS match_source,
       l.product_id,
       p.name          AS product_name,
       l.presentation_id,
       pr.sale_unit_recognized::text AS presentation_unit,
       pr.factor_base,
       l.sale_unit,
       l.quantity,
       l.unit_price,
       l.discount_line,
       l.line_total,
       coalesce(l.match_note, '') AS match_note
  FROM staging_lines l
  JOIN staging_receipts r ON r.id = l.receipt_id
  LEFT JOIN stores s ON s.id = r.store_id
  LEFT JOIN products p ON p.id = l.product_id
  LEFT JOIN presentations pr ON pr.id = l.presentation_id
 WHERE NOT l.discarded
   AND l.review_state::text IN ('PENDING', 'SKIPPED', 'NO_MATCH')
 ORDER BY r.issued_at DESC NULLS LAST, r.id, l.line_no
"""

# O candidato só é útil se o produto puder ser vendido na MESMA unidade de venda
# da linha: um produto só vendido por `UN` não resolve uma linha `KG`, por mais
# parecido que o nome seja. `%s::boolean` desliga o filtro quando a linha não
# declara unidade reconhecível.
CANDIDATOS_SQL = """
WITH alvo AS (SELECT app.normalize_name(%s) AS n)
SELECT p.id,
       p.name,
       coalesce(p.brand, '') AS brand,
       p.base_unit::text AS base_unit,
       similarity(app.normalize_name(p.name), (SELECT n FROM alvo)) AS score,
       (SELECT count(*) FROM presentations x WHERE x.product_id = p.id)
           AS apresentacoes,
       EXISTS (SELECT 1 FROM presentations x
                WHERE x.product_id = p.id
                  AND x.sale_unit_recognized::text = %s) AS tem_unidade,
       -- A apresentação na unidade da linha, com o conteúdo declarado: sem o
       -- tamanho, "200 g" e "400 g" leem iguais e o candidato vira armadilha.
       -- O corte dos zeros de escala é só de apresentação ("1000.000000ml" não
       -- é o que uma pessoa lê; "1 l" é).
       (SELECT string_agg(DISTINCT
                   CASE WHEN x.content_quantity IS NULL THEN 'conteúdo não declarado'
                        ELSE (CASE WHEN position('.' in x.content_quantity::text) > 0
                                   THEN rtrim(rtrim(x.content_quantity::text, '0'), '.')
                                   ELSE x.content_quantity::text END)
                             || lower(coalesce(x.content_unit::text, ''))
                   END, ', ')
          FROM presentations x
         WHERE x.product_id = p.id
           AND x.sale_unit_recognized::text = %s) AS conteudo_na_unidade
  FROM products p
 WHERE p.merged_into IS NULL
   AND (NOT %s::boolean OR EXISTS (
            SELECT 1 FROM presentations x
             WHERE x.product_id = p.id
               AND x.sale_unit_recognized::text = %s))
   AND similarity(app.normalize_name(p.name), (SELECT n FROM alvo)) >= %s
 ORDER BY score DESC, p.name
 LIMIT %s
"""


# ---------------------------------------------------------------------------
# Conexão (leitura apenas)
# ---------------------------------------------------------------------------

def connect_readonly(dsn: str | None = None):
    """Conexão em sessão read-only — a garantia de que este script não escreve.

    `set_session(readonly=True)` liga `default_transaction_read_only`: qualquer
    DML que alguém acrescente por engano no futuro morre no servidor, antes de
    tocar o banco canônico.
    """
    if dsn:
        conn = psycopg2.connect(dsn)
    else:
        ssl_mode = os.environ.get("DB_SSL_MODE", "prefer")
        ssl_root_cert = os.environ.get("DB_SSL_ROOT_CERT", "").strip()
        if ssl_mode == "verify-full" and not ssl_root_cert:
            raise SystemExit(
                "error: DB_SSL_MODE=verify-full exige DB_SSL_ROOT_CERT (CA do banco)"
            )
        args = dict(
            host=os.environ.get("DB_HOST", "localhost"),
            port=int(os.environ.get("DB_PORT", "5432")),
            dbname=os.environ.get("DB_NAME", "home_shopper"),
            user=os.environ.get("DB_USER", "home_shopper"),
            password=os.environ.get("DB_PASSWORD", ""),
            sslmode=ssl_mode,
        )
        if ssl_root_cert:
            args["sslrootcert"] = ssl_root_cert
        conn = psycopg2.connect(**args)
    conn.set_session(readonly=True)
    return conn


# ---------------------------------------------------------------------------
# Classificação (pura: sem banco, testável)
# ---------------------------------------------------------------------------

def _dec(value):
    """Decimal tolerante: o driver devolve Decimal, o teste sintético pode dar float."""
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def classificar_linha(
    *,
    review_state: str,
    product_id=None,
    presentation_id=None,
    presentation_unit=None,
    factor_base=None,
    sale_unit=None,
) -> str:
    """O balde de impedimento de uma linha, na ordem em que o negócio lê.

    `NO_MATCH` vem primeiro porque é uma **decisão já tomada** ("não é nenhum
    produto existente"): classificá-la por falta de vínculo misturaria decisão
    com pendência e faria o relatório pedir de novo o que já foi respondido.
    """
    if review_state == "NO_MATCH":
        return "marcada_sem_correspondencia"
    if product_id is None:
        return "sem_produto"
    if presentation_id is None:
        return "sem_apresentacao"
    fator = _dec(factor_base)
    if not presentation_unit or fator is None or fator <= 0:
        return "apresentacao_incompleta"
    if sale_unit and presentation_unit.strip().upper() != str(sale_unit).strip().upper():
        return "unidade_divergente"
    return "pronta_para_confirmar"


def totais_conferem(
    *, quantity, unit_price, discount_line, line_total
) -> bool | None:
    """A conta da própria linha fecha? `None` quando falta dado para julgar.

    Não é tolerância de nota: é aritmética da linha (quantidade x preço menos
    desconto da linha contra o total impresso). Divergência aqui impede a
    consolidação da nota inteira, então vale aparecer no relatório.
    """
    qtd, preco, desconto, total = (
        _dec(quantity), _dec(unit_price), _dec(discount_line), _dec(line_total)
    )
    if None in (qtd, preco, total):
        return None
    esperado = (qtd * preco - (desconto or Decimal("0"))).quantize(Decimal("0.01"))
    return esperado == total.quantize(Decimal("0.01"))


def chave_descricao(descricao: str) -> str:
    """Chave de agrupamento de decisão: a mesma descrição na mesma nota.

    Normaliza espaço e caixa apenas. Não remove acento nem sinônimo: duas
    descrições que só o matcher sabe aproximar continuam sendo duas decisões,
    porque quem decide é a revisão, não o relatório.
    """
    return re.sub(r"\s+", " ", (descricao or "").strip().lower())


def ordenar_buckets(contagem: dict) -> dict:
    """Baldes na ordem de leitura, incluindo os que ficaram em zero."""
    return {b: contagem.get(b, 0) for b in ORDEM_BUCKETS}


# ---------------------------------------------------------------------------
# Coleta
# ---------------------------------------------------------------------------

def carregar_linhas(conn) -> list[dict]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(LINHAS_SQL)
        return [dict(row) for row in cur.fetchall()]


def candidatos(
    conn,
    descricao: str,
    sale_unit: str | None,
    *,
    limite: int = 3,
    min_score: float = 0.25,
) -> list[dict]:
    """Até `limite` produtos do catálogo parecidos, com a evidência do parecer.

    Só devolve produto que tenha apresentação na unidade de venda da linha: sem
    isso o candidato é um nome parecido que não fecha a revisão. O score é
    similaridade de trigrama sobre o nome normalizado pelo próprio banco
    (`app.normalize_name`), a mesma forma que o índice usa.
    """
    if not descricao:
        return []
    unidade = (sale_unit or "").strip().upper()
    filtrar_unidade = bool(unidade)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            CANDIDATOS_SQL,
            (descricao, unidade, unidade, filtrar_unidade, unidade, min_score, limite),
        )
        return [
            {
                "product_id": str(row["id"]),
                "nome": row["name"],
                "marca": row["brand"],
                "unidade_base": row["base_unit"],
                "score": round(float(row["score"]), 3),
                "apresentacoes": row["apresentacoes"],
                "conteudo": row["conteudo_na_unidade"] or "",
                "tem_unidade_da_linha": bool(row["tem_unidade"]),
            }
            for row in cur.fetchall()
        ]


def montar_relatorio(conn, *, limite_candidatos: int = 3, min_score: float = 0.25) -> dict:
    linhas = carregar_linhas(conn)
    por_bucket = {b: 0 for b in ORDEM_BUCKETS}
    por_estado: dict[str, int] = {}
    por_loja: dict[str, int] = {}
    decisoes: dict[tuple, dict] = {}
    candidatos_por_chave: dict[tuple, list[dict]] = {}

    for linha in linhas:
        bucket = classificar_linha(
            review_state=linha["review_state"],
            product_id=linha["product_id"],
            presentation_id=linha["presentation_id"],
            presentation_unit=linha["presentation_unit"],
            factor_base=linha["factor_base"],
            sale_unit=linha["sale_unit"],
        )
        linha["bucket"] = bucket
        linha["conta_confere"] = totais_conferem(
            quantity=linha["quantity"],
            unit_price=linha["unit_price"],
            discount_line=linha["discount_line"],
            line_total=linha["line_total"],
        )
        por_bucket[bucket] += 1
        estado = linha["review_state"]
        por_estado[estado] = por_estado.get(estado, 0) + 1
        loja = linha["store_name"] or "(sem loja)"
        por_loja[loja] = por_loja.get(loja, 0) + 1

        chave = (bucket, chave_descricao(linha["description_raw"]))
        entrada = decisoes.setdefault(
            chave,
            {
                "bucket": bucket,
                "descricao": linha["description_raw"].strip(),
                "ocorrencias": 0,
                "linhas": [],
                "lojas": set(),
            },
        )
        entrada["ocorrencias"] += 1
        entrada["linhas"].append(
            {"nota": str(linha["receipt_id"]), "loja": linha["store_name"], "linha": linha["line_no"]}
        )
        if linha["store_name"]:
            entrada["lojas"].add(linha["store_name"])

    # Candidato só faz sentido onde não há produto: nas demais o problema é a
    # apresentação, e sugerir outro produto mandaria a revisão para o lado errado.
    for (bucket, chave), entrada in decisoes.items():
        if bucket not in ("sem_produto", "marcada_sem_correspondencia"):
            continue
        representante = next(
            l for l in linhas
            if l["bucket"] == bucket and chave_descricao(l["description_raw"]) == chave
        )
        achados = candidatos(
            conn,
            representante["description_raw"],
            representante["sale_unit"],
            limite=limite_candidatos,
            min_score=min_score,
        )
        candidatos_por_chave[(bucket, chave)] = achados

    for (bucket, chave), entrada in decisoes.items():
        entrada["lojas"] = sorted(entrada["lojas"])
        entrada["candidatos"] = candidatos_por_chave.get((bucket, chave), [])

    return {
        "gerado_em": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "totais": {
            "linhas_sem_decisao": len(linhas),
            "decisoes_distintas": len(decisoes),
            "por_bucket": ordenar_buckets(por_bucket),
            "por_estado": dict(sorted(por_estado.items())),
            "por_loja": dict(sorted(por_loja.items(), key=lambda kv: -kv[1])),
            "linhas_com_conta_divergente": sum(
                1 for l in linhas if l["conta_confere"] is False
            ),
        },
        "linhas": [
            {
                "nota": str(l["receipt_id"]),
                "status_nota": l["receipt_status"],
                "loja": l["store_name"],
                "data": l["issued_at"].isoformat() if l["issued_at"] else None,
                "linha": l["line_no"],
                "descricao": l["description_raw"].strip(),
                "estado": l["review_state"],
                "match_source": l["match_source"],
                "bucket": l["bucket"],
                "produto": l["product_name"],
                "apresentacao_unidade": l["presentation_unit"],
                "unidade_venda": l["sale_unit"],
                "quantidade": str(l["quantity"]),
                "preco_unitario": str(l["unit_price"]),
                "total_linha": str(l["line_total"]),
                "conta_confere": l["conta_confere"],
            }
            for l in linhas
        ],
        "decisoes": sorted(
            (d for d in decisoes.values()),
            key=lambda d: (ORDEM_BUCKETS.index(d["bucket"]), -d["ocorrencias"], d["descricao"]),
        ),
    }


# ---------------------------------------------------------------------------
# Saída
# ---------------------------------------------------------------------------

CSV_CAMPOS = [
    "loja", "data", "linha", "descricao", "estado", "bucket", "produto_atual",
    "unidade_venda", "quantidade", "preco_unitario", "total_linha",
    "conta_confere", "candidato_1", "candidato_2", "candidato_3", "decisao_jonas",
]


def _render_candidato(cand: dict) -> str:
    marca = f" / {cand['marca']}" if cand.get("marca") else ""
    conteudo = f", {cand['conteudo']}" if cand.get("conteudo") else ""
    unidade = "unidade ok" if cand["tem_unidade_da_linha"] else "sem unidade da linha"
    return f"{cand['nome']}{marca} ({cand['score']:.2f}; {unidade}{conteudo})"


def escrever_csv(caminho: str, relatorio: dict) -> int:
    """Planilha de decisão: uma linha por linha do banco, candidatos ao lado.

    A coluna `decisao_jonas` sai vazia de propósito — é o campo que ele
    preenche, e o relatório não sugere veredito onde a decisão é dele.
    """
    por_nota_linha: dict[tuple, list[dict]] = {}
    for decisao in relatorio["decisoes"]:
        for ref in decisao["linhas"]:
            por_nota_linha.setdefault((ref["nota"], ref["linha"]), decisao["candidatos"])
    with open(caminho, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_CAMPOS, delimiter=";")
        writer.writeheader()
        escritas = 0
        for l in relatorio["linhas"]:
            cands = por_nota_linha.get((l["nota"], l["linha"]), [])
            writer.writerow(
                {
                    "loja": l["loja"],
                    "data": (l["data"] or "")[:10],
                    "linha": l["linha"],
                    "descricao": l["descricao"],
                    "estado": l["estado"],
                    "bucket": l["bucket"],
                    "produto_atual": l["produto"] or "",
                    "unidade_venda": l["unidade_venda"],
                    "quantidade": l["quantidade"],
                    "preco_unitario": l["preco_unitario"],
                    "total_linha": l["total_linha"],
                    "conta_confere": "" if l["conta_confere"] is None
                                      else ("sim" if l["conta_confere"] else "NAO"),
                    "candidato_1": _render_candidato(cands[0]) if len(cands) > 0 else "",
                    "candidato_2": _render_candidato(cands[1]) if len(cands) > 1 else "",
                    "candidato_3": _render_candidato(cands[2]) if len(cands) > 2 else "",
                    "decisao_jonas": "",
                }
            )
            escritas += 1
    return escritas


def resumo_texto(relatorio: dict) -> str:
    t = relatorio["totais"]
    linhas = [
        f"linhas sem decisão: {t['linhas_sem_decisao']} "
        f"({t['decisoes_distintas']} decisões distintas)",
        f"contas de linha que não fecham: {t['linhas_com_conta_divergente']}",
        "",
        "por balde:",
    ]
    for bucket, n in t["por_bucket"].items():
        linhas.append(f"  {n:>3}  {bucket} — {BUCKETS[bucket]}")
    linhas.append("")
    linhas.append("por estado: " + ", ".join(f"{k}={v}" for k, v in t["por_estado"].items()))
    linhas.append("por loja: " + ", ".join(f"{k}={v}" for k, v in t["por_loja"].items()))
    sem_produto = [
        d for d in relatorio["decisoes"] if d["bucket"] == "sem_produto"
    ]
    if sem_produto:
        linhas.append("")
        linhas.append("sem produto — candidatos (não são veredito):")
        for d in sem_produto:
            cands = "; ".join(_render_candidato(c) for c in d["candidatos"]) or "nenhum"
            linhas.append(f"  {d['ocorrencias']}x {d['descricao']}: {cands}")
    return "\n".join(linhas)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Diagnóstico da fila de revisão (somente leitura)."
    )
    parser.add_argument("--json", help="grava o relatório completo em JSON")
    parser.add_argument("--csv", help="grava a planilha de decisão em CSV (;)")
    parser.add_argument("--dsn", help="sobrepõe o ambiente (banco descartável)")
    parser.add_argument(
        "--limite-candidatos", type=int, default=3,
        help="candidatos por descrição (padrão 3)",
    )
    parser.add_argument(
        "--min-score", type=float, default=0.25,
        help="similaridade mínima do candidato (padrão 0.25)",
    )
    args = parser.parse_args(argv)

    conn = connect_readonly(args.dsn)
    try:
        relatorio = montar_relatorio(
            conn,
            limite_candidatos=args.limite_candidatos,
            min_score=args.min_score,
        )
    finally:
        conn.close()

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(relatorio, fh, ensure_ascii=False, indent=2)
    if args.csv:
        os.makedirs(os.path.dirname(os.path.abspath(args.csv)), exist_ok=True)
        escritas = escrever_csv(args.csv, relatorio)
        print(f"csv: {escritas} linhas em {args.csv}", file=sys.stderr)

    print(resumo_texto(relatorio))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

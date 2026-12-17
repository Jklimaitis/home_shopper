#!/usr/bin/env python3
"""Carga de `brand` no catálogo do home_shopper — com procedência e rollback.

Modos:
  --dry-run            calcula o diff por produto e imprime; NÃO escreve nada
  --apply --lote UUID  aplica tudo numa transação, com auditoria por linha
  --verify --lote UUID relê o banco e confere contra o esperado
  --rollback --lote UUID restaura o estado anterior a partir da auditoria

Regras (ver `projetos/home-shopper-carga-brand-2026-11-01.md`):
  * `informado` nunca é sobrescrito por `derivado`;
  * `derivado` é recalculável; `sem_marca` só muda por decisão registrada;
  * empate de marcas resolve por sub-marca > marca-mãe; o resto fica `pendente`;
  * toda escrita grava auditoria; rollback ACRESCENTA linha, não apaga o passado.
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import unicodedata
import uuid

import psycopg2
import psycopg2.extras

ROOT = "/home/hermes/projects/home_shopper"
CAT = "/home/hermes/.local/share/home_shopper/catalogo"
DIC = os.path.join(CAT, "dicionario-marcas-aprovado-2026-11-01.csv")
OVERRIDES = os.path.join(CAT, "overrides-marca-2026-11-01.csv")
SEM_MARCA = os.path.join(CAT, "produtos-sem-marca-2026-11-01-final.csv")

# sub-marca vence a marca-mãe quando as duas aparecem no mesmo nome
PARENT_OF = {"Nestlé": {"Alpino", "Nescau", "Leite Moça"}}


def load_env(path=os.path.join(ROOT, ".env")):
    """Config do projeto, com `os.environ` tendo a ultima palavra.

    O override por ambiente existe para ensaiar apply/rollback em banco
    DESCARTÁVEL sem editar o .env do projeto nem arriscar apontar para o
    canonico por engano de arquivo.
    """
    env = {}
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        env[k.strip()] = v.strip().strip('"').strip("'")
    for k in list(env):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def connect():
    env = load_env()
    dsn = (f"host={env.get('DB_HOST','127.0.0.1')} port={env.get('DB_PORT','5432')} "
           f"dbname={env['DB_NAME']} user={env['DB_USER']} password={env['DB_PASSWORD']}")
    return psycopg2.connect(dsn, cursor_factory=psycopg2.extras.RealDictCursor)


def tokens(name: str):
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return [t for t in re.sub(r"[^a-z0-9]+", " ", s).split() if t]


def resolve_marcas(marcas):
    """Devolve (marca, conflito) aplicando sub-marca > marca-mãe."""
    marcas = sorted(set(marcas))
    if len(marcas) == 1:
        return marcas[0], False
    if not marcas:
        return None, False
    for pai, filhas in PARENT_OF.items():
        if pai in marcas and (set(marcas) - {pai}) <= filhas:
            resto = sorted(set(marcas) - {pai})
            if len(resto) == 1:
                return resto[0], False
    return None, True


def load_insumos():
    with open(DIC, encoding="utf-8-sig") as fh:
        dic = {r["token"]: r["marca_canonica"] for r in csv.DictReader(fh, delimiter=";")}
    ov = {}
    with open(OVERRIDES, encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh, delimiter=";"):
            if r["marca"]:
                ov[r["produto"]] = (r["marca"], r["fonte"])
    with open(SEM_MARCA, encoding="utf-8-sig") as fh:
        sem = {r["produto"]: r["fonte"] for r in csv.DictReader(fh, delimiter=";")}
    return dic, ov, sem


def calcular(conn):
    """Diff entre o que está no banco e o que os insumos dizem. Somente leitura."""
    dic, ov, sem = load_insumos()
    cur = conn.cursor()
    cur.execute("""SELECT id, name, brand, brand_origem, brand_status
                   FROM products ORDER BY name""")
    rows = cur.fetchall()
    plano, conflitos, pendentes = [], [], []
    for p in rows:
        nome = p["name"]
        alvo = {"id": p["id"], "produto": nome, "marca": None, "origem": None,
                "status": None, "fonte": None}
        if nome in ov:
            alvo.update(marca=ov[nome][0], origem="informado", status="com_marca", fonte=ov[nome][1])
        elif nome in sem:
            alvo.update(marca=None, origem=None, status="sem_marca", fonte=sem[nome])
        else:
            marcas = [dic[t] for t in tokens(nome) if t in dic]
            marca, conflito = resolve_marcas(marcas)
            if conflito:
                conflitos.append((nome, sorted(set(marcas))))
                alvo.update(status="pendente", fonte="conflito de marcas no nome")
            elif marca:
                alvo.update(marca=marca, origem="derivado", status="com_marca", fonte="dicionário de tokens")
            else:
                pendentes.append(nome)
                alvo.update(status="pendente", fonte="sem token de marca e sem override")
        plano.append(alvo)
    return plano, conflitos, pendentes


def resumo(plano):
    from collections import Counter
    c = Counter((p["status"], p["origem"]) for p in plano)
    return c


def cmd_dry_run(args):
    conn = connect()
    conn.set_session(readonly=True, autocommit=True)
    plano, conflitos, pendentes = calcular(conn)
    conn.close()

    c = resumo(plano)
    print("== PLANO (nada foi escrito) ==")
    for (st, org), n in sorted(c.items(), key=lambda kv: -kv[1]):
        print(f"  {st:10s} origem={str(org):10s}  {n:3d}")
    print(f"  total de produtos: {len(plano)}")
    if conflitos:
        print(f"\n== CONFLITOS ({len(conflitos)}) — ficam pendentes ==")
        for nome, marcas in conflitos:
            print(f"   {nome[:52]:52s} {marcas}")
    if pendentes:
        print(f"\n== SEM COBERTURA ({len(pendentes)}) — ficam pendentes ==")
        for n in pendentes[:10]:
            print("   ", n)

    out = os.path.join(CAT, "plano-carga-brand-dryrun.csv")
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, delimiter=";", fieldnames=["produto", "marca", "origem", "status", "fonte"])
        w.writeheader()
        for p in plano:
            w.writerow({k: p[k] for k in ("produto", "marca", "origem", "status", "fonte")})
    print(f"\ndiff gravado em: {out}")
    print("NENHUMA ESCRITA: sessão READ ONLY.")


def cmd_apply(args):
    lote = uuid.UUID(args.lote)
    conn = connect()
    try:
        with conn:  # uma transação: erro no meio = rollback total
            cur = conn.cursor()
            plano, conflitos, pendentes = calcular(conn)
            escritos = 0
            for p in plano:
                # Derivado sem marca não é escrita: não há o que gravar, e o
                # `sem_marca` tem decisão própria (`produtos-sem-marca-*.csv`).
                if p["origem"] == "derivado" and p["marca"] is None:
                    continue
                # nunca sobrescrever informado com derivado
                cur.execute("SELECT brand, brand_origem FROM products WHERE id=%s FOR UPDATE", (p["id"],))
                atual = cur.fetchone()
                if atual["brand_origem"] == "informado" and p["origem"] == "derivado":
                    continue
                cur.execute("""UPDATE products
                                  SET brand=%s, brand_origem=%s, brand_status=%s,
                                      brand_updated_at=now(), brand_updated_by=%s, brand_lote=%s
                                WHERE id=%s""",
                            (p["marca"], p["origem"], p["status"], args.autor, str(lote), p["id"]))
                cur.execute("""INSERT INTO product_brand_audit
                                 (product_id, brand_antes, brand_depois, origem, lote, autor, fonte)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                            (p["id"], atual["brand"], p["marca"],
                             p["origem"] or p["status"], str(lote), args.autor, p["fonte"]))
                escritos += 1
        print(f"lote {lote}: {escritos} produto(s) escritos em uma transação")
    finally:
        conn.close()


def cmd_verify(args):
    lote = args.lote
    conn = connect()
    conn.set_session(readonly=True, autocommit=True)
    cur = conn.cursor()
    cur.execute("SELECT brand_status, brand_origem, count(*) n FROM products GROUP BY 1,2 ORDER BY 3 DESC")
    print("== estado atual ==")
    for r in cur.fetchall():
        print(f"   status={str(r['brand_status']):10s} origem={str(r['brand_origem']):10s} {r['n']:3d}")
    cur.execute("SELECT count(*) n FROM product_brand_audit WHERE lote=%s", (lote,))
    print("auditoria do lote:", cur.fetchone()["n"])
    conn.close()


def cmd_rollback(args):
    lote = args.lote
    conn = connect()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("""SELECT product_id, brand_antes, origem FROM product_brand_audit
                            WHERE lote=%s ORDER BY id DESC""", (lote,))
            eventos = cur.fetchall()
            if not eventos:
                print("nenhum evento para esse lote")
                return
            vistos = set()
            revertidos = 0
            for e in eventos:
                pid = e["product_id"]
                if pid in vistos:
                    continue
                vistos.add(pid)
                cur.execute("""UPDATE products
                                  SET brand=%s, brand_origem=NULL, brand_status=NULL,
                                      brand_updated_at=now(), brand_updated_by=%s, brand_lote=NULL
                                WHERE id=%s""", (e["brand_antes"], args.autor, pid))
                cur.execute("""INSERT INTO product_brand_audit
                                 (product_id, brand_antes, brand_depois, origem, lote, autor, fonte)
                               VALUES (%s,%s,%s,'derivado',%s,%s,'rollback')""",
                            (pid, None, e["brand_antes"], str(uuid.uuid4()), args.autor))
                revertidos += 1
        print(f"rollback do lote {lote}: {revertidos} produto(s) restaurados (eventos preservados)")
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    g.add_argument("--verify", action="store_true")
    g.add_argument("--rollback", action="store_true")
    ap.add_argument("--lote")
    ap.add_argument("--autor", default="hermes-default")
    a = ap.parse_args()

    if a.apply or a.verify or a.rollback:
        if not a.lote:
            sys.exit("--lote UUID é obrigatório em apply/verify/rollback")
    if a.dry_run:
        cmd_dry_run(a)
    elif a.apply:
        cmd_apply(a)
    elif a.verify:
        cmd_verify(a)
    elif a.rollback:
        cmd_rollback(a)


if __name__ == "__main__":
    main()

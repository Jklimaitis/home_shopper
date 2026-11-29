#!/usr/bin/env python3
"""Convites de cadastro (db/032).

O cadastro do home_shopper é fechado: a conta só nasce com um convite emitido
aqui. Este script é a ferramenta da administração — ele **imprime o link uma
única vez**, porque o banco guarda apenas o SHA-256 do código. Se o link se
perder, emita outro; não há como recuperar.

Uso
---
    python scripts/criar_convite.py --email esposa@exemplo.com --note "esposa"
    python scripts/criar_convite.py --note "code review, sem e-mail fixo"
    python scripts/criar_convite.py --list
    python scripts/criar_convite.py --revoke <codigo>

Sem `--email`, o convite serve uma vez para qualquer endereço. Com `--email`,
só aquele endereço (sem diferenciar maiúsculas).
"""
from __future__ import annotations

import argparse
import hashlib
import secrets
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(dotenv_path=_ROOT / ".env", override=False)

from psycopg2.extras import RealDictCursor  # noqa: E402

from scripts.ingest_receipt import connect_database  # noqa: E402
from services.mailer import app_url  # noqa: E402

CODE_LENGTH = 32
DEFAULT_DAYS = 7


def _fingerprint(code: str) -> str:
    return hashlib.sha256(code.strip().encode("utf-8")).hexdigest()


def _create(conn, *, email: str | None, note: str | None, days: int) -> int:
    code = secrets.token_urlsafe(24)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT status, invite_id FROM app.create_registration_invite(%s, %s, %s, %s::interval)",
            (_fingerprint(code), email, note, f"{days} days"),
        )
        row = cur.fetchone()
    conn.commit()

    status = row["status"]
    if status != "created":
        print(f"[!] convite não criado: {status}")
        return 1

    link = f"{app_url()}/auth/register/?convite={code}"
    print("[✓] convite criado")
    print(f"    e-mail: {email or '(qualquer um, uso único)'}")
    print(f"    nota:   {note or '-'}")
    print(f"    validade: {days} dia(s)")
    print(f"    link (aparece só desta vez):\n    {link}")
    return 0


def _list(conn) -> int:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT id, coalesce(email, '(qualquer)') AS email, note,"
            "       created_at, expires_at,"
            "       CASE WHEN used_at IS NOT NULL THEN 'usado'"
            "            WHEN expires_at <= now() THEN 'vencido'"
            "            ELSE 'pendente' END AS estado"
            "  FROM registration_invite ORDER BY id DESC LIMIT 50"
        )
        rows = cur.fetchall()
    if not rows:
        print("nenhum convite emitido")
        return 0
    for row in rows:
        print(
            f"{row['id']:>3}  {row['estado']:<8}  {row['email']:<38}  "
            f"expira {row['expires_at']:%d/%m/%Y %H:%M}  {row['note'] or ''}"
        )
    return 0


def _revoke(conn, code: str) -> int:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT status FROM app.revoke_registration_invite(%s)", (_fingerprint(code),))
        row = cur.fetchone()
    conn.commit()
    status = row["status"]
    print(f"[{'+' if status == 'revoked' else '!'}] {status}")
    return 0 if status == "revoked" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Convites de cadastro do home_shopper.")
    parser.add_argument("--email", default=None, help="amarra o convite a este e-mail")
    parser.add_argument("--note", default=None, help="nota interna (quem é a pessoa)")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS, help=f"validade em dias (default {DEFAULT_DAYS})")
    parser.add_argument("--list", action="store_true", help="lista convites (sem os códigos, que não são guardados)")
    parser.add_argument("--revoke", metavar="CODIGO", default=None, help="cancela um convite ainda não usado")
    args = parser.parse_args()

    if not 1 <= args.days <= 90:
        print("[!] validade fora da faixa aceita (1 a 90 dias)")
        return 1

    conn = connect_database()
    try:
        if args.list:
            return _list(conn)
        if args.revoke:
            return _revoke(conn, args.revoke)
        return _create(conn, email=args.email, note=args.note, days=args.days)
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

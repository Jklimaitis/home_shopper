#!/usr/bin/env python3
"""CLI da avaliacao de alertas de preco (D5, MVP in-app).

Le `v_price_movements` (db/023) e grava em `price_alerts` os movimentos que
passam nas regras da spec aprovada -- sem email, sem tempo real, sem
CURRENT_DATE. Roda depois da consolidacao, no mesmo ciclo do batch de preco.

    # ver o que sairia, sem gravar nada
    python scripts/raise_alerts.py --dry-run

    # gravar para todos os titulares com observacao
    python scripts/raise_alerts.py

    # um titular so, ancorado numa data explicita (reprocessamento)
    python scripts/raise_alerts.py --user-id <uuid> --as-of 2026-09-25

Saida: um JSON com candidatos, considerados, planejados, adiados e gravados.
`deferred` nao e erro: sao alertas validos que perderam a vaga do dia no
digest (§5.3.2).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from services.alerts import raise_all, raise_alerts  # noqa: E402

_env_path = ROOT / ".env"


def connect_database():
    """Mesma configuracao dos outros comandos: DB_* ou DATABASE_URL."""
    import psycopg2

    if "DATABASE_URL" in os.environ:
        url = os.environ["DATABASE_URL"]
        if not url.strip():
            raise ValueError("Configuracao de conexao invalida.")
        return psycopg2.connect(url)
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "home_shopper"),
        user=os.getenv("DB_USER", "home_shopper"),
        password=os.getenv("DB_PASSWORD", ""),
    )


def main() -> int:
    try:
        load_dotenv(dotenv_path=_env_path, override=False)
    except Exception:
        print("[!] Nao foi possivel carregar a configuracao.", file=sys.stderr)
        return 1

    parser = argparse.ArgumentParser(description="Avalia movimentos de preco e grava alertas in-app (D5).")
    parser.add_argument("--user-id", default=None, help="UUID de um titular (default: todos)")
    parser.add_argument("--as-of", default=None, help="data ancora YYYY-MM-DD (default: max(ref_date) do titular)")
    parser.add_argument("--dry-run", action="store_true", help="avalia e imprime o plano, sem gravar")
    args = parser.parse_args()

    as_of = date.fromisoformat(args.as_of) if args.as_of else None
    now = datetime.now().astimezone()

    conn = connect_database()
    try:
        if args.user_id:
            results = [raise_alerts(conn, args.user_id, as_of=as_of, now=now, dry_run=args.dry_run)]
        else:
            results = raise_all(conn, as_of=as_of, now=now, dry_run=args.dry_run)
    finally:
        conn.close()

    print(json.dumps(
        {
            "as_of": str(as_of) if as_of else None,
            "dry_run": args.dry_run,
            "users": results,
            "totals": {
                "candidates": sum(r["candidates"] for r in results),
                "considered": sum(r["considered"] for r in results),
                "planned": sum(len(r["planned"]) for r in results),
                "deferred": sum(len(r["deferred"]) for r in results),
                "inserted": sum(len(r["inserted"]) for r in results),
            },
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Grava a credencial de login do titular sintético da evidência da Tela 4.

Roda logo depois de `demo_review_env.sh`, com o ambiente do container
descartável exportado. O hash é produzido por `api.auth.hash_password` — a
mesma função que a rota `/login` verifica — para não duplicar a regra de
bcrypt/pepper num script de teste.

Uso:
    set -a; . /tmp/hs-fe006-demo.env; set +a
    api/.venv/bin/python frontend/tests/demo_review_credentials.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "api"))

import psycopg2  # noqa: E402

import auth  # noqa: E402  (api/auth.py — a mesma regra de hash da API)

USER_ID = "00000000-0000-4000-8000-0000000000fe"
PASSWORD = "demo-review-local-only"


def main() -> int:
    hashed = auth.hash_password(PASSWORD)
    conn = psycopg2.connect(
        host=os.environ["DB_HOST"],
        port=os.environ["DB_PORT"],
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO user_credentials (user_id, password_hash)
                VALUES (%s, %s)
                ON CONFLICT (user_id) DO UPDATE SET password_hash = EXCLUDED.password_hash
                """,
                (USER_ID, hashed),
            )
    finally:
        conn.close()
    print(f"credencial gravada para {USER_ID}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

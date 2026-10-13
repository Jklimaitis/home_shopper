import os
from pathlib import Path
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

# Locate .env relative to this checkout, independent of OS and working directory.
load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def get_connection(user_id: str | None = None):
    """Conecta ao PostgreSQL como o papel hs_app (NOSUPERUSER/NOBYPASSRLS).

    Se `user_id` for fornecido (UUID do titular autenticado via JWT), faz
    set_config('app.user_id', ...) para que as policies de RLS protejam
    as consultas. Sem user_id, a conexão não tem contexto de titular e
    as tabelas com RLS devolvem zero linhas.
    """
    conn = psycopg2.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ.get("DB_NAME", "home_shopper"),
        user=os.environ.get("DB_USER", "hs_app"),
        password=os.environ["DB_PASSWORD"],
        cursor_factory=RealDictCursor,
        sslmode=os.environ.get("DB_SSL_MODE", "prefer"),
    )
    if user_id is not None:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
    return conn

import os
from pathlib import Path
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

# Locate .env relative to this checkout, independent of OS and working directory.
load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def _resolve_credentials() -> tuple[str, str]:
    """Resolve as credenciais da conexão com separação de papéis.

    O papel da aplicação é `DB_APP_USER`/`DB_APP_PASSWORD` quando presente.
    Sem eles, cai no papel legado `DB_USER`/`DB_PASSWORD` (fallback) para
    que um `.env` antigo não quebre a API na subida.

    A resolução de usuário e senha é independente: `DB_APP_USER` vazio
    cai no `DB_USER`, mas `DB_APP_USER` presente usa `DB_APP_PASSWORD`
    (mesmo vazio) — a senha do papel legado não vaza para o papel da
    aplicação.
    """
    app_user = os.environ.get("DB_APP_USER", "").strip()
    if app_user:
        return app_user, os.environ.get("DB_APP_PASSWORD", "")
    return os.environ.get("DB_USER", "hs_app"), os.environ["DB_PASSWORD"]


def get_connection(user_id: str | None = None):
    """Conecta ao PostgreSQL como o papel da aplicação (hs_app por padrão).

    Se `user_id` for fornecido (UUID do titular autenticado via JWT), faz
    set_config('app.user_id', ...) para que as policies de RLS protejam
    as consultas. Sem user_id, a conexão não tem contexto de titular e
    as tabelas com RLS devolvem zero linhas.
    """
    user, password = _resolve_credentials()
    conn = psycopg2.connect(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ.get("DB_NAME", "home_shopper"),
        user=user,
        password=password,
        cursor_factory=RealDictCursor,
        sslmode=os.environ.get("DB_SSL_MODE", "prefer"),
    )
    if user_id is not None:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
    return conn

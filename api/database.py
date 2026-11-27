import os
from pathlib import Path
from typing import Any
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
    # TLS: `prefer` negocia TLS mas não confere o certificado, então um
    # interceptador ativo pode se passar pelo banco. `verify-full` fecha isso e
    # exige a CA (`DB_SSL_ROOT_CERT`) — no deploy atual o certificado do
    # servidor é auto-assinado e serve de raiz. Sem a CA configurada a conexão
    # falha de propósito, em vez de cair para "confia em qualquer um".
    ssl_mode = os.environ.get("DB_SSL_MODE", "prefer")
    ssl_root_cert = os.environ.get("DB_SSL_ROOT_CERT", "").strip()
    if ssl_mode == "verify-full" and not ssl_root_cert:
        raise RuntimeError(
            "DB_SSL_MODE=verify-full exige DB_SSL_ROOT_CERT apontando para a CA do banco"
        )
    connect_args: dict[str, Any] = dict(
        host=os.environ.get("DB_HOST", "localhost"),
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ.get("DB_NAME", "home_shopper"),
        user=user,
        password=password,
        cursor_factory=RealDictCursor,
        sslmode=ssl_mode,
    )
    if ssl_root_cert:
        connect_args["sslrootcert"] = ssl_root_cert
    conn = psycopg2.connect(**connect_args)
    if user_id is not None:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
    return conn

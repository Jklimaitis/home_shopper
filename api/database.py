import os
from pathlib import Path
from typing import Any
import threading

import psycopg2
import psycopg2.pool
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


def _connect_args(user: str, password: str) -> dict[str, Any]:
    """Argumentos comuns de conexão para um papel qualquer."""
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
    return connect_args


def get_connection(user_id: str | None = None):
    """Conexão do papel da aplicação (`hs_app` por padrão), vinda de um pool.

    Se `user_id` for fornecido (UUID do titular autenticado via JWT), faz
    set_config('app.user_id', ...) para que as policies de RLS protejam
    as consultas. Sem user_id, a conexão não tem contexto de titular e
    as tabelas com RLS devolvem zero linhas.

    O pool existe porque a abertura de conexão custava ~14 ms por requisição
    (medido em M-03, 2026-12-04) contra 3,34 ms de SQL somado. Quem chama
    continua fechando a conexão com `.close()` — o proxy devolve ao pool.
    """
    user, password = _resolve_credentials()
    conn = _acquire("app", user, password)
    if user_id is not None:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.user_id', %s, true)", (user_id,))
        except BaseException:
            # Sem isto a conexao ja tirada do pool se perde: quem chamou nunca a recebeu.
            conn.close()
            raise
    return conn


def get_admin_connection():
    """Conexão do papel ADMINISTRATIVO (`DB_USER`), sem RLS de titular.

    Existe por uma razão específica: a fusão de produtos precisa re-apontar
    `line_items`, `price_refs`, `price_alerts` e `staging_lines` de VÁRIOS
    titulares para o survivor. As policies de `db/020` são `TO hs_app` e
    recortam por `app.user_id`; o papel da aplicação não enxerga linha de outro
    titular, então a operação simplesmente não caberia nele. O papel admin é o
    mesmo que as migrações e os seeds usam (`DB_USER`).

    Só pode ser chamada de rota protegida por `require_catalog_admin`: é uma
    conexão que atravessa o recorte de titular de propósito. Nenhuma leitura de
    tela usa esta função.
    """
    user = os.environ.get("DB_USER", "").strip()
    if not user:
        raise RuntimeError("get_admin_connection exige DB_USER configurado")
    password = os.environ["DB_PASSWORD"]
    return _acquire("admin", user, password)


# ─── Pool ────────────────────────────────────────────────────────────────────
#
# Um pool por PAPEL, criado na primeira conexão e reaproveitado pelo processo.
# `DB_POOL_MIN`/`DB_POOL_MAX` ajustam o tamanho; o padrão (1..12) cobre o
# threadpool do uvicorn sem encostar no `max_connections` do PostgreSQL quando
# outros clientes (scripts, backup) também estão conectados.

_POOLS: dict[tuple, Any] = {}
_POOL_LOCK = threading.Lock()


def _pool_limits() -> tuple[int, int]:
    minimo = max(1, int(os.environ.get("DB_POOL_MIN", "1")))
    maximo = max(minimo, int(os.environ.get("DB_POOL_MAX", "12")))
    return minimo, maximo


class PooledConnection:
    """Conexão entregue ao chamador: `close()` devolve ao pool.

    Tudo o mais (`cursor`, `commit`, `rollback`, atributos) vai para a conexão
    real. O `rollback` no retorno é o que apaga o `app.user_id` local e descarta
    transação pela metade antes de outro request usar a mesma conexão.
    """

    __slots__ = ("_pool", "_conn", "_returned")

    def __init__(self, pool, conn):
        self._pool = pool
        self._conn = conn
        self._returned = False

    def __getattr__(self, item):
        return getattr(self._conn, item)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, _tb):
        """Mesmo contrato da conexão do psycopg2: commit no sucesso, rollback no erro.

        Isto NÃO é detalhe: `with conn:` é como os serviços de curadoria gravam.
        Um `__exit__` que só devolvia ao pool com rollback descartava a escrita
        inteira — a rota respondia 200 e o banco não mudava (aconteceu em
        2026-12-04 18:52, linha 27 do recibo do Pirueta).
        """
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._return()
        return False

    def _return(self):
        if self._returned:
            return
        self._returned = True
        if self._pool is None:
            self._conn.close()
            return
        try:
            self._pool.putconn(self._conn)
        except psycopg2.pool.PoolError:
            self._conn.close()

    def close(self):
        if self._returned:
            return
        try:
            self._conn.rollback()
        except psycopg2.Error:
            # Conexão quebrada: o pool a descarta sozinho ao devolver.
            pass
        self._return()


def _pool_key(role: str, args: dict[str, Any]) -> tuple:
    """Identidade do pool: papel + destino. DSN diferente nunca reusa o pool.

    Sem isto, trocar o banco (é o que o gate faz a cada classe de teste) deixaria
    a API falando com um banco que não existe mais — e em produção, uma rotação
    de DSN manteria conexões abertas para o servidor antigo.
    """
    return (role, args.get("host"), args.get("port"), args.get("dbname"),
            args.get("user"), args.get("sslmode"), args.get("sslrootcert"))


def _acquire(role: str, user: str, password: str) -> PooledConnection:
    """Pega uma conexão do pool do papel; se o pool esgotar, abre uma avulsa."""
    args = _connect_args(user, password)
    chave = _pool_key(role, args)
    with _POOL_LOCK:
        pool = _POOLS.get(chave)
        if pool is None:
            minimo, maximo = _pool_limits()
            pool = psycopg2.pool.ThreadedConnectionPool(minimo, maximo, **args)
            _POOLS[chave] = pool
    try:
        return PooledConnection(pool, pool.getconn())
    except psycopg2.pool.PoolError:
        # Pool cheio (rajada maior que o threadpool): atende como antes, sem
        # derrubar a requisição, e a conexão avulsa fecha de verdade no `close`.
        return PooledConnection(None, psycopg2.connect(**args))


def close_pool() -> None:
    """Fecha todos os pools. Usado no desligamento e nos testes."""
    with _POOL_LOCK:
        for pool in _POOLS.values():
            pool.closeall()
        _POOLS.clear()

"""Pool de conexões: reuso, isolamento entre requisições e fallback.

Nenhum PostgreSQL de verdade: `psycopg2.connect` é um dublê que conta chamadas
e devolve conexões falsas. O que está em prova é o comportamento do pool que a
API usa em produção — o ganho medido em M-03 (~14 ms por requisição só para
abrir conexão) só existe enquanto a mesma conexão for reaproveitada.
"""
import importlib.util
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import psycopg2
from psycopg2 import extensions

ROOT = Path(__file__).resolve().parents[1]


def load_database():
    """Importa `api/database.py` sem deixar o `.env` vazar para a suíte.

    O módulo faz `load_dotenv` no topo. Fora de um bloco de `patch.dict`, esse
    load injeta `DB_SSL_MODE=verify-full` no processo INTEIRO — e todas as
    suítes que conectam no PostgreSQL descartável (sem TLS) passam a falhar com
    "server does not support SSL". Importar dentro do `patch.dict` faz o
    `patch.dict` restaurar o ambiente ao sair.
    """
    with patch.dict("os.environ", {}, clear=False):
        spec = importlib.util.spec_from_file_location("hs_pool_database",
                                                      ROOT / "api/database.py")
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)
    return modulo


database = load_database()

ENV = {
    "DB_NAME": "home_shopper",
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_USER": "home_shopper",
    "DB_PASSWORD": "senha-do-admin",
    "DB_APP_USER": "hs_app",
    "DB_APP_PASSWORD": "senha-da-aplicacao",
    "JWT_SECRET_KEY": "x" * 32,
    "AUTH_PEPPER": "y" * 8,
}
USER_ID = "00000000-0000-4000-8000-000000000001"


class FakeCursor:
    def __init__(self, registro):
        self.registro = registro

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, params=None):
        self.registro.append((sql, params))

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class FakeConnection:
    def __init__(self, numero, registro):
        self.numero = numero
        self.registro = registro
        self.closed = False
        self.rollbacks = 0
        self.commits = 0
        self.closes = 0
        self.info = types.SimpleNamespace(
            transaction_status=extensions.TRANSACTION_STATUS_IDLE
        )

    def cursor(self, **_kwargs):  # tuple_cursor passa cursor_factory
        return FakeCursor(self.registro)

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closes += 1
        self.closed = True


class PoolTests(unittest.TestCase):
    def setUp(self):
        self.abertas = []
        self.executado = []

        def conectar(**_kwargs):
            numero = len(self.abertas) + 1
            conn = FakeConnection(numero, self.executado)
            self.abertas.append(conn)
            return conn

        self.colchete = patch.dict("os.environ", ENV, clear=False)
        self.colchete.start()
        self.addCleanup(self.colchete.stop)
        database.close_pool()
        self.addCleanup(database.close_pool)
        self.connect = patch.object(psycopg2, "connect", side_effect=conectar)
        self.connect.start()
        self.addCleanup(self.connect.stop)

    def test_second_request_reuses_the_same_physical_connection(self):
        primeira = database.get_connection(USER_ID)
        primeira.close()
        segunda = database.get_connection(USER_ID)

        self.assertEqual(len(self.abertas), 1, "abriu conexão nova em vez de reusar")
        self.assertIs(primeira._conn, segunda._conn)
        segunda.close()

    def test_every_handout_sets_the_tenant_and_clears_it_on_return(self):
        primeira = database.get_connection(USER_ID)
        primeira.close()
        segunda = database.get_connection(USER_ID)

        marcas = [(sql, params) for sql, params in self.executado
                  if "set_config" in sql and params]
        self.assertEqual(len(marcas), 2, "o app.user_id tem de ser setado a cada entrega")
        self.assertTrue(all(params == (USER_ID,) for _sql, params in marcas))
        self.assertGreaterEqual(primeira._conn.rollbacks, 1,
                                "devolver sem rollback deixaria a transação para o próximo")

    def test_admin_role_has_its_own_pool_and_no_tenant_context(self):
        app = database.get_connection(USER_ID)
        app.close()
        admin = database.get_admin_connection()
        admin.close()

        self.assertEqual(len(self.abertas), 2, "papéis diferentes não compartilham conexão")
        self.assertIsNot(self.abertas[0], self.abertas[1])
        # Só a conexão da aplicação recebeu o contexto do titular.
        sqls_com_contexto = [sql for sql, _ in self.executado if "set_config" in sql]
        self.assertEqual(len(sqls_com_contexto), 1)

    def test_with_block_commits_like_the_real_connection(self):
        """`with conn:` é como a curadoria grava: o proxy não pode engolir o commit."""
        conn = database.get_connection(USER_ID)
        with conn:
            pass
        self.assertEqual(conn._conn.commits, 1, "o bloco with tem de commitar")

    def test_with_block_rolls_back_on_exception(self):
        conn = database.get_connection(USER_ID)
        with self.assertRaises(RuntimeError):
            with conn:
                raise RuntimeError("falha no meio da escrita")
        self.assertEqual(conn._conn.rollbacks, 1)
        self.assertEqual(conn._conn.commits, 0)

    def test_exhausted_pool_serves_a_direct_connection_and_closes_it_for_real(self):
        database.close_pool()
        with patch.dict("os.environ", {"DB_POOL_MAX": "1", "DB_POOL_MIN": "1"}):
            primeira = database.get_connection(USER_ID)
            segunda = database.get_connection(USER_ID)
            self.assertIsNotNone(primeira._pool, "a primeira sai do pool")
            self.assertIsNone(segunda._pool, "a segunda, com o pool cheio, sai avulsa")
            segunda.close()
        self.assertEqual(segunda._conn.closes, 1, "conexão fora do pool fecha de verdade")
        primeira.close()


class SetConfigFalhaTests(unittest.TestCase):
    """Conexao tirada do pool que perde o `set_config` nao pode ficar perdida."""

    def test_failing_set_config_closes_the_acquired_connection_and_reraises(self):
        class Conexao:
            closed = False

            def cursor(self):
                raise psycopg2.OperationalError("set_config falhou")

            def close(self):
                self.closed = True

        conexao = Conexao()
        with patch.object(database, "_resolve_credentials", return_value=("u", "p")), \
             patch.object(database, "_acquire", return_value=conexao):
            with self.assertRaises(psycopg2.OperationalError):
                database.get_connection(USER_ID)
        self.assertTrue(conexao.closed)

    def test_without_user_id_nothing_is_touched(self):
        conexao = types.SimpleNamespace(closed=False)
        with patch.object(database, "_resolve_credentials", return_value=("u", "p")), \
             patch.object(database, "_acquire", return_value=conexao):
            self.assertIs(conexao, database.get_connection())


class ConnectArgsTests(unittest.TestCase):
    """TLS verify-full e papel admin: recusa antes de conectar; CA é repassada."""

    def test_verify_full_without_root_cert_refuses(self):
        with patch.dict("os.environ", {"DB_SSL_MODE": "verify-full",
                                       "DB_SSL_ROOT_CERT": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                database._connect_args("hs_app", "senha")

    def test_root_cert_is_forwarded_to_connect_args(self):
        with patch.dict("os.environ", {"DB_SSL_MODE": "verify-full",
                                       "DB_SSL_ROOT_CERT": "/etc/ssl/ca.pem"}, clear=False):
            args = database._connect_args("hs_app", "senha")
        self.assertEqual(args["sslrootcert"], "/etc/ssl/ca.pem")
        self.assertEqual(args["sslmode"], "verify-full")

    def test_admin_connection_without_db_user_refuses(self):
        import os

        with patch.dict("os.environ", {}, clear=False):
            os.environ.pop("DB_USER", None)
            with self.assertRaises(RuntimeError):
                database.get_admin_connection()


if __name__ == "__main__":
    unittest.main()

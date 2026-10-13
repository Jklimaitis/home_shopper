"""Teste RED (HARD-3): a aplicação tem papel próprio, separado do administrativo.

Com DB_APP_USER presente no ambiente, api/database.py DEVE conectar com esse
papel (e DB_APP_PASSWORD). Sem DB_APP_USER, DEVE cair no DB_USER/DB_PASSWORD
 legado — comportamento atual preservado, um .env antigo não quebra a API.

O teste falha se DB_APP_USER for ignorado (prova por mutação).
"""
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


DATABASE_SPEC = importlib.util.spec_from_file_location(
    "hs_hard3_database", ROOT / "api" / "database.py"
)


def load_database(env: dict):
    """Carrega api/database.py com ambiente controlado e o devolve junto com o
    contexto: load_dotenv é neutralizado e o ambiente só é restaurado quando
    o chamador sair do bloco `with`."""
    assert DATABASE_SPEC is not None and DATABASE_SPEC.loader is not None
    module = importlib.util.module_from_spec(DATABASE_SPEC)

    class _Ctx:
        def __enter__(self_inner):
            assert DATABASE_SPEC is not None and DATABASE_SPEC.loader is not None
            os.environ.clear()
            os.environ.update(env)
            with patch("dotenv.load_dotenv", lambda *a, **k: None):
                DATABASE_SPEC.loader.exec_module(module)
            return module

        def __exit__(self_inner, *exc):
            os.environ.clear()
            os.environ.update(saved)
            return False

    saved = os.environ.copy()
    return _Ctx()


BASE_ENV = {
    "DB_HOST": "localhost",
    "DB_PORT": "5432",
    "DB_NAME": "home_shopper",
    "DB_USER": "home_shopper",
    "DB_PASSWORD": "admin_secret",
    "DB_APP_USER": "",
    "DB_APP_PASSWORD": "",
}


class DbAppUserResolutionTests(unittest.TestCase):
    """O papel da aplicação é resolvido de DB_APP_USER, com fallback para DB_USER."""

    def _connect_kwargs(self, env):
        captured = {}
        with load_database(env) as module:
            with patch.object(module.psycopg2, "connect") as mock_connect:
                module.get_connection()
                captured["args"] = mock_connect.call_args
        return captured["args"]

    def test_db_app_user_present_is_used(self):
        """DB_APP_USER=hs_app → conecta como hs_app (papel da aplicação)."""
        env = {**BASE_ENV, "DB_APP_USER": "hs_app", "DB_APP_PASSWORD": "app_secret"}
        kwargs = self._connect_kwargs(env)
        self.assertEqual(kwargs.kwargs["user"], "hs_app")

    def test_db_app_password_used_when_app_user_present(self):
        """DB_APP_PASSWORD acompanha DB_APP_USER."""
        env = {**BASE_ENV, "DB_APP_USER": "hs_app", "DB_APP_PASSWORD": "app_secret"}
        kwargs = self._connect_kwargs(env)
        self.assertEqual(kwargs.kwargs["password"], "app_secret")

    def test_fallback_to_db_user_when_app_user_absent(self):
        """Sem DB_APP_USER → cai no DB_USER legado (home_shopper)."""
        env = {k: v for k, v in BASE_ENV.items() if k not in ("DB_APP_USER", "DB_APP_PASSWORD")}
        kwargs = self._connect_kwargs(env)
        self.assertEqual(kwargs.kwargs["user"], "home_shopper")

    def test_fallback_to_db_password_when_app_user_absent(self):
        """Sem DB_APP_USER → senha vem de DB_PASSWORD."""
        env = {k: v for k, v in BASE_ENV.items() if k not in ("DB_APP_USER", "DB_APP_PASSWORD")}
        kwargs = self._connect_kwargs(env)
        self.assertEqual(kwargs.kwargs["password"], "admin_secret")

    def test_empty_db_app_user_falls_back(self):
        """DB_APP_USER vazio string → fallback para DB_USER (não conecta como '')."""
        kwargs = self._connect_kwargs(BASE_ENV)
        self.assertEqual(kwargs.kwargs["user"], "home_shopper")

    def test_empty_db_app_password_still_uses_app_user(self):
        """DB_APP_USER presente com senha vazia → conecta como DB_APP_USER.

        A resolução do usuário e da senha são independentes: DB_APP_USER vazio
        cai no DB_USER, mas DB_APP_USER presente usa DB_APP_PASSWORD (mesmo
        vazio) — a senha do admin não vaza para o papel da aplicação.
        """
        env = {**BASE_ENV, "DB_APP_USER": "hs_app", "DB_APP_PASSWORD": ""}
        kwargs = self._connect_kwargs(env)
        self.assertEqual(kwargs.kwargs["user"], "hs_app")
        self.assertEqual(kwargs.kwargs["password"], "")


if __name__ == "__main__":
    unittest.main()

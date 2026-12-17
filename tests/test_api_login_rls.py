#!/usr/bin/env python3
"""Prova de integracao do login contra um banco com RLS ativa.

Por que este arquivo existe
---------------------------
`user_credentials` tem `FORCE ROW LEVEL SECURITY` e quatro policies
`TO hs_app` cuja condicao e `user_id = app.current_user_id()`. O login le a
credencial **antes** de existir identidade -- e nao poderia ser diferente,
porque a identidade e o que se esta provando. Com `DB_APP_USER=hs_app`, a
policy nunca e verdadeira: a leitura devolvia zero linhas e `POST /login`
respondia 401 para todo mundo, com a API "parecendo" saudavel porque o
catalogo publico continuava em 200.

O defeito foi medido em 2026-10-17 e a correcao e `db/024`: a funcao
`app.login_credential(email)` (SECURITY DEFINER, search_path fixo, EXECUTE so
para `hs_app`) faz a pergunta do login sem abrir a tabela.

Este teste roda o caminho real: modulo `database` de verdade, conexao como
`hs_app`, RLS ligada, e a funcao `login` da API. Nada de duplo de banco --
um duplo nao teria a policy e nao pegaria esta classe de defeito.

Requer `HS_INGEST_TEST_DSN` (prefixo `hs_ingest_test_`) com a cadeia
`db/*.sql` aplicada, incluindo `db/024`. O teste da senha ao papel `hs_app`
dentro do banco descartavel -- a mesma concessao que a CI faz para as provas
de RLS.
"""
from __future__ import annotations

import importlib
import itertools
import os
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
API_DIR = ROOT / "api"
sys.path.insert(0, str(ROOT))

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"

USER_ID = uuid.UUID("0a0a0a0a-0000-4000-8000-000000000024")
EMAIL = f"login-rls-{USER_ID.hex}@example.invalid"
PASSWORD = "senha-de-teste-login-123"
APP_ROLE_PASSWORD = "ci_login_test"

# Origem única por execução: `login_attempt` conta a cota (5) por origem na
# janela, então uma origem fixa faz a segunda passada no mesmo banco receber
# 429 antes de chegar à senha errada. Prefixo /48 da rede de documentação IPv6
# (RFC 3849) derivado do uuid deste processo.
_SOURCES = itertools.count(1)


def _next_source() -> str:
    return f"2001:db8:{uuid.uuid4().hex[:4]}:{next(_SOURCES)}::1"


def _import_like_production(name: str):
    """Importa `api/<name>.py` do mesmo jeito que o uvicorn faz.

    `importlib.util.spec_from_file_location` foi descartado aqui de proposito:
    ele cria uma SEGUNDA instancia do modulo `jose` (o mesmo arquivo, dois
    objetos), e o encode do JWT passa a falhar com "Expected instance of
    hashes.HashAlgorithm" -- um artefato do carregador, nao um defeito da API.
    Medido em 2026-10-17: pelo caminho de producao (cwd=api, `import main`) o
    login assina normalmente.
    """
    if str(API_DIR) not in sys.path:
        sys.path.insert(0, str(API_DIR))
    return importlib.import_module(name)


class LoginAgainstRlsTests(unittest.TestCase):
    """O login tem de funcionar com a conexao da aplicacao e a RLS ligada."""

    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")

        admin = psycopg2.connect(cls.dsn)
        with admin.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            admin.close()
            raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")

        cls.settings = {
            "JWT_SECRET_KEY": os.urandom(32).hex(),
            "AUTH_PEPPER": os.urandom(12).hex(),
            "DB_APP_USER": "hs_app",
            "DB_APP_PASSWORD": APP_ROLE_PASSWORD,
            "DB_USER": "hs_app",
            "DB_PASSWORD": APP_ROLE_PASSWORD,
            "DB_NAME": db,
        }
        # Host/porta vem do proprio DSN, para nao inventar configuracao.
        parsed = psycopg2.extensions.parse_dsn(cls.dsn)
        cls.settings["DB_HOST"] = parsed.get("host", "127.0.0.1")
        cls.settings["DB_PORT"] = str(parsed.get("port", 5432))

        # A senha do papel e uma concessao do banco descartavel (a CI faz igual).
        with admin:
            with admin.cursor() as cur:
                cur.execute(f"ALTER ROLE hs_app PASSWORD '{APP_ROLE_PASSWORD}'")
                # `login_attempt` conta a cota (5 falhas na janela) por origem E
                # por e-mail: sem apagar as tentativas das origens desta classe
                # e dos titulares fixos, a segunda passada no mesmo banco nasce
                # `throttled` (429 no lugar de 401/200).
                cur.execute("DELETE FROM login_attempt WHERE source LIKE %s",
                            ("2001:db8:%",))
                for principal in (EMAIL, f"nao-existe-{USER_ID.hex}@example.invalid"):
                    cur.execute(
                        "DELETE FROM login_attempt"
                        " WHERE principal_fingerprint = encode(digest(lower(%s), 'sha256'), 'hex')",
                        (principal,),
                    )
                cur.execute(
                    """
                    INSERT INTO users (id, email, name, email_verified_at)
                    VALUES (%s, %s, 'Titular do login', now())
                    ON CONFLICT (id) DO UPDATE SET email_verified_at = now()
                    """,
                    (str(USER_ID), EMAIL),
                )

        with patch.dict(os.environ, cls.settings, clear=False):
            cls.auth = _import_like_production("auth")
            password_hash = cls.auth.hash_password(PASSWORD)

        with admin:
            with admin.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO user_credentials (user_id, password_hash)
                    VALUES (%s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET password_hash = EXCLUDED.password_hash
                    """,
                    (str(USER_ID), password_hash),
                )
        admin.close()

        with patch.dict(os.environ, cls.settings, clear=False):
            cls.database = _import_like_production("database")
            cls.main = _import_like_production("main")

    def _login(self, email: str, password: str, source: str | None = None):
        # A rota agora recebe o Request para usar a origem no limite de
        # tentativas (db/028); a origem vem de request.client.host.
        payload = self.main.LoginRequest(email=email, password=password)
        http_request = types.SimpleNamespace(
            client=types.SimpleNamespace(host=source or _next_source()), headers={}
        )
        with patch.dict(os.environ, self.settings, clear=False):
            return self.main.login(payload, http_request)

    def test_the_app_role_sees_no_credential_without_identity(self):
        """A premissa do defeito: sem app.user_id a policy esconde a credencial."""
        with patch.dict(os.environ, self.settings, clear=False):
            conn = self.database.get_connection()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT count(*) AS n FROM user_credentials")
                    sem_identidade = cur.fetchone()["n"]
                    cur.execute(
                        "SELECT set_config('app.user_id', %s, false)",
                        (str(USER_ID),),
                    )
                    cur.execute("SELECT count(*) AS n FROM user_credentials")
                    com_identidade = cur.fetchone()["n"]
            finally:
                conn.close()
        self.assertEqual(sem_identidade, 0, "a policy deixou de esconder a credencial")
        self.assertEqual(com_identidade, 1)

    def test_login_works_with_the_application_role_and_rls_on(self):
        result = self._login(EMAIL, PASSWORD)
        self.assertIn("access_token", result)
        # P8=A (2026-12-17): o login não emite refresh token.
        self.assertNotIn("refresh_token", result)
        self.assertEqual(set(result), {"access_token", "token_type"})
        self.assertEqual(result["token_type"], "bearer")
        # O token emitido e do titular que se autenticou.
        with patch.dict(os.environ, self.settings, clear=False):
            self.assertEqual(self.auth.verify_access_token(result["access_token"]), str(USER_ID))

    def test_login_accepts_the_email_with_surrounding_spaces_and_case(self):
        result = self._login(f"  {EMAIL.upper()}  ", PASSWORD)
        self.assertIn("access_token", result)

    def test_wrong_password_and_unknown_email_share_one_message(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as wrong:
            self._login(EMAIL, "senha-errada")
        with self.assertRaises(HTTPException) as unknown:
            self._login(f"nao-existe-{USER_ID.hex}@example.invalid", PASSWORD)
        self.assertEqual(wrong.exception.status_code, 401)
        self.assertEqual(unknown.exception.status_code, 401)
        self.assertEqual(wrong.exception.detail, unknown.exception.detail)

    def test_the_hash_is_out_of_reach_of_the_application_role(self):
        """`hs_app` não lê hash: a credencial só é conferida dentro do banco.

        Antes do db/028 a função `app.login_credential(email)` devolvia
        `password_hash` ao papel da aplicação — qualquer SQL executado como
        `hs_app` lia os hashes de todos os titulares. Agora o EXECUTE dela foi
        revogado e o login passa por `app.login_authenticate`, que devolve
        apenas o identificador quando a senha confere.
        """
        import psycopg2.errors

        with patch.dict(os.environ, self.settings, clear=False):
            conn = self.database.get_connection()
            try:
                with conn.cursor() as cur:
                    with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                        cur.execute(
                            "SELECT user_id, email, password_hash FROM app.login_credential(%s)",
                            (EMAIL,),
                        )
                    conn.rollback()
                    cur.execute(
                        "SELECT status, user_id FROM app.login_authenticate(%s, %s, %s, %s)",
                        (EMAIL, PASSWORD, self.settings["AUTH_PEPPER"], _next_source()),
                    )
                    row = cur.fetchone()
            finally:
                conn.close()

        self.assertEqual(row["status"], "ok")
        self.assertEqual(str(row["user_id"]), str(USER_ID))
        self.assertEqual(sorted(row.keys()), ["status", "user_id"])

    def test_repeated_failures_are_throttled_by_the_database(self):
        """Cinco falhas na janela e a origem recebe `throttled` com espera."""
        from fastapi import HTTPException

        email = f"throttle-{uuid.uuid4().hex}@example.invalid"
        source = _next_source()
        for _ in range(5):
            with self.assertRaises(HTTPException) as denied:
                self._login(email, "senha-errada", source=source)
            self.assertEqual(denied.exception.status_code, 401)

        with self.assertRaises(HTTPException) as blocked:
            self._login(email, "senha-errada", source=source)
        self.assertEqual(blocked.exception.status_code, 429)
        headers = blocked.exception.headers or {}
        self.assertIn("Retry-After", headers)
        self.assertGreater(int(headers["Retry-After"]), 0)

        # Outro endereço, mesma origem: o bloqueio é do titular, não da origem.
        with self.assertRaises(HTTPException) as other_email:
            self._login(f"outro-{uuid.uuid4().hex}@example.invalid", "senha-errada", source=source)
        self.assertEqual(other_email.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()

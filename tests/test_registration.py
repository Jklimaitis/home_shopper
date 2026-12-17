#!/usr/bin/env python3
"""Cadastro com confirmação de e-mail (db/031) contra banco de verdade.

O que este arquivo prova -- nao por duplo, mas pelo caminho de producao
(`api/database.py` de verdade, conexao como `hs_app`, RLS ligada):

* cadastro cria `users` + `user_credentials` e deixa `email_verified_at` NULL;
* o token vai para a tabela so como SHA-256 (a coluna nao guarda o valor claro);
* login com senha certa e e-mail nao confirmado devolve 403, nao 200 nem 401;
* o token confirma uma vez; o segundo clique nao vira erro;
* token vencido responde 410 e nao confirma a conta;
* cadastro com e-mail existente responde igual (202) e o e-mail enviado muda;
* senha curta e recusada com 422;
* o limite por origem (5/h) vira 429;
* `hs_app` nao consegue ler `email_verification` direto.

Cada teste cria a propria conta e usa a propria origem: o limite de cadastro e
por origem e um teste nao pode consumir a cota do outro.

Requer `HS_INGEST_TEST_DSN` (prefixo `hs_ingest_test_`) com a cadeia `db/*.sql`
aplicada, incluindo `db/031`. A senha do papel e concessao do banco descartavel,
como no teste do login.
"""
from __future__ import annotations

import hashlib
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
from fastapi import HTTPException

ROOT = Path(__file__).resolve().parent.parent
API_DIR = ROOT / "api"
sys.path.insert(0, str(ROOT))

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
APP_ROLE_PASSWORD = "ci_registration_test"

SUFFIX = uuid.uuid4().hex[:10]
PASSWORD = "senha-de-cadastro-123"

# Origens distintas por teste: a rede de documentação IPv6 (RFC 3849), com um
# prefixo /48 derivado do SUFFIX (aleatório a cada processo). O contador recomeça
# em 1 a cada execução, então sem o prefixo a passada seguinte no mesmo banco
# herdaria a cota de cadastro/logins (5/h por origem) que a anterior gastou.
_sources = itertools.count(1)


def _next_source() -> str:
    return f"2001:db8:{SUFFIX[:4]}:{next(_sources)}::1"


def _import_like_production(name: str):
    """Importa `api/<name>.py` como o uvicorn faz (sys.path + import)."""
    if str(API_DIR) not in sys.path:
        sys.path.insert(0, str(API_DIR))
    return importlib.import_module(name)


class _Background:
    """Substituto do `BackgroundTasks` do FastAPI: guarda o que seria enviado."""

    def __init__(self) -> None:
        self.tasks: list[tuple[object, dict]] = []

    def add_task(self, func, **kwargs) -> None:
        self.tasks.append((func, kwargs))


class RegistrationTests(unittest.TestCase):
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
        parsed = psycopg2.extensions.parse_dsn(cls.dsn)
        cls.settings["DB_HOST"] = parsed.get("host", "127.0.0.1")
        cls.settings["DB_PORT"] = str(parsed.get("port", 5432))

        with admin:
            with admin.cursor() as cur:
                cur.execute(f"ALTER ROLE hs_app PASSWORD '{APP_ROLE_PASSWORD}'")
        admin.close()

        with patch.dict(os.environ, cls.settings, clear=False):
            cls.database = _import_like_production("database")
            cls.main = _import_like_production("main")

    # ── utilitários ────────────────────────────────────────────────────────
    def _request(self, source: str):
        return types.SimpleNamespace(
            client=types.SimpleNamespace(host=source), headers={}
        )

    def _invite(self, email: str | None = None, *, days: int = 7) -> str:
        """Emite um convite pelo banco e devolve o código (o banco guarda só o hash)."""
        code = f"convite-{uuid.uuid4().hex}"
        self._admin_query(
            "SELECT app.create_registration_invite(%s, %s, %s, %s::interval)",
            (self._fingerprint(code), email, "teste", f"{days} days"),
        )
        return code

    def _register(self, *, email: str, password: str = PASSWORD,
                  name: str = "Titular do cadastro", source: str | None = None,
                  invite: str | None = None):
        background = _Background()
        # Sem convite explícito, emite um para este e-mail: o cadastro é fechado.
        if invite is None:
            invite = self._invite(email)
        data = self.main.RegisterRequest(
            name=name, email=email, password=password, invite=invite or None
        )
        with patch.dict(os.environ, self.settings, clear=False):
            result = self.main.register(
                data, self._request(source or _next_source()), background
            )
        return result, background

    def _new_account(self, tag: str) -> tuple[str, str]:
        """Cadastra uma conta nova e devolve (email, token do link enviado)."""
        email = f"{tag}-{uuid.uuid4().hex[:8]}-{SUFFIX}@example.invalid"
        _, background = self._register(email=email)
        return email, self._token_from(background, "send_verification_email")

    def _verify(self, token: str):
        with patch.dict(os.environ, self.settings, clear=False):
            return self.main.verify_email(self.main.VerifyEmailRequest(token=token))

    def _login(self, email: str, password: str = PASSWORD):
        data = self.main.LoginRequest(email=email, password=password)
        with patch.dict(os.environ, self.settings, clear=False):
            return self.main.login(data, self._request(_next_source()))

    def _admin_query(self, sql: str, params=()):
        conn = psycopg2.connect(self.dsn)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall() if cur.description else []
            conn.commit()
            return rows
        finally:
            conn.close()

    def _verified_at(self, email: str):
        rows = self._admin_query(
            "SELECT email_verified_at FROM users WHERE lower(email) = lower(%s)", (email,)
        )
        self.assertEqual(len(rows), 1, f"usuário {email} não existe")
        return rows[0][0]

    def _token_from(self, background: _Background, function_name: str) -> str:
        for func, kwargs in background.tasks:
            if getattr(func, "__name__", "") == function_name:
                self.assertIn("token", kwargs, "tarefa de e-mail sem token")
                return kwargs["token"]
        self.fail(f"nenhuma tarefa {function_name} enfileirada")

    # ── fluxo principal ────────────────────────────────────────────────────
    def test_01_register_creates_unverified_account_and_stores_only_the_fingerprint(self):
        email = f"cria-{SUFFIX}@example.invalid"
        result, background = self._register(email=email)

        self.assertEqual(result, {"status": "pending_verification"})
        self.assertEqual(len(background.tasks), 1, "cadastro deve enfileirar um e-mail")
        token = self._token_from(background, "send_verification_email")

        rows = self._admin_query(
            "SELECT u.email_verified_at, (SELECT count(*) FROM user_credentials uc"
            " WHERE uc.user_id = u.id) FROM users u WHERE lower(u.email) = lower(%s)",
            (email,),
        )
        self.assertEqual(len(rows), 1, "usuário não foi criado")
        self.assertIsNone(rows[0][0], "conta nova não pode nascer verificada")
        self.assertEqual(rows[0][1], 1, "credencial não foi criada")

        stored = self._admin_query(
            "SELECT token_fingerprint FROM email_verification ev"
            " JOIN users u ON u.id = ev.user_id WHERE lower(u.email) = lower(%s)",
            (email,),
        )
        self.assertEqual(len(stored), 1)
        self.assertNotEqual(stored[0][0], token, "o token em claro não pode ir para a tabela")
        self.assertEqual(stored[0][0], self._fingerprint(token))

    def test_02_login_is_refused_until_the_email_is_confirmed(self):
        email, _ = self._new_account("nao-confirmado")
        with self.assertRaises(HTTPException) as ctx:
            self._login(email)
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("onfirme seu e-mail", ctx.exception.detail)

    def test_03_wrong_token_does_not_confirm(self):
        email, _ = self._new_account("token-errado")
        with self.assertRaises(HTTPException) as ctx:
            self._verify("x" * 43)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIsNone(self._verified_at(email))

    def test_04_confirmation_activates_the_account_once(self):
        email, token = self._new_account("ativa")

        self.assertEqual(self._verify(token), {"status": "verified"})
        self.assertIsNotNone(self._verified_at(email), "e-mail não foi marcado como confirmado")

        # Segundo clique no mesmo link: a conta continua confirmada, sem erro.
        self.assertEqual(self._verify(token), {"status": "verified"})

        tokens = self._login(email)
        self.assertIn("access_token", tokens)
        self.assertTrue(tokens["access_token"])

    def test_05_register_with_existing_email_answers_the_same_and_warns_the_owner(self):
        email, _ = self._new_account("repetido")

        result, background = self._register(email=email, name="Outro nome")
        self.assertEqual(result, {"status": "pending_verification"})
        names = [getattr(func, "__name__", "") for func, _ in background.tasks]
        self.assertEqual(names, ["send_account_exists_email"])

        rows = self._admin_query(
            "SELECT count(*) FROM users WHERE lower(email) = lower(%s)", (email,)
        )
        self.assertEqual(rows[0][0], 1, "cadastro repetido não pode duplicar conta")

    def test_06_short_password_is_rejected_before_the_database(self):
        with self.assertRaises(HTTPException) as ctx:
            self._register(email=f"curta-{SUFFIX}@example.invalid", password="curta")
        self.assertEqual(ctx.exception.status_code, 422)

    def test_07_expired_token_answers_410_and_keeps_the_account_pending(self):
        email, token = self._new_account("vencido")

        # `ck_email_verification_expiry` exige expires_at > created_at: para
        # simular vencimento, as DUAS datas recuam.
        self._admin_query(
            "UPDATE email_verification"
            "   SET created_at = now() - interval '2 hours',"
            "       expires_at = now() - interval '1 hour'"
            " WHERE token_fingerprint = %s",
            (self._fingerprint(token),),
        )
        with self.assertRaises(HTTPException) as ctx:
            self._verify(token)
        self.assertEqual(ctx.exception.status_code, 410)

        self.assertIsNone(self._verified_at(email), "token vencido não pode confirmar a conta")

    def test_08_registration_is_limited_per_source(self):
        source = _next_source()
        for index in range(5):
            self._register(email=f"limite{index}-{SUFFIX}@example.invalid", source=source)
        with self.assertRaises(HTTPException) as ctx:
            self._register(email=f"limite6-{SUFFIX}@example.invalid", source=source)
        self.assertEqual(ctx.exception.status_code, 429)

    def test_09_app_role_cannot_read_verification_rows(self):
        with patch.dict(os.environ, self.settings, clear=False):
            conn = self.database.get_connection()
        try:
            with self.assertRaises(psycopg2.errors.InsufficientPrivilege):
                with conn.cursor() as cur:
                    cur.execute("SELECT count(*) FROM email_verification")
        finally:
            conn.rollback()
            conn.close()

    # ── convite (db/032) ───────────────────────────────────────────────────
    def test_10_registration_without_invite_is_refused(self):
        with self.assertRaises(HTTPException) as ctx:
            self._register(email=f"sem-convite-{SUFFIX}@example.invalid", invite="")
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("convite", ctx.exception.detail.lower())
        rows = self._admin_query(
            "SELECT count(*) FROM users WHERE lower(email) = lower(%s)",
            (f"sem-convite-{SUFFIX}@example.invalid",),
        )
        self.assertEqual(rows[0][0], 0, "sem convite não pode criar conta")

    def test_11_invite_is_single_use(self):
        email = f"uso-unico-{SUFFIX}@example.invalid"
        invite = self._invite(email)
        result, _ = self._register(email=email, invite=invite)
        self.assertEqual(result, {"status": "pending_verification"})

        with self.assertRaises(HTTPException) as ctx:
            self._register(email=f"outra-{SUFFIX}@example.invalid", invite=invite)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_12_expired_invite_is_refused(self):
        email = f"convite-vencido-{SUFFIX}@example.invalid"
        invite = self._invite(email)
        self._admin_query(
            "UPDATE registration_invite"
            "   SET created_at = now() - interval '3 days',"
            "       expires_at = now() - interval '1 day'"
            " WHERE code_fingerprint = %s",
            (self._fingerprint(invite),),
        )
        with self.assertRaises(HTTPException) as ctx:
            self._register(email=email, invite=invite)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_13_invite_bound_to_another_email_is_refused(self):
        invite = self._invite(f"dona-{SUFFIX}@example.invalid")
        with self.assertRaises(HTTPException) as ctx:
            self._register(email=f"intrusa-{SUFFIX}@example.invalid", invite=invite)
        self.assertEqual(ctx.exception.status_code, 403)

        rows = self._admin_query(
            "SELECT used_at FROM registration_invite WHERE code_fingerprint = %s",
            (self._fingerprint(invite),),
        )
        self.assertIsNone(rows[0][0], "convite recusado não pode ser consumido")

    def test_14_invite_bound_to_the_same_email_in_another_case_is_accepted(self):
        email = f"case-{SUFFIX}@example.invalid"
        invite = self._invite(email.upper())
        result, _ = self._register(email=email, invite=invite)
        self.assertEqual(result, {"status": "pending_verification"})

    # ── util ───────────────────────────────────────────────────────────────
    @staticmethod
    def _fingerprint(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()


if __name__ == "__main__":
    unittest.main()

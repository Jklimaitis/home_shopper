#!/usr/bin/env python3
"""Ciclo de vida da sessao do BFF contra um banco com a cadeia `db/` aplicada.

Por que este arquivo existe
---------------------------
`db/025` cria a infraestrutura de armazenamento da sessao do shell/BFF (P10a):
schema `sess`, papel `hs_session` e a tabela `sess.bff_session`, com acesso
apenas por quatro funcoes (`sess.create`, `sess.resolve`, `sess.destroy`,
`sess.purge_expired`). O contrato aprovado
(`docs/reviews/2026-10-18-p10-session-origin-contract.md`, §4) exige tres
comportamentos que so o banco de verdade prova:

  * sessao valida autentica -- `sess.resolve` devolve o titular confirmado e o
    token guardado;
  * sessao vencida e recusada **na leitura**, sem depender de o expurgo ter
    passado (prazo absoluto, nunca renovado por navegacao);
  * logout apaga a sessao do BFF -- a chave deixa de resolver e nao ha como
    ressuscitar a linha.

Prova tambem a fronteira que o card exige: conectado como `hs_session`, o
dominio de precos (`price_refs`, `price_alerts`, views de preco) e o resto de
`public` sao inalcancaveis, e a propria tabela de sessao nao e legivel
diretamente -- o unico caminho sao as funcoes.

Nada aqui e duplo de banco: as conexoes sao reais, uma como administrador
(para inspecionar o que o papel de sessao nao pode ver) e outra autenticada
como `hs_session`. Um duplo nao teria privilegio nem constraint e nao pegaria
esta classe de defeito.

Requer `HS_INGEST_TEST_DSN` (prefixo `hs_ingest_test_`) com a cadeia `db/*.sql`
aplicada, incluindo `db/025`. A senha do papel e uma concessao do banco
descartavel -- a mesma que a CI faz para as provas de RLS.
"""
from __future__ import annotations

import os
import secrets
import unittest
import uuid

import psycopg2
from psycopg2 import errors

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"

SESSION_ROLE = "hs_session"
TOKEN_BYTES = bytes(range(32))  # bytes opacos, nunca um JWT legivel
DOMAIN_TABLES = (
    "public.price_refs",
    "public.price_alerts",
    "public.staging_receipts",
    "public.purchase_notes",
    "public.line_items",
    "public.user_credentials",
    "public.v_current_prices",
    "public.v_price_window",
)


def _new_key() -> str:
    """Chave opaca no formato aceito pela constraint (43 chars base64url)."""
    return secrets.token_urlsafe(32)


class BffSessionStoreTests(unittest.TestCase):
    """Armazenamento da sessao: ciclo de vida e fronteira de papel."""

    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")

        cls.admin = psycopg2.connect(cls.dsn)
        with cls.admin.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            cls.admin.close()
            raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")

        # A cadeia tem de ter chegado em db/025 -- sem isso o teste nao testa
        # nada e precisa falhar alto, nao passar no vacuo.
        with cls.admin.cursor() as cur:
            cur.execute("SELECT to_regclass('sess.bff_session') IS NOT NULL")
            if not cur.fetchone()[0]:
                cls.admin.close()
                raise RuntimeError("sess.bff_session ausente: aplique db/025 no banco descartavel")

        parsed = psycopg2.extensions.parse_dsn(cls.dsn)
        role_password = secrets.token_urlsafe(24)
        with cls.admin:
            with cls.admin.cursor() as cur:
                cur.execute(
                    f"ALTER ROLE {SESSION_ROLE} PASSWORD %s", (role_password,)
                )

        cls.session_dsn = {
            "host": parsed.get("host", "127.0.0.1"),
            "port": parsed.get("port", "5432"),
            "dbname": parsed.get("dbname", db),
            "user": SESSION_ROLE,
            "password": role_password,
        }
        cls.session = psycopg2.connect(**cls.session_dsn)
        with cls.session.cursor() as cur:
            cur.execute("SELECT current_user")
            if cur.fetchone()[0] != SESSION_ROLE:
                raise RuntimeError(f"conexao nao autenticou como {SESSION_ROLE}")

    @classmethod
    def tearDownClass(cls):
        for name in ("session", "admin"):
            conn = getattr(cls, name, None)
            if conn is not None and not conn.closed:
                conn.close()

    # -- helpers ---------------------------------------------------------

    def _create(self, key, user_id, expires_in_minutes=20, created_minutes_ago=0,
                generation=1):
        with self.session:
            with self.session.cursor() as cur:
                cur.execute(
                    "SELECT sess.create(%s, %s, %s, now() + make_interval(mins => %s), "
                    "                 %s, now() - make_interval(mins => %s))",
                    (key, str(user_id), TOKEN_BYTES, expires_in_minutes,
                     generation, created_minutes_ago),
                )

    def _resolve(self, key):
        with self.session.cursor() as cur:
            cur.execute(
                "SELECT user_id, token_ciphertext, generation, expires_at "
                "  FROM sess.resolve(%s)",
                (key,),
            )
            return cur.fetchall()

    def _destroy(self, key):
        with self.session:
            with self.session.cursor() as cur:
                cur.execute("SELECT sess.destroy(%s)", (key,))
                return cur.fetchone()[0]

    def _admin_count(self, key=None):
        with self.admin.cursor() as cur:
            if key is None:
                cur.execute("SELECT count(*) FROM sess.bff_session")
            else:
                cur.execute(
                    "SELECT count(*) FROM sess.bff_session WHERE session_key = %s",
                    (key,),
                )
            return cur.fetchone()[0]

    # -- fronteira do papel ----------------------------------------------

    def test_session_role_cannot_read_the_price_domain(self):
        """O papel de sessao nao le tabela nem view de preco. Prova real."""
        for table in DOMAIN_TABLES:
            with self.subTest(table=table):
                with self.session.cursor() as cur:
                    with self.assertRaises(errors.InsufficientPrivilege):
                        cur.execute(f"SELECT count(*) FROM {table}")
                self.session.rollback()

    def test_session_role_cannot_read_the_session_table_directly(self):
        """A tabela nao e porta de entrada: so as funcoes alcancam as linhas."""
        with self.session.cursor() as cur:
            with self.assertRaises(errors.InsufficientPrivilege):
                cur.execute("SELECT session_key FROM sess.bff_session")
        self.session.rollback()

    def test_session_role_does_not_resolve_public_names(self):
        """`public` fora do search_path: nome nu nao chega ao dominio."""
        with self.session.cursor() as cur:
            cur.execute("SELECT current_schemas(false)")
            schemas = cur.fetchone()[0]
            cur.execute("SELECT to_regclass('price_refs') IS NULL")
            unresolved = cur.fetchone()[0]
        self.assertNotIn("public", schemas)
        self.assertIn("sess", schemas)
        self.assertTrue(unresolved, "nome nu resolveu tabela de dominio")

    # -- ciclo de vida ----------------------------------------------------

    def test_valid_session_resolves_with_the_confirmed_subject(self):
        key = _new_key()
        user_id = uuid.uuid4()
        try:
            self._create(key, user_id)
            rows = self._resolve(key)
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(str(row[0]), str(user_id))
            self.assertEqual(bytes(row[1]), TOKEN_BYTES)
            self.assertEqual(row[2], 1)
        finally:
            self._destroy(key)

    def test_expired_session_is_refused_even_before_purge(self):
        """Vencida na leitura, mesmo com a linha ainda no banco."""
        key = _new_key()
        # Nasce valida (expires_at > created_at) e esta vencida agora.
        self._create(key, uuid.uuid4(), expires_in_minutes=-5, created_minutes_ago=25)
        try:
            self.assertEqual(self._resolve(key), [],
                             "sessao vencida resolveu: a expiracao deixou de ser imposta na leitura")
            self.assertEqual(self._admin_count(key), 1,
                             "o teste perdeu a premissa: a linha vencida precisa existir sem expurgo")
        finally:
            self._destroy(key)

    def test_logout_deletes_the_session(self):
        key = _new_key()
        self._create(key, uuid.uuid4())
        self.assertTrue(self._destroy(key), "destroy nao apagou a sessao")
        self.assertEqual(self._resolve(key), [], "sessao resolveu depois do logout")
        self.assertEqual(self._admin_count(key), 0, "linha sobreviveu ao logout")
        self.assertFalse(self._destroy(key), "segundo destroy devolveu true")

    def test_purge_removes_only_expired_sessions(self):
        live = _new_key()
        expired = [_new_key(), _new_key()]
        try:
            for key in expired:
                self._create(key, uuid.uuid4(), expires_in_minutes=-5,
                             created_minutes_ago=25)
            self._create(live, uuid.uuid4(), expires_in_minutes=15)
            with self.session:
                with self.session.cursor() as cur:
                    cur.execute("SELECT sess.purge_expired()")
                    purged = cur.fetchone()[0]
            self.assertGreaterEqual(purged, 2)
            self.assertEqual(len(self._resolve(live)), 1, "o expurgo levou a sessao viva")
            for key in expired:
                self.assertEqual(self._admin_count(key), 0)
        finally:
            self._destroy(live)
            for key in expired:
                self._destroy(key)

    # -- o que nao pode ser gravado ---------------------------------------

    def test_a_plaintext_jwt_is_refused_by_the_token_tripwire(self):
        """O registro guarda bytes opacos; token legivel e recusado na escrita."""
        key = _new_key()
        with self.session.cursor() as cur:
            with self.assertRaises(errors.CheckViolation):
                cur.execute(
                    "SELECT sess.create(%s, %s, %s, now() + interval '10 minutes')",
                    (key, str(uuid.uuid4()),
                     b"eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ4In0.c2lnbmF0dXJl"),
                )
        self.session.rollback()
        self.assertEqual(self._admin_count(key), 0)

    def test_the_only_secret_column_in_clear_is_the_opaque_key(self):
        """Estrutura: `session_key` e o unico texto; o token e `bytea`."""
        with self.admin.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type
                  FROM information_schema.columns
                 WHERE table_schema = 'sess' AND table_name = 'bff_session'
                 ORDER BY column_name
                """
            )
            columns = dict(cur.fetchall())
        text_columns = [c for c, t in columns.items() if t == "text"]
        self.assertEqual(text_columns, ["session_key"])
        self.assertEqual(columns["token_ciphertext"], "bytea")
        self.assertNotIn("password_hash", columns)

    def test_a_wrong_key_returns_no_session(self):
        """Sem a chave opaca nao ha sessao: o registro nao e enumeravel."""
        key = _new_key()
        try:
            self._create(key, uuid.uuid4())
            self.assertEqual(self._resolve(_new_key()), [])
            self.assertEqual(self._resolve(key[:40] + "x"), [])
        finally:
            self._destroy(key)


if __name__ == "__main__":
    unittest.main()

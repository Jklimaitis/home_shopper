"""Depósito da sessão do BFF: o único caminho até `sess.bff_session` (db/025).

O papel `hs_session` não tem privilégio nenhum na tabela; recebe `EXECUTE` em
quatro funções `SECURITY DEFINER` com `search_path` fixo:

    sess.create(key, user_id, token, expires_at)
    sess.resolve(key)
    sess.destroy(key)
    sess.purge_expired()

Este módulo é a tradução Python dessas quatro chamadas — nada de SQL livre, nada
de `SELECT *`. A conexão usa DSN próprio (`HOME_SHOPPER_SESSION_DSN`), com o
papel `hs_session`, e não reutiliza a credencial da API (`hs_app`) nem a do dono
do banco. A validade é decidida pelo `expires_at` em toda leitura: linha vencida
não é devolvida nem quando o expurgo ainda não passou.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import psycopg2
import psycopg2.extensions
from django.conf import settings

__all__ = [
    "SessionStoreError",
    "StoredSession",
    "create",
    "destroy",
    "purge_expired",
    "resolve",
]


class SessionStoreError(Exception):
    """O depósito não respondeu. Nunca carrega DSN nem credencial na mensagem."""


@dataclass(frozen=True)
class StoredSession:
    """O que `sess.resolve` devolve para uma chave viva."""

    user_id: str
    ciphertext: bytes
    expires_at: datetime


def _dsn() -> str:
    dsn = getattr(settings, "SESSION_STORE_DSN", "").strip()
    if not dsn:
        raise SessionStoreError("HOME_SHOPPER_SESSION_DSN ausente")
    return dsn


def _connect():
    try:
        return psycopg2.connect(_dsn(), connect_timeout=3)
    except psycopg2.Error as exc:
        # A mensagem do driver não inclui a senha, mas o DSN inteiro não é
        # reimpresso: quem lê o log vê só a classe do erro.
        raise SessionStoreError(f"conexao com o deposito de sessao falhou: {type(exc).__name__}") from None


def create(key: str, user_id: str, ciphertext: bytes, expires_at: datetime) -> None:
    """Cria a sessão. Chave repetida viola a PK: nova autenticação usa chave nova."""
    if not key or not user_id or not ciphertext:
        raise SessionStoreError("sessao incompleta")
    try:
        canonical_user = str(UUID(str(user_id)))
    except (ValueError, TypeError, AttributeError):
        raise SessionStoreError("user_id invalido") from None
    try:
        with _connect() as conn, conn.cursor() as cur:
            # `str`, não `UUID`: psycopg2 não adapta uuid sem registrar o
            # adaptador, e o PostgreSQL converte o texto para `uuid` na chamada.
            cur.execute(
                "SELECT sess.create(%s, %s, %s, %s)",
                (key, canonical_user, psycopg2.Binary(ciphertext), expires_at),
            )
    except (psycopg2.Error, ValueError) as exc:
        raise SessionStoreError(f"create falhou: {type(exc).__name__}") from None


def resolve(key: str) -> StoredSession | None:
    """Sessão viva pela chave opaca. `None` para desconhecida ou vencida."""
    if not key:
        return None
    try:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, token_ciphertext, expires_at FROM sess.resolve(%s)",
                (key,),
            )
            row = cur.fetchone()
    except psycopg2.Error as exc:
        raise SessionStoreError(f"resolve falhou: {type(exc).__name__}") from None
    if row is None:
        return None
    user_id, ciphertext, expires_at = row
    return StoredSession(user_id=str(user_id), ciphertext=bytes(ciphertext), expires_at=expires_at)


def destroy(key: str) -> bool:
    """Logout local: apaga a linha. `True` quando havia o que apagar."""
    if not key:
        return False
    try:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT sess.destroy(%s)", (key,))
            row = cur.fetchone()
    except psycopg2.Error as exc:
        raise SessionStoreError(f"destroy falhou: {type(exc).__name__}") from None
    return bool(row and row[0])


def purge_expired() -> int:
    """Apaga sessões vencidas. Agendado no deploy; a validade não depende dele."""
    try:
        with _connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT sess.purge_expired()")
            row = cur.fetchone()
    except psycopg2.Error as exc:
        raise SessionStoreError(f"purge_expired falhou: {type(exc).__name__}") from None
    return int(row[0]) if row else 0

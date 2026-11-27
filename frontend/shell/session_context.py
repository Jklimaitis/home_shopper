"""Estado da sessão do BFF durante UMA requisição (contexto, não global).

O `api_client` precisa do access token da sessão atual, mas ele é chamado de
dentro das views sem receber `request`. Em vez de repassar o token por todas as
assinaturas (e arriscar um bearer vazar para parâmetro errado), o middleware
resolve a sessão uma vez e a publica neste `ContextVar`. O contexto é limpo no
início de cada requisição; com `gunicorn` síncrono cada requisição tem a sua
cópia, então não existe sessão de um titular na requisição de outro.

`request_reauth()` é o único sinal que sobrevive de dentro do `api_client` até
o middleware: um 401 da API encerra a sessão e a resposta passa a pedir novo
login (contrato §6 / ADR-0007). 403 e 503 não passam por aqui de propósito.
"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime

__all__ = [
    "BffSession",
    "bind",
    "clear",
    "current",
    "current_token",
    "reauth_requested",
    "request_reauth",
]


@dataclass(frozen=True)
class BffSession:
    """Sessão resolvida: chave opaca do cookie, titular, token e vencimento."""

    key: str
    user_id: str
    token: str
    expires_at: datetime


_current: ContextVar[BffSession | None] = ContextVar("bff_session", default=None)
_reauth: ContextVar[bool] = ContextVar("bff_reauth", default=False)


def clear() -> None:
    """Zera o contexto. Chamado no começo de toda requisição."""
    _current.set(None)
    _reauth.set(False)


def bind(session: BffSession) -> None:
    _current.set(session)


def current() -> BffSession | None:
    return _current.get()


def current_token() -> str | None:
    """O access token da sessão vigente, ou `None` sem sessão."""
    session = _current.get()
    return session.token if session is not None else None


def request_reauth() -> None:
    """Marca que a API recusou a credencial (401): a sessão deve morrer."""
    _reauth.set(True)


def reauth_requested() -> bool:
    return _reauth.get()

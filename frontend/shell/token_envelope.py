"""Envelope do access token antes de gravar em `sess.bff_session`.

O banco guarda `token_ciphertext bytea` e recusa o prefixo `eyJ` de um JWT cru
(`ck_bff_session_token_opaque`, db/025). A cifragem é obrigação do BFF — o
banco só oferece o depósito. Aqui ela é simétrica e autenticada (Fernet:
AES-128-CBC + HMAC-SHA256), com a chave vinda de `HOME_SHOPPER_SESSION_KEY`,
que nunca entra no Git, em template, em log ou em resposta.

A chave é rotacionável no nível da aplicação: trocar `HOME_SHOPPER_SESSION_KEY`
invalida todas as sessões vivas (o envelope não abre) e força novo login, que é
o comportamento aceitável para uma sessão de 30 minutos. Não há reencriptação
em produção — o registro vencido é expurgado por `sess.purge_expired()`.
"""
from __future__ import annotations

import base64
import binascii

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

__all__ = ["EnvelopeError", "open_envelope", "seal"]


class EnvelopeError(Exception):
    """Não foi possível cifrar/decifrar: chave ausente, inválida ou envelope ruim."""


def _fernet() -> Fernet:
    key = getattr(settings, "SESSION_ENCRYPTION_KEY", "").strip()
    if not key:
        raise EnvelopeError("HOME_SHOPPER_SESSION_KEY ausente")
    try:
        # Fernet valida o formato: 32 bytes em base64url.
        if len(base64.urlsafe_b64decode(key.encode("ascii"))) != 32:
            raise ValueError("chave com tamanho diferente de 32 bytes")
        return Fernet(key.encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError) as exc:
        raise EnvelopeError("HOME_SHOPPER_SESSION_KEY inválida") from exc


def seal(token: str) -> bytes:
    """Cifra o access token para o registro de sessão."""
    if not isinstance(token, str) or not token:
        raise EnvelopeError("access token vazio")
    return _fernet().encrypt(token.encode("utf-8"))


def open_envelope(blob: bytes) -> str:
    """Decifra o envelope do registro. Falha fechado se a chave mudou."""
    try:
        return _fernet().decrypt(bytes(blob)).decode("utf-8")
    except (InvalidToken, TypeError, ValueError, UnicodeDecodeError) as exc:
        raise EnvelopeError("envelope de sessão inválido") from exc

"""Login e logout do shell/BFF — o único lugar onde nasce uma sessão.

Fluxo do contrato P10 §§3–6, sem atalho:

    POST /auth/login/  -> valida CSRF e campos
                       -> descarta a sessão anterior deste navegador
                       -> POST /login na API (email/senha)
                       -> descarta o refresh token (não é persistido)
                       -> GET /users confirma o titular do access token
                       -> cifra o access token e grava `sess.bff_session`
                       -> cookie opaco `__Host-hs_session` + 303

O navegador nunca recebe o JWT, o refresh, o `user_id` da API ou erro de
upstream. Senha não é guardada, nem no formulário depois da falha. A sessão
dura no máximo 30 minutos (`exp` do token, limitado pelo teto — ADR-0007).
"""
from __future__ import annotations

import base64
import binascii
import json
import secrets
from datetime import datetime, timedelta, timezone

from django.conf import settings
from django.http import HttpResponseRedirect
from django.middleware.csrf import rotate_token
from django.shortcuts import render
from django.utils import timezone as dj_timezone
from django.views.decorators.http import require_http_methods, require_POST

from . import api_client, session_store, token_envelope
from .session_middleware import safe_next_path

__all__ = ["login_view", "logout_view"]

GENERIC_LOGIN_ERROR = "E-mail ou senha incorretos."
UNAVAILABLE_ERROR = "Serviço de login indisponível agora. Tente de novo em instantes."
SESSION_UNAVAILABLE = "O login não está configurado neste ambiente."


def _no_store(response):
    response["Cache-Control"] = "no-store"
    return response


def _decode_exp(token: str) -> float | None:
    """Lê `exp` do JWT **sem** validar assinatura.

    Não é autorização: o token veio da API por loopback e quem o valida é a
    API, a cada chamada. Aqui o `exp` só serve para encurtar a sessão —
    `min(exp, agora + 30 min)` — então uma claim adulterada não consegue
    estender nada além do teto.
    """
    try:
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")))
        exp = payload.get("exp")
        return float(exp) if isinstance(exp, (int, float)) else None
    except (IndexError, ValueError, binascii.Error, UnicodeDecodeError):
        return None


def _deadline(exp: float | None, now: datetime) -> datetime:
    """Vencimento absoluto: `min(exp do token, agora + teto)`, falhando fechado."""
    if exp is None:
        raise ValueError("access token sem exp")
    token_exp = datetime.fromtimestamp(exp, tz=timezone.utc)
    deadline = min(token_exp, now + timedelta(minutes=settings.SESSION_MAX_MINUTES))
    if deadline <= now:
        raise ValueError("access token já expirado")
    return deadline


def _destroy_cookie_session(request) -> None:
    """Descarta a sessão anterior antes de tentar autenticar (contrato §3)."""
    key = request.COOKIES.get(settings.SESSION_COOKIE_NAME, "")
    if not key or not settings.SESSION_ENABLED:
        return
    try:
        session_store.destroy(key)
    except session_store.SessionStoreError:
        pass


def _render_login(request, *, error: str = "", status: int = 200):
    response = render(
        request,
        "pages/login.html",
        {
            "page": {"label": "Entrar"},
            "error": error,
            "next": safe_next_path(request.POST.get("next") or request.GET.get("next")),
            "email": request.POST.get("email", ""),
        },
        status=status,
    )
    return _no_store(response)


@require_http_methods(["GET", "POST"])
def login_view(request):
    if request.method == "GET":
        # Se já existe sessão viva, o formulário ainda aparece: a troca de
        # conta é explícita e o POST descarta a anterior.
        return _render_login(request)

    if not settings.SESSION_ENABLED:
        return _render_login(request, error=SESSION_UNAVAILABLE, status=503)

    email = (request.POST.get("email") or "").strip()
    password = request.POST.get("password") or ""
    # Qualquer tentativa invalida a sessão anterior: conta que falha não
    # devolve os dados da conta que estava aberta.
    _destroy_cookie_session(request)

    if not email or not password:
        rotate_token(request)
        return _render_login(request, error=GENERIC_LOGIN_ERROR)

    try:
        tokens = api_client.login(email=email, password=password)
    except api_client.ApiUnauthorized:
        rotate_token(request)
        return _render_login(request, error=GENERIC_LOGIN_ERROR)
    except api_client.ApiThrottled as exc:
        rotate_token(request)
        message = "Muitas tentativas. Tente novamente em instantes."
        if exc.retry_after:
            message = f"{message} (aguarde {exc.retry_after}s)"
        return _render_login(request, error=message, status=429)
    except api_client.ApiUnavailable:
        rotate_token(request)
        return _render_login(request, error=UNAVAILABLE_ERROR, status=503)

    access = tokens.get("access_token") if isinstance(tokens, dict) else None
    if not isinstance(access, str) or not access:
        rotate_token(request)
        return _render_login(request, error=UNAVAILABLE_ERROR, status=503)

    # O refresh token é descartado aqui, de propósito: não há refresh HTTP no
    # contrato e o BFF não o persiste em lugar nenhum.
    try:
        user_id = api_client.whoami(access)
        deadline = _deadline(_decode_exp(access), dj_timezone.now())
        key = secrets.token_urlsafe(32)
        ciphertext = token_envelope.seal(access)
        session_store.create(key, user_id, ciphertext, deadline)
    except (api_client.ApiError, token_envelope.EnvelopeError, session_store.SessionStoreError, ValueError):
        rotate_token(request)
        return _render_login(request, error=UNAVAILABLE_ERROR, status=503)

    rotate_token(request)
    response = HttpResponseRedirect(safe_next_path(request.POST.get("next")))
    response.status_code = 303
    response.set_cookie(
        settings.SESSION_COOKIE_NAME,
        key,
        max_age=None,          # cookie de sessão: o vencimento real é o expires_at
        path="/",
        secure=True,
        httponly=True,
        samesite="Lax",
    )
    return _no_store(response)


@require_POST
def logout_view(request):
    key = request.COOKIES.get(settings.SESSION_COOKIE_NAME, "")
    if key and settings.SESSION_ENABLED:
        try:
            session_store.destroy(key)
        except session_store.SessionStoreError:
            pass
    response = HttpResponseRedirect(settings.LOGIN_PATH)
    response.status_code = 303
    response.set_cookie(
        settings.SESSION_COOKIE_NAME,
        "",
        max_age=0,
        expires="Thu, 01 Jan 1970 00:00:00 GMT",
        path="/",
        secure=True,
        httponly=True,
        samesite="Lax",
    )
    return _no_store(response)

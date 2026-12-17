"""Login e logout do shell/BFF — o único lugar onde nasce uma sessão.

Fluxo do contrato P10 §§3–6, sem atalho:

    POST /auth/login/  -> valida CSRF e campos
                       -> descarta a sessão anterior deste navegador
                       -> POST /login na API (email/senha)
                       -> lê só `access_token` (a API não emite refresh token, P8=A;
                          campos extras na resposta são ignorados)
                       -> GET /users confirma o titular do access token
                       -> cifra o access token e grava `sess.bff_session`
                       -> cookie opaco `__Host-hs_session` + 303

O navegador nunca recebe o JWT, o `user_id` da API ou erro de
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
from .client_origin import request_client_ip

__all__ = ["login_view", "logout_view", "register_view", "resend_view", "verify_view"]

GENERIC_LOGIN_ERROR = "E-mail ou senha incorretos."
UNVERIFIED_LOGIN_ERROR = (
    "Este e-mail ainda não foi confirmado. Use o link que enviamos ou peça "
    "outro em “Reenviar confirmação”."
)
UNAVAILABLE_ERROR = "Serviço de login indisponível agora. Tente de novo em instantes."
SESSION_UNAVAILABLE = "O login não está configurado neste ambiente."

# Mesmo mínimo do db/031. A checagem aqui é de conveniência (mensagem clara
# antes de chamar a API); a regra que vale é a do banco.
PASSWORD_MIN_LENGTH = 12
GENERIC_REGISTER_SENT = (
    "Se este e-mail puder ser usado, você recebe um link de confirmação em "
    "instantes. Se ele já tiver conta, avisamos o titular por e-mail."
)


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


def _render_login(request, *, error: str = "", status: int = 200, unverified: bool = False):
    response = render(
        request,
        "pages/login.html",
        {
            "page": {"label": "Entrar"},
            "error": error,
            "unverified": unverified,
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
        tokens = api_client.login(email=email, password=password, client_ip=request_client_ip(request))
    except api_client.ApiUnauthorized:
        rotate_token(request)
        return _render_login(request, error=GENERIC_LOGIN_ERROR)
    except api_client.ApiEmailUnverified:
        rotate_token(request)
        return _render_login(request, error=UNVERIFIED_LOGIN_ERROR, unverified=True)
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

    # Só o `access_token` é usado. A API não emite refresh token (P8=A,
    # 2026-12-17) e o BFF ignora qualquer campo extra da resposta do login.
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


# ─── Cadastro e confirmação de e-mail (db/031) ──────────────────────────────
#
# O navegador nunca fala com a API: a tela coleta nome/e-mail/senha, o BFF
# chama `POST /register`, e a resposta é sempre a mesma 202 -- criado ou
# "esse e-mail já tem conta". Quem tem a conta recebe um aviso; quem tentou não
# descobre nada pela tela.


def _render_register(request, *, error: str = "", status: int = 200):
    response = render(
        request,
        "pages/register.html",
        {
            "page": {"label": "Criar conta"},
            "error": error,
            "password_min": PASSWORD_MIN_LENGTH,
            "name": request.POST.get("name", ""),
            "email": request.POST.get("email", ""),
            # O convite chega pelo link (?convite=...); o campo fica editável
            # para quem recebeu o código por outro canal.
            "invite": request.POST.get("invite") or request.GET.get("convite", ""),
        },
        status=status,
    )
    return _no_store(response)


def _render_register_sent(request, *, email: str = "", status: int = 200):
    """Página genérica do pós-cadastro (e do reenvio)."""
    response = render(
        request,
        "pages/register_sent.html",
        {
            "page": {"label": "Confira seu e-mail"},
            "message": GENERIC_REGISTER_SENT,
            "email": email,
        },
        status=status,
    )
    return _no_store(response)


@require_http_methods(["GET", "POST"])
def register_view(request):
    if request.method == "GET":
        return _render_register(request)

    name = (request.POST.get("name") or "").strip()
    email = (request.POST.get("email") or "").strip()
    password = request.POST.get("password") or ""
    confirmation = request.POST.get("password_confirm") or ""
    invite = (request.POST.get("invite") or "").strip()

    if not name or not email or not password:
        return _render_register(request, error="Preencha nome, e-mail e senha.")
    if not invite:
        return _render_register(
            request, error="Informe o código do convite (ele vem no link que você recebeu)."
        )
    if len(password) < PASSWORD_MIN_LENGTH:
        return _render_register(
            request,
            error=f"A senha precisa de pelo menos {PASSWORD_MIN_LENGTH} caracteres.",
        )
    if password != confirmation:
        return _render_register(request, error="As senhas não conferem.")

    try:
        api_client.register(name=name, email=email, password=password, invite=invite,
                            client_ip=request_client_ip(request))
    except api_client.ApiForbidden as exc:
        # 403 é convite ausente, vencido, usado ou de outro e-mail — mesma
        # mensagem de propósito. O texto do servidor já explica o caminho.
        message = exc.detail if isinstance(exc.detail, str) else "O cadastro é por convite."
        return _render_register(request, error=message, status=403)
    except api_client.ApiThrottled as exc:
        message = "Muitos cadastros deste endereço. Tente novamente em instantes."
        if exc.retry_after:
            message = f"{message} (aguarde {exc.retry_after}s)"
        return _render_register(request, error=message, status=429)
    except api_client.ApiInvalidRequest:
        return _render_register(request, error="Confira nome, e-mail e senha.")
    except api_client.ApiUnavailable:
        return _render_register(request, error=UNAVAILABLE_ERROR, status=503)

    return _render_register_sent(request, email=email)


@require_http_methods(["GET", "POST"])
def resend_view(request):
    email = (request.POST.get("email") or request.GET.get("email") or "").strip()

    if request.method == "GET":
        response = render(
            request,
            "pages/resend.html",
            {"page": {"label": "Reenviar confirmação"}, "email": email, "error": ""},
        )
        return _no_store(response)

    if not email:
        response = render(
            request,
            "pages/resend.html",
            {
                "page": {"label": "Reenviar confirmação"},
                "email": "",
                "error": "Informe o e-mail da conta.",
            },
        )
        return _no_store(response)

    try:
        api_client.resend_verification(email=email, client_ip=request_client_ip(request))
    except api_client.ApiThrottled as exc:
        message = "Muitos reenvios deste endereço. Tente novamente em instantes."
        if exc.retry_after:
            message = f"{message} (aguarde {exc.retry_after}s)"
        response = render(
            request,
            "pages/resend.html",
            {"page": {"label": "Reenviar confirmação"}, "email": email, "error": message},
            status=429,
        )
        return _no_store(response)
    except api_client.ApiUnavailable:
        response = render(
            request,
            "pages/resend.html",
            {"page": {"label": "Reenviar confirmação"}, "email": email, "error": UNAVAILABLE_ERROR},
            status=503,
        )
        return _no_store(response)

    return _render_register_sent(request, email=email)


@require_http_methods(["GET"])
def verify_view(request, token: str):
    """Alvo do link do e-mail: confirma o token e mostra o resultado.

    GET porque é um link clicado de e-mail. O efeito (marcar a conta) é do
    token, que só existe naquele link -- não há ação a proteger com CSRF aqui:
    quem tem o token já é o destinatário da mensagem.
    """
    try:
        api_client.verify_email(token=token)
    except api_client.ApiExpiredLink:
        state, message = "expired", "Este link expirou. Peça um novo e-mail de confirmação."
    except api_client.ApiInvalidRequest:
        state, message = "invalid", "Este link não é válido. Confira se copiou o endereço completo."
    except api_client.ApiUnavailable:
        state, message = "unavailable", UNAVAILABLE_ERROR
    else:
        state, message = "verified", "E-mail confirmado. Sua conta está ativa."

    response = render(
        request,
        "pages/verify_result.html",
        {
            "page": {"label": "Confirmação de e-mail"},
            "state": state,
            "message": message,
        },
        status=503 if state == "unavailable" else 200,
    )
    return _no_store(response)

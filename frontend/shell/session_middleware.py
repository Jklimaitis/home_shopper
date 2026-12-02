"""Middleware da sessão do BFF: resolve o cookie opaco uma vez por requisição.

Responsabilidades, e só estas:

1. ler `__Host-hs_session`, resolver no depósito (`sess.resolve`) e publicar a
   sessão viva no `session_context` para o `api_client`;
2. limpar o contexto no começo de cada requisição — nada de sessão vazando de
   uma requisição para a próxima no mesmo worker;
3. encerrar a sessão quando a API responde 401 (`request_reauth`), apagar a
   linha e remover o cookie;
4. exigir login nas telas pessoais quando a sessão está habilitada (produção),
   com destino relativo allowlistado — sem `next` externo, sem esquema.

Não autentica senha, não guarda token em cookie e não cria sessão para
visitante anônimo: a linha em `sess.bff_session` só nasce no POST de login.
"""
from __future__ import annotations

from urllib.parse import quote

from django.conf import settings
from django.http import HttpResponse, HttpResponseRedirect

from . import session_context, session_store
from .token_envelope import EnvelopeError, open_envelope

__all__ = ["BffSessionMiddleware", "safe_next_path"]

# Caminhos que não exigem sessão. `/static/` sai antes no WhiteNoise, mas a
# lista explícita evita depender da ordem dos middlewares.
_PUBLIC_PREFIXES = (
    "/static/",
    "/auth/login/",
    "/auth/logout/",
    # Cadastro e confirmação (db/031) acontecem antes de existir sessão. O
    # prefixo de register cobre também `/auth/register/resend/`.
    "/auth/register/",
    "/auth/verify/",
)


def safe_next_path(value: str | None) -> str:
    """Destino pós-login: caminho relativo do próprio host, ou `/`.

    Recusa `//host`, `http://...`, barra invertida e qualquer coisa que não
    comece com uma única `/`. É a allowlist do contrato §3: relativo e sem
    esquema, para o login não virar redirecionador aberto.
    """
    if not value or not isinstance(value, str):
        return "/"
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    if value.startswith(settings.LOGIN_PATH):
        return "/"
    return value


def _clear_session_cookie(response) -> None:
    """`Set-Cookie` de remoção, sem `Domain` (exigência de `__Host-`)."""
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


def _sets_session_cookie(response) -> bool:
    """A view já entregou um cookie de sessão novo nesta resposta?"""
    try:
        return settings.SESSION_COOKIE_NAME in response.cookies
    except (AttributeError, TypeError):
        # Resposta sem `cookies` (dublê de teste) não declara sessão nova.
        return False


def terminate_streaming_session() -> None:
    """Encerra a sessão quando o 401 chega DEPOIS de o corpo começar.

    Na renderização progressiva o `get_response` do middleware termina antes de
    o gerador chamar a API; um 401 ali não consegue mais trocar o status nem
    apagar o cookie. Apagar a linha do depósito é o que dá para fazer, e é o que
    importa: a próxima requisição resolve a chave como inexistente e manda para
    o login em vez de insistir numa sessão morta.
    """
    session = session_context.current()
    if session is None:
        return
    try:
        session_store.destroy(session.key)
    except session_store.SessionStoreError:
        pass


def _login_redirect(request) -> HttpResponseRedirect:
    target = settings.LOGIN_PATH
    wanted = request.get_full_path() if request.method in ("GET", "HEAD") else ""
    safe = safe_next_path(wanted) if wanted else "/"
    if safe != "/":
        target = f"{target}?next={quote(safe, safe='/')}"
    response = HttpResponseRedirect(target)
    response.status_code = 303
    return response


class BffSessionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        session_context.clear()
        request.bff_session = None
        request.session_expired = False
        request.session_store_error = False

        key = request.COOKIES.get(settings.SESSION_COOKIE_NAME, "")
        store_unavailable = False
        if settings.SESSION_ENABLED and key:
            try:
                stored = session_store.resolve(key)
            except session_store.SessionStoreError:
                # Depósito fora: falha fechado (negamos a tela pessoal), mas NÃO
                # é sessão expirada e NÃO apagamos o cookie — ele pode estar
                # ótimo, e apagá-lo por indisponibilidade forçaria novo login
                # quando o banco voltasse (contrato §6/§7; ADR-0007).
                stored = None
                store_unavailable = True
                request.session_store_error = True
            if stored is None:
                if not store_unavailable:
                    request.session_expired = True
            else:
                try:
                    token = open_envelope(stored.ciphertext)
                except EnvelopeError:
                    token = ""
                if token:
                    session = session_context.BffSession(
                        key=key,
                        user_id=stored.user_id,
                        token=token,
                        expires_at=stored.expires_at,
                    )
                    request.bff_session = session
                    session_context.bind(session)
                else:
                    request.session_expired = True

        # Depósito indisponível: as telas pessoais respondem 503 (tente de novo),
        # nunca "faça login" — indisponibilidade não é sessão expirada, e o cookie
        # é preservado para continuar a mesma sessão quando o banco voltar.
        if request.session_store_error and not request.path_info.startswith(_PUBLIC_PREFIXES):
            response = HttpResponse(
                "Serviço de sessão indisponível. Tente de novo em instantes.", status=503
            )
            response["Cache-Control"] = "no-store"
            return response

        # Sessão habilitada = caminho de produção: tela pessoal sem sessão pede
        # login antes de qualquer chamada à API. No preview (sem DSN) as telas
        # continuam abertas com o token de ambiente.
        if (
            settings.SESSION_ENABLED
            and request.bff_session is None
            and not request.path_info.startswith(_PUBLIC_PREFIXES)
        ):
            response = _login_redirect(request)
            if key:
                _clear_session_cookie(response)
            return response

        response = self.get_response(request)

        if request.session_expired or session_context.reauth_requested():
            if settings.SESSION_ENABLED and key:
                try:
                    session_store.destroy(key)
                except session_store.SessionStoreError:
                    pass
            # O POST de login chega com a chave ANTIGA no cookie e a view cria a
            # nova na mesma resposta. Limpar aqui apagaria justamente o cookie
            # recém-criado, e a pessoa cairia de volta no formulário.
            if _sets_session_cookie(response):
                return response
            _clear_session_cookie(response)
            if session_context.reauth_requested() and response.status_code < 400:
                response = _login_redirect(request)
                _clear_session_cookie(response)
        return response

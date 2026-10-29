"""Regras de expiração da sessão do BFF (contrato P10, §§4 e 6).

O shell Django/BFF **não está neste repositório**: aterrissar o pacote FE-001 é
decisão separada e, nesta rodada, não autorizada. O que existe aqui é a parte
normativa e testável do contrato aprovado:

* o teto de vida de uma sessão criada a partir de um access token;
* quando a sessão vence, sem depender de job de limpeza;
* o que cada status da API significa para a sessão (401 pede novo login; 403 e
  503 **não** apagam identidade), conforme a tabela da §6.

Nada aqui fala HTTP, Django ou banco: são decisões puras, para que o BFF aplique
o mesmo contrato e para que a divergência apareça em teste, não em produção.
Quem emite o ``Set-Cookie`` é o BFF; este módulo entrega a decisão e o valor do
cabeçalho de remoção do cookie opaco.

Decisão aplicável: P10(b) aceita em DEC-HS-FRONTEND-20261029-01 r1. O logout é
local e não revoga JWT copiado nem outras sessões; o limite residual é a janela
de ``ACCESS_TOKEN_MAX_MINUTES``. Ver ``docs/adr/0007-...``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

# O cookie é ``__Host-``: Secure, Path=/ e SEM Domain. Este nome não pode mudar
# sem alterar o contrato de origem/sessão.
SESSION_COOKIE_NAME = "__Host-hs_session"

# Destino do novo login. Relativo e allowlisted no BFF (contrato §3).
LOGIN_PATH = "/auth/login/"
REAUTH_NOTICE = "Sessão expirada. Entre novamente."

# Teto da sessão do BFF, espelhando o `exp` do access token (P10(b)).
# Repetido de propósito em relação a `api/auth.py`: o teste
# `test_session_ceiling_matches_api_access_token_ttl` amarra os dois e falha se
# alguém mudar um lado só.
ACCESS_TOKEN_MAX_MINUTES = 30

# Ações para o BFF. Nomes estáveis: não são status HTTP nem texto de tela.
REAUTHENTICATE = "reauthenticate"
FORBIDDEN = "forbidden"
NOT_FOUND = "not_found"
INVALID_INPUT = "invalid_input"
UNAVAILABLE = "unavailable"
OK = "ok"


@dataclass(frozen=True)
class Decision:
    """O que o BFF faz com a sessão depois de um status da API."""

    action: str
    clear_session: bool
    redirect_to: str | None = None
    notice: str | None = None
    retry: bool = False


def decide(status_code: int) -> Decision:
    """Traduz o status da API na ação sobre a sessão do BFF (contrato §6).

    Só 401 encerra a sessão: é o sinal de access token vencido/inválido, e a
    mitigação de P10(b) é justamente pedir novo login em vez de renovar.
    403 (sem permissão) e 5xx/503 (indisponibilidade) preservam a identidade —
    apagar a sessão por 503 trocaria "tente de novo" por "faça login de novo",
    e apagar por 403 esconderia um problema de autorização.
    """
    if not isinstance(status_code, int) or isinstance(status_code, bool):
        raise ValueError("status HTTP deve ser inteiro")
    if 200 <= status_code < 300:
        return Decision(OK, clear_session=False)
    if status_code == 401:
        return Decision(
            REAUTHENTICATE, clear_session=True, redirect_to=LOGIN_PATH, notice=REAUTH_NOTICE,
        )
    if status_code == 403:
        return Decision(FORBIDDEN, clear_session=False)
    if status_code == 404:
        return Decision(NOT_FOUND, clear_session=False)
    if 400 <= status_code < 500:
        # 400/422 e demais erros de entrada: a sessão continua válida.
        return Decision(INVALID_INPUT, clear_session=False)
    if status_code >= 500:
        return Decision(UNAVAILABLE, clear_session=False, retry=True)
    raise ValueError(f"status HTTP fora de faixa: {status_code}")


def cleared_session_cookie_header() -> str:
    """Valor de ``Set-Cookie`` que remove o cookie opaco da sessão.

    Sem ``Domain`` (exigência de ``__Host-``), sem valor e com ``Max-Age=0``:
    o navegador descarta o cookie na resposta que pede novo login.
    """
    return (
        f"{SESSION_COOKIE_NAME}=; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT; "
        "Path=/; Secure; HttpOnly; SameSite=Lax"
    )


def session_deadline(
    access_exp: float | int | None,
    issued_at: datetime,
    max_minutes: int = ACCESS_TOKEN_MAX_MINUTES,
) -> datetime:
    """Vencimento absoluto da sessão do BFF criada em ``issued_at``.

    Regras do contrato §4.4:
    * nunca além do ``exp`` do access token — a API é a autoridade final;
    * nunca além do teto de 30 minutos, mesmo que o ``exp`` alegue mais (relógio
      errado, claim adulterada, política alterada em um lado só);
    * sem ``exp`` válido, falha fechado (``ValueError``) em vez de criar sessão.
    """
    if not isinstance(issued_at, datetime) or issued_at.tzinfo is None:
        raise ValueError("issued_at deve ser datetime com timezone")
    if isinstance(access_exp, bool) or not isinstance(access_exp, (int, float)):
        raise ValueError("sessão exige exp válido do access token")
    issued = issued_at.astimezone(timezone.utc)
    token_exp = datetime.fromtimestamp(float(access_exp), tz=timezone.utc)
    deadline = min(token_exp, issued + timedelta(minutes=max_minutes))
    if deadline <= issued:
        raise ValueError("access token já expirado: não criar sessão")
    return deadline


def is_session_expired(deadline: datetime, now: datetime) -> bool:
    """Expiração imposta na leitura, não só pelo job de limpeza (§4.7)."""
    if deadline.tzinfo is None or now.tzinfo is None:
        raise ValueError("comparação de expiração exige timezone")
    return now >= deadline

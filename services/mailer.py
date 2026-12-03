"""Envio dos e-mails de conta (confirmação de cadastro).

Por que existe
--------------
O cadastro precisa mandar um link de confirmação. O transporte é escolha de
ambiente, não de código: o mesmo `send()` serve para a máquina de
desenvolvimento (arquivo/log) e para o servidor (SMTP).

Backends (`MAIL_BACKEND`)
-------------------------
* ``file``    -- grava cada mensagem como ``.eml`` em ``MAIL_DIR`` (0700/0600).
                 É o padrão de desenvolvimento: dá para abrir o link sem
                 configurar provedor nenhum.
* ``console`` -- escreve cabeçalhos e corpo no log. Para teste e para quando só
                 se quer ver a mensagem.
* ``smtp``    -- ``SMTP_HOST``/``SMTP_PORT``/``SMTP_USER``/``SMTP_PASSWORD``,
                 ``MAIL_FROM`` e ``SMTP_TLS`` em ``starttls`` (587), ``ssl``
                 (465) ou ``none``.

Regras
------
* **Nunca levanta.** Falha de e-mail não pode virar erro na resposta de
  cadastro: a resposta é a mesma 202 para todo mundo, e um 500 aqui revelaria
  que o endereço foi aceito. A falha vai para o log do processo, com o tipo da
  exceção -- sem endereço, sem token.
* **O token só existe no corpo.** Não vai para log, nome de arquivo (o arquivo
  é nomeado pelo id da mensagem) nem assunto.
* Texto puro, sem HTML: nada de escapar HTML de nome de pessoa, e nenhum
  cliente de e-mail renderiza tag por engano.
"""
from __future__ import annotations

import logging
import os
import smtplib
import socket
import ssl
import uuid
from email.message import EmailMessage
from pathlib import Path

logger = logging.getLogger(__name__)

__all__ = ["send_verification_email", "send_account_exists_email", "verification_link"]

DEFAULT_APP_URL = "http://127.0.0.1:8000"
DEFAULT_MAIL_DIR = Path.home() / ".local/share/home_shopper/mail"
VERIFICATION_PATH = "/auth/verify/{token}/"


def _setting(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def app_url() -> str:
    """URL pública do shell Django -- a que aparece no link do e-mail.

    Precisa incluir o prefixo quando o app vive sob um path (hub). Configurada
    por ``PUBLIC_APP_URL``; o padrão serve só para desenvolvimento local.
    """
    return _setting("PUBLIC_APP_URL", DEFAULT_APP_URL).rstrip("/")


def verification_link(token: str) -> str:
    return f"{app_url()}{VERIFICATION_PATH.format(token=token)}"


def _from_address() -> str:
    return _setting("MAIL_FROM", "home_shopper <no-reply@localhost>")


def _build(to_email: str, subject: str, body: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = _from_address()
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)
    return message


def _deliver_file_to_dir(message: EmailMessage) -> None:
    directory = Path(_setting("MAIL_DIR", str(DEFAULT_MAIL_DIR)))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    path = directory / f"{uuid.uuid4().hex}.eml"
    path.write_bytes(bytes(message))
    os.chmod(path, 0o600)


def _first_ipv4(host: str) -> str | None:
    """Primeiro endereço IPv4 do host.

    O IPv6 desta rede cai no meio do handshake de vez em quando — Gmail aceita
    a conexão e desconecta antes do `EHLO`. Preferir IPv4 explicitamente evita
    esse caminho sem mexer na resolução do sistema.
    """
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return None
    return infos[0][4][0] if infos else None


TLS_MODES = ("starttls", "ssl", "none")


def _normalize_tls_mode(value: str) -> str:
    """Modo de TLS explícito: `starttls`, `ssl` ou `none`.

    Valor desconhecido é erro de configuração e tem de falhar, nunca virar
    conexão em claro por omissão -- a mensagem leva token de confirmação.
    """
    normalized = (value or "").strip().lower()
    if normalized not in TLS_MODES:
        raise RuntimeError("SMTP_TLS invalido: use starttls, ssl ou none")
    return normalized


def _connect_smtp(host: str, port: int, *, mode: str, timeout: int = 20):
    """Abre a conexão SMTP e, quando o modo é `starttls`, já negocia o TLS.

    Devolve o servidor pronto para `login`. Levanta a exceção original com
    contexto de qual etapa falhou.
    """
    context = ssl.create_default_context()

    if mode == "ssl":
        return smtplib.SMTP_SSL(host, port, context=context, timeout=timeout)

    ipv4 = _first_ipv4(host)
    server = smtplib.SMTP(timeout=timeout)
    try:
        # `connect` sobrescreve `_host` com o que recebe; restaurar depois
        # mantém o nome do host como SNI, que é o que o certificado cobre.
        server.connect(ipv4 or host, port)
        server._host = host
        server.ehlo()
        if mode == "starttls":
            server.starttls(context=context)
            server.ehlo()
    except Exception:
        try:
            server.close()
        except Exception:  # noqa: BLE001 - fechar já quebrado não pode mascarar a causa
            pass
        raise
    return server


def _deliver_smtp(message: EmailMessage) -> None:
    host = _setting("SMTP_HOST")
    if not host:
        raise RuntimeError("SMTP_HOST nao configurado")
    port = int(_setting("SMTP_PORT", "587"))
    user = _setting("SMTP_USER")
    password = _setting("SMTP_PASSWORD")
    mode = _normalize_tls_mode(_setting("SMTP_TLS", "starttls"))

    with _connect_smtp(host, port, mode=mode) as server:
        if user:
            server.login(user, password)
        server.send_message(message)


BACKENDS = ("smtp", "file", "console")


def _send(message: EmailMessage) -> bool:
    backend = _setting("MAIL_BACKEND", "file").lower()
    try:
        if backend == "smtp":
            _deliver_smtp(message)
        elif backend == "file":
            _deliver_file_to_dir(message)
        elif backend == "console":
            # Cabeçalho só: o corpo carrega o token de confirmação e não pode
            # ir para arquivo de log (regra do próprio módulo).
            logger.info("mail (console) subject=%s", message["Subject"])
        else:
            logger.error("MAIL_BACKEND desconhecido: %s (use smtp, file ou console)", backend)
            return False
        return True
    except Exception as exc:  # noqa: BLE001 -- falha de e-mail não derruba cadastro
        logger.error("falha ao enviar e-mail (backend=%s): %s", backend, type(exc).__name__)
        return False


def send_verification_email(*, to_email: str, name: str, token: str) -> bool:
    """Link de confirmação da conta. Devolve False em falha, sem levantar."""
    greeting = name.strip() or "olá"
    body = (
        f"Olá, {greeting}.\n\n"
        "Confirme seu e-mail para ativar a conta do home_shopper:\n\n"
        f"{verification_link(token)}\n\n"
        "O link vale por 24 horas e só pode ser usado uma vez.\n"
        "Se você não pediu este cadastro, ignore esta mensagem.\n"
    )
    return _send(_build(to_email, "Confirme seu e-mail — home_shopper", body))


def send_account_exists_email(*, to_email: str, name: str) -> bool:
    """Aviso para quem tentou cadastrar um e-mail que já tem conta.

    A resposta HTTP do cadastro é a mesma nos dois casos (202). Este e-mail é o
    que impede a pessoa de ficar sem explicação -- e ele vai para o dono da
    conta, não para quem tentou.
    """
    greeting = name.strip() or "olá"
    body = (
        f"Olá, {greeting}.\n\n"
        "Alguém tentou criar uma conta no home_shopper com este e-mail, mas ele "
        "já está cadastrado.\n\n"
        "Se foi você e esqueceu a senha, entre com a senha que já usa.\n"
        "Se não foi você, nenhuma ação é necessária: nada mudou na sua conta.\n"
    )
    return _send(_build(to_email, "Tentativa de cadastro — home_shopper", body))

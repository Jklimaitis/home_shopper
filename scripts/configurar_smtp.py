#!/usr/bin/env python3
"""Configura o envio de e-mail por SMTP no `.env` do servidor (sem eco).

Por que existe
--------------
A senha de app do Gmail é uma credencial: ela não passa por chat, não vai para
o histórico do shell e não pode aparecer no `ps`. Este script lê o endereço e a
senha por `getpass` (sem eco, sem histórico), reescreve **só** as chaves de
e-mail do `.env` (preservando as demais, byte a byte), mantém o arquivo em 0600
e faz um envio de teste antes de deixar o serviço usar o caminho novo.

Recusa a rodar sem terminal interativo (TTY) — um prompt sem eco num pipe não
protege nada.

Uso (no servidor)
-----------------
    python scripts/configurar_smtp.py                 # pergunta endereço e senha
    python scripts/configurar_smtp.py --test-only     # só testa a configuração atual

Antes de rodar: ative a verificação em duas etapas na conta Google e crie uma
"Senha de app" (Conta Google → Segurança → Senhas de app).
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import smtplib
import ssl
import sys
from email.message import EmailMessage
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
# Executado como `python scripts/configurar_smtp.py`, o interpretador coloca
# `scripts/` no sys.path -- não a raiz do repositório. Sem esta linha,
# `import services.mailer` falha com ModuleNotFoundError.
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

ENV_PATH = _ROOT / ".env"

SMTP_KEYS = ("MAIL_BACKEND", "SMTP_HOST", "SMTP_PORT", "SMTP_TLS",
             "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

from services.mailer import _connect_smtp  # noqa: E402  (depende do sys.path acima)


def _read_env() -> list[str]:
    return ENV_PATH.read_text(encoding="utf-8").splitlines()


def _write_env(lines: list[str], values: dict[str, str]) -> None:
    """Substitui/insere as chaves de e-mail preservando as demais linhas."""
    remaining = dict(values)
    out: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line else None
        if key in remaining:
            out.append(f"{key}={remaining.pop(key)}")
        else:
            out.append(line)
    if remaining:
        if out and out[-1].strip():
            out.append("")
        out.append("# Envio de e-mail (cadastro com confirmação) — db/031")
        for key, value in remaining.items():
            out.append(f"{key}={value}")

    ENV_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(ENV_PATH, 0o600)


def _send_test(*, host: str, port: int, mode: str, user: str, password: str,
               sender: str, recipient: str) -> None:
    """Envia uma mensagem de teste pelo MESMO caminho que a API usa.

    Usa `services.mailer._connect_smtp` (IPv4 preferido + STARTTLS) para que o
    teste não aprove uma configuração que a API não consegue usar. Cada etapa é
    nomeada na mensagem de erro, porque "SMTPServerDisconnected" sozinho não diz
    se a conexão caiu antes ou depois do TLS/AUTH.
    """
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = "Teste de envio — home_shopper"
    message.set_content(
        "Se você está lendo isto, o envio de e-mail do home_shopper está "
        "configurado.\n"
    )

    server = None
    try:
        server = _connect_smtp(host, port, mode=mode)
    except Exception as exc:  # noqa: BLE001 - fase de conexão/TLS
        raise RuntimeError(f"conexão/TLS recusada ({type(exc).__name__}: {exc})") from exc

    try:
        try:
            server.login(user, password)
        except smtplib.SMTPAuthenticationError as exc:
            code = exc.smtp_code
            detail = (
                exc.smtp_error.decode("utf-8", "replace")
                if isinstance(exc.smtp_error, bytes)
                else str(exc.smtp_error)
            )
            raise RuntimeError(
                f"login recusado pelo Gmail ({code}: {detail}). "
                "Confira se a senha é a de app (16 letras, exige 2FA) e se o endereço "
                "é o mesmo da conta."
            ) from exc
        except Exception as exc:  # noqa: BLE001 - conexão caiu durante o AUTH
            raise RuntimeError(f"conexão caiu durante o login ({type(exc).__name__})") from exc

        try:
            server.send_message(message)
        except Exception as exc:  # noqa: BLE001 - fase de envio
            raise RuntimeError(f"envio recusado ({type(exc).__name__}: {exc})") from exc
    finally:
        # A conexão é fechada em qualquer desfecho -- inclusive quando o login
        # é recusado, que é o caso mais comum.
        try:
            server.quit()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Configura SMTP no .env do home_shopper.")
    parser.add_argument("--test-only", action="store_true",
                        help="não altera nada; só testa o que já está no .env")
    args = parser.parse_args()

    from dotenv import dotenv_values  # import local: só aqui é necessário

    current = dotenv_values(ENV_PATH)

    if args.test_only:
        required = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD")
        missing = [key for key in required if not current.get(key)]
        if missing:
            print(f"[!] faltando no .env: {', '.join(missing)}")
            return 1
        for attempt in (1, 2):
            try:
                _send_test(
                    host=current["SMTP_HOST"], port=int(current["SMTP_PORT"]),
                    mode=(current.get("SMTP_TLS") or "starttls").lower(),
                    user=current["SMTP_USER"], password=current["SMTP_PASSWORD"],
                    sender=current.get("MAIL_FROM") or current["SMTP_USER"],
                    recipient=current["SMTP_USER"],
                )
                print("[✓] envio de teste aceito pelo servidor SMTP")
                return 0
            except RuntimeError as exc:
                print(f"[!] tentativa {attempt}: {exc}")
        return 1

    if not sys.stdin.isatty():
        print("[!] sem terminal interativo: este script precisa de TTY para ler a senha sem eco")
        return 1

    print("Configuração SMTP (Gmail). Nada é ecoado; o valor não vai para o histórico.")
    user = input("Endereço Gmail completo (ex.: nome@gmail.com): ").strip()
    if not EMAIL_RE.match(user):
        print("[!] endereço inválido")
        return 1
    password = getpass.getpass("Senha de app (16 letras, sem espaços): ").strip().replace(" ", "")
    if len(password) < 16:
        print("[!] a senha de app do Google tem 16 caracteres")
        return 1

    values = {
        "MAIL_BACKEND": "smtp",
        "SMTP_HOST": "smtp.gmail.com",
        "SMTP_PORT": "587",
        "SMTP_TLS": "starttls",
        "SMTP_USER": user,
        "SMTP_PASSWORD": password,
        "MAIL_FROM": f'"home_shopper <{user}>"',
    }

    print("Testando o envio antes de gravar…")
    last_error = None
    for attempt in (1, 2):
        try:
            _send_test(host="smtp.gmail.com", port=587, mode="starttls",
                       user=user, password=password,
                       sender=f"home_shopper <{user}>", recipient=user)
            last_error = None
            break
        except RuntimeError as exc:
            last_error = exc
            print(f"[!] tentativa {attempt} falhou: {exc}")
    if last_error is not None:
        print("[!] nada foi gravado no .env.")
        return 1

    _write_env(_read_env(), values)
    print("[✓] .env atualizado (0600) com MAIL_BACKEND=smtp e credencial do Gmail.")
    print("    Falta reiniciar a API:  systemctl --user restart home-shopper-api.service")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

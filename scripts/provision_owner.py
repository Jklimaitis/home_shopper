#!/usr/bin/env python3
"""Provision a confirmed existing owner; secrets are entered in a private TTY.

This is an administrative CLI, not a public registration endpoint. A private
configuration pins the host, database and UUID. It does not migrate or restore.
"""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from uuid import UUID
import warnings

import psycopg2
from dotenv import dotenv_values, load_dotenv, set_key


def note_state(conn, user_id):
    with conn.cursor() as cur:
        cur.execute("""SELECT count(*), md5(coalesce(string_agg(h, '' ORDER BY h), ''))
            FROM (SELECT md5(row_to_json(n)::text) h FROM purchase_notes n
                  WHERE user_id = %s) rows""", (user_id,))
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("Nao foi possivel conferir o historico")
        return row


def change_owner(conn, user_id, email, password, auth, *, expected_email):
    """Caller owns COMMIT/ROLLBACK. Never replaces an existing credential."""
    if conn.autocommit:
        raise ValueError("A operacao exige transacao")
    UUID(user_id)
    if not isinstance(email, str) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ValueError("E-mail invalido")
    with conn.cursor() as cur:
        cur.execute("SELECT email FROM users WHERE id=%s FOR UPDATE", (user_id,))
        row = cur.fetchone()
        if row is None or row[0] != expected_email:
            raise ValueError("Identidade mudou; nenhuma alteracao autorizada")
        cur.execute("SELECT 1 FROM user_credentials WHERE user_id=%s", (user_id,))
        if cur.fetchone() is not None:
            raise ValueError("A conta ja possui credencial; sobrescrita recusada")
        cur.execute("SELECT 1 FROM users WHERE lower(email)=lower(%s) AND id<>%s", (email, user_id))
        if cur.fetchone() is not None:
            raise ValueError("E-mail ja utilizado; nenhuma alteracao")
        before = note_state(conn, user_id)
        encoded = auth.hash_password(password)
        cur.execute(
            "UPDATE users SET email=%s, email_verified_at=coalesce(email_verified_at, now()) WHERE id=%s",
            (email, user_id),
        )
        if cur.rowcount != 1:
            raise ValueError("Atualizacao nao afetou exatamente o usuario confirmado")
        cur.execute("INSERT INTO user_credentials(user_id,password_hash) VALUES (%s,%s)", (user_id, encoded))
        if cur.rowcount != 1 or note_state(conn, user_id) != before:
            raise ValueError("Falha na preservacao do historico")
    return {"notes_preserved": before[0], "credential_created": True}


def admin_env_candidate(env_path, workdir, user_id):
    """Prepare a private candidate, preserving all other parsed settings."""
    old = dotenv_values(env_path)
    ids = [s.strip() for s in (old.get("CATALOG_ADMIN_USER_IDS") or "").split(",") if s.strip()]
    for value in ids:
        UUID(value)
    if user_id not in ids:
        ids.append(user_id)
    fd, name = tempfile.mkstemp(prefix="admin-env-", dir=workdir)
    with os.fdopen(fd, "wb") as stream:
        stream.write(env_path.read_bytes())
    candidate = Path(name)
    set_key(str(candidate), "CATALOG_ADMIN_USER_IDS", ",".join(ids), quote_mode="always")
    os.chmod(candidate, 0o600)
    new = dotenv_values(candidate)
    if any(new.get(k) != v for k, v in old.items() if k != "CATALOG_ADMIN_USER_IDS"):
        candidate.unlink()
        raise ValueError("O candidato alterou outras configuracoes")
    return candidate


def confirmed_input(label):
    while True:
        first = getpass.getpass(label + " (oculto): ")
        second = getpass.getpass("Confirme " + label.lower() + " (oculto): ")
        if first and first == second:
            return first
        print("Valores vazios ou diferentes. Tente novamente; nao envie os valores ao chat.")


def request(path, *, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request("http://127.0.0.1:8000" + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=12) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="private, previously verified target configuration")
    args = parser.parse_args(argv)
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print("RECUSADO: execute diretamente no terminal interativo, sem pipe ou redirecionamento.")
        return 2
    warnings.simplefilter("error", getpass.GetPassWarning)
    os.umask(0o077)
    cfg = json.loads(Path(args.config).read_text())
    repo = Path(cfg["repo"])
    state_dir = Path(cfg["state_dir"])
    env_path = repo / ".env"
    if socket.gethostname() != cfg["hostname"] or pwd.getpwuid(os.getuid()).pw_name != cfg["os_user"] or os.getuid() == 0:
        print("RECUSADO: host ou usuario Linux incorreto.")
        return 2
    if env_path.stat().st_mode & 0o777 != 0o600:
        print("RECUSADO: permissao do arquivo de ambiente deve ser 0600.")
        return 2
    load_dotenv(env_path, override=True)
    sys.path.insert(0, str(repo / "api"))
    from importlib import import_module
    auth = import_module("auth")
    if os.environ.get("DB_NAME", "home_shopper") != cfg["database"]:
        print("RECUSADO: database diferente do autorizado.")
        return 2
    conn = psycopg2.connect(host=os.environ.get("DB_HOST", "localhost"), port=os.environ.get("DB_PORT", "5432"),
                            dbname=cfg["database"], user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"])
    candidate = None
    committed = False
    commit_attempted = False
    env_installed = False
    backup = state_dir / ("env-before-provision-" + str(time.time_ns()))
    result_file = state_dir / "owner-provision-result.json"
    uid = cfg["owner_id"]
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            database_row = cur.fetchone()
            if database_row is None or database_row[0] != cfg["database"]:
                raise ValueError("Database incorreto")
            cur.execute("SELECT email FROM users WHERE id=%s", (uid,))
            row = cur.fetchone()
            if row is None or row[0] != cfg["expected_email"]:
                raise ValueError("A identidade confirmada mudou; nao repita a operacao")
            cur.execute("SELECT count(*) FROM user_credentials WHERE user_id=%s", (uid,))
            credential_row = cur.fetchone()
            if credential_row is None or credential_row[0] != 0 or note_state(conn, uid)[0] != cfg["expected_notes"]:
                raise ValueError("Estado do usuario diverge do aprovado")
        conn.rollback()
        print("Usuario original e historico confirmados. Nenhum dado sera enviado ao chat.")
        email = confirmed_input("E-mail real")
        password = confirmed_input("Senha")
        if email.rsplit("@", 1)[-1].lower() in {"example.com", "example.invalid"}:
            raise ValueError("Informe o e-mail real, nao o endereco de exemplo")
        shutil.copy2(env_path, backup)
        previous_hash = hashlib.sha256(env_path.read_bytes()).hexdigest()
        candidate = admin_env_candidate(env_path, state_dir, uid)
        result = change_owner(conn, uid, email, password, auth, expected_email=cfg["expected_email"])
        if result["notes_preserved"] != cfg["expected_notes"]:
            raise ValueError("Quantidade de notas diferente da esperada")
        if hashlib.sha256(env_path.read_bytes()).hexdigest() != previous_hash:
            raise ValueError("Ambiente alterado por outro processo; operacao cancelada")
        os.replace(candidate, env_path)
        candidate = None
        env_installed = True
        result_file.write_text(json.dumps({"stage": "commit_requested", **result}, indent=2))
        commit_attempted = True
        conn.commit()
        committed = True
        result_file.write_text(json.dumps({"stage": "account_created_admin_restart_pending", **result}, indent=2))
        runtime = os.environ.copy()
        runtime.setdefault("XDG_RUNTIME_DIR", "/run/user/" + str(os.getuid()))
        runtime.setdefault("DBUS_SESSION_BUS_ADDRESS", "unix:path=" + runtime["XDG_RUNTIME_DIR"] + "/bus")
        restart = subprocess.run(["systemctl", "--user", "restart", "home-shopper-api.service"], env=runtime,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
        if restart.returncode:
            raise RuntimeError("Conta criada; reinicio da API precisa de verificacao")
        for _ in range(40):
            try:
                status, tokens = request("/login", body={"email": email, "password": password})
                if status == 200:
                    break
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(0.4)
        else:
            raise RuntimeError("Conta criada; login precisa de verificacao")
        token = tokens["access_token"]
        if auth.verify_access_token(token) != uid:
            raise RuntimeError("Token nao corresponde a identidade preservada")
        status, profile = request("/users", token=token)
        if status != 200 or profile != [{"id": uid}]:
            raise RuntimeError("Falha na verificacao do perfil")
        status, _ = request("/products", body={}, token=token)
        if status != 422:
            raise RuntimeError("Privilegio Admin nao confirmado")
        status, history = request("/price_refs?limit=1", token=token)
        if status != 200 or not history["data"] or history["data"][0]["user_id"] != uid:
            raise RuntimeError("Falha na verificacao de historico autenticado")
        result_file.write_text(json.dumps({"stage": "complete", **result, "login_http": 200,
                                          "admin_permission_confirmed": True, "history_access_confirmed": True}, indent=2))
        print("CONTA_CONFIGURADA: e-mail e senha cadastrados; identificador original e "
              f"{result['notes_preserved']} notas preservados.")
        print("LOGIN_OK: HTTP 200. ADMIN_OK: permissao de catalogo confirmada. HISTORICO_OK.")
        print("Pode enviar apenas estas mensagens de sucesso ao chat. Nao envie e-mail, senha ou tokens.")
        return 0
    except (ValueError, RuntimeError, OSError, psycopg2.Error, KeyboardInterrupt, getpass.GetPassWarning, subprocess.TimeoutExpired):
        if not committed and not commit_attempted:
            try:
                conn.rollback()
            except psycopg2.Error:
                pass
            if env_installed:
                fd, tmp = tempfile.mkstemp(prefix="env-rollback-", dir=state_dir)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(backup.read_bytes())
                os.chmod(tmp, 0o600)
                os.replace(tmp, env_path)
            print("OPERACAO_CANCELADA: nenhuma conta/credencial foi confirmada. Dados informados nao foram exibidos.")
        else:
            print("ESTADO_PENDENTE: resultado da gravacao/verificacao precisa de conferencia. Nao repita; avise apenas esta mensagem no chat.")
        return 3
    finally:
        conn.close()
        if candidate is not None and candidate.exists():
            candidate.unlink()


if __name__ == "__main__":
    raise SystemExit(main())

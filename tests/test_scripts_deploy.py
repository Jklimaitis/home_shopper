#!/usr/bin/env python3
"""`scripts/deploy.sh` executado de verdade, contra um servidor de mentira.

Achados da validacao de 2026-12-17 que estes testes fixam:

* o gate (guard + suite) rodava DEPOIS do backup/DDL: suite vermelha deixava
  o DDL aplicado em producao;
* a migracao era lida do working tree (`psql < arquivo`): alteracao nao
  commitada ia para producao, e checkout local atras de `origin` quebrava;
* migracao ANTIGA editada (M) entrava no plano e era reaplicada sozinha com
  `--aplicar-migracao` -- a cadeia `db/` nao e reaplicavel por inteiro.

Montagem: um repositorio bare faz o papel de `origin`, um clone e o checkout
do operador. No `PATH` vao `ssh` e `python3` falsos (scripts bash) que anotam
cada chamada num log; o `ssh` responde o HEAD do "servidor" e guarda o stdin
de cada `psql` de DDL. A suite do gate e um `.venv/bin/python` falso no
clone. Nada sai da maquina: sem rede, sem Postgres.
"""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "scripts" / "deploy.sh"

SSH_FALSO = textwrap.dedent("""\
    #!/bin/bash
    # Ultimo argumento = comando remoto. Anota e responde como o servidor.
    cmd="${@: -1}"
    printf 'SSH %s\\n' "$cmd" >> "$FAKE_LOG"
    case "$cmd" in
      *"rev-parse HEAD"*) echo "$FAKE_ATUAL" ;;
      *ON_ERROR_STOP*)    { echo "PSQL-STDIN-INICIO"; cat; echo "PSQL-STDIN-FIM"; } >> "$FAKE_LOG" ;;
      *pg_dump*)          echo "/srv/backups/pre-deploy-falso.dump" ;;
      *"du -h"*)          echo "1K" ;;
      *"SELECT 1"*)       echo 1 ;;
      *is-active*)        echo active ;;
      *curl*)             echo 200 ;;
      *)                  : ;;
    esac
    """)

# `python3` do PATH so e usado pelo deploy para o guard de dados sensiveis.
GUARD_FALSO = textwrap.dedent("""\
    #!/bin/bash
    echo "GUARD $*" >> "$FAKE_LOG"
    exit "${FAKE_GUARD_RC:-0}"
    """)

SUITE_FALSA = textwrap.dedent("""\
    #!/bin/bash
    echo "SUITE $*" >> "$FAKE_LOG"
    [ "${FAKE_SUITE_RC:-0}" = 0 ] || echo "FAILED (failures=1)"
    exit "${FAKE_SUITE_RC:-0}"
    """)


def _executavel(caminho: Path, conteudo: str) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(conteudo)
    caminho.chmod(caminho.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


class DeployShTests(unittest.TestCase):
    """Cada teste monta `origin` com dois pontos: ATUAL (servidor) e ALVO."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        self.home = base / "home"
        self.home.mkdir()
        self.bin = base / "bin"
        _executavel(self.bin / "ssh", SSH_FALSO)
        _executavel(self.bin / "python3", GUARD_FALSO)
        self.chave = base / "chave"
        self.chave.write_text("chave sintetica\n")
        self.log = base / "chamadas.log"
        self.log.write_text("")

        self.origin = base / "origin.git"
        self.work = base / "work"
        self._git(base, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self._git(base, "clone", "-q", str(self.origin), str(self.work))
        self._git(self.work, "checkout", "-q", "-b", "main")
        (self.work / ".gitignore").write_text(".venv/\n")
        self.escrever("db/001_base.sql", "CREATE TABLE stores (id int);\n")
        self.atual = self.commit("base")
        _executavel(self.work / ".venv" / "bin" / "python", SUITE_FALSA)

    # --- montagem -----------------------------------------------------------
    def _env(self) -> dict[str, str]:
        return {
            "PATH": f"{self.bin}:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(self.home),
            "LANG": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Teste", "GIT_AUTHOR_EMAIL": "teste@example.invalid",
            "GIT_COMMITTER_NAME": "Teste", "GIT_COMMITTER_EMAIL": "teste@example.invalid",
        }

    def _git(self, cwd: Path, *args: str) -> str:
        r = subprocess.run(["git", *args], cwd=cwd, env=self._env(), check=True,
                           capture_output=True, text=True)
        return r.stdout.strip()

    def escrever(self, rel: str, conteudo: str) -> None:
        caminho = self.work / rel
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(conteudo)

    def commit(self, msg: str) -> str:
        self._git(self.work, "add", "-A")
        self._git(self.work, "commit", "-q", "-m", msg)
        self._git(self.work, "push", "-q", "origin", "main")
        return self._git(self.work, "rev-parse", "HEAD")

    def deploy(self, *flags: str, suite_rc: int = 0, guard_rc: int = 0):
        env = self._env()
        env.update({
            "DEPLOY_HOST": "operador@servidor-falso.invalid",
            "DEPLOY_KEY": str(self.chave),
            "DEPLOY_DIR": "/srv/home_shopper",
            "DEPLOY_SERVICO": "hs-falso",
            "DEPLOY_SAUDE": "http://127.0.0.1:9/saude",
            "DEPLOY_PG_BIN": "/opt/pg/bin",
            "DEPLOY_PG_LIB": "/opt/pg/lib",
            "DEPLOY_PG_SOCK": "/tmp",
            "FAKE_LOG": str(self.log),
            "FAKE_ATUAL": self.atual,
            "FAKE_SUITE_RC": str(suite_rc),
            "FAKE_GUARD_RC": str(guard_rc),
        })
        r = subprocess.run(["bash", str(DEPLOY), *flags], cwd=self.work, env=env,
                           capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout, r.stderr, self.log.read_text()

    # --- leitura do log -----------------------------------------------------
    @staticmethod
    def eventos(log: str) -> list[str]:
        """Rotulo de cada acao, na ordem em que aconteceu."""
        rotulos = []
        for linha in log.splitlines():
            if linha.startswith("GUARD"):
                rotulos.append("guard")
            elif linha.startswith("SUITE"):
                rotulos.append("suite")
            elif linha.startswith("SSH"):
                if "rev-parse HEAD" in linha:
                    rotulos.append("le_head")
                elif "pg_dump" in linha:
                    rotulos.append("backup")
                elif "ON_ERROR_STOP" in linha:
                    rotulos.append("ddl")
                elif "pull --ff-only" in linha:
                    rotulos.append("pull")
                elif "restart" in linha:
                    rotulos.append("restart")
                else:
                    rotulos.append("ssh_outro")
        return rotulos

    def assertServidorIntocado(self, log: str) -> None:
        eventos = self.eventos(log)
        for proibido in ("backup", "ddl", "pull", "restart"):
            self.assertNotIn(proibido, eventos, f"{proibido} nao podia ter acontecido: {eventos}")

    # --- (a) migracao existente editada -------------------------------------
    def test_migracao_editada_bloqueia_aplicar_migracao_sem_psql(self):
        self.escrever("db/001_base.sql", "CREATE TABLE stores (id int, nome text);\n")
        self.escrever("db/002_nova.sql", "CREATE TABLE units (id int);\n")
        self.commit("edita 001 e cria 002")

        rc, out, err, log = self.deploy("--aplicar-migracao")

        self.assertEqual(rc, 2, out + err)
        self.assertIn("BLOQUEIO", out)
        self.assertIn("M\tdb/001_base.sql", out)
        self.assertIn("nao e reaplicavel por inteiro", out)
        self.assertIn("Nada foi alterado no servidor", out)
        # Nem a 002 (nova) foi aplicada: nada de base num meio-caminho.
        self.assertServidorIntocado(log)
        self.assertNotIn("PSQL-STDIN", log)
        self.assertEqual(self.eventos(log), ["le_head"])

    def test_migracao_editada_sem_flag_tambem_para_e_migracao_aplicada_segue(self):
        self.escrever("db/001_base.sql", "CREATE TABLE stores (id int, nome text);\n")
        self.commit("edita 001")

        rc, out, _, log = self.deploy()
        self.assertEqual(rc, 2)
        self.assertIn("BLOQUEIO", out)
        self.assertServidorIntocado(log)

        # O caminho declarativo continua: o operador ja resolveu o DDL a mao.
        self.log.write_text("")
        rc, out, err, log = self.deploy("--migracao-aplicada")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.eventos(log),
                         ["le_head", "guard", "suite", "pull", "restart", "ssh_outro", "ssh_outro"])
        self.assertNotIn("PSQL-STDIN", log)

    def test_migracao_renomeada_nao_vira_nova_e_bloqueia(self):
        # Sem `--no-renames` o git veria R e a migracao antiga, com nome novo,
        # seria "nova" (A) e reaplicada. Remocao/renome tambem pede revisao.
        self._git(self.work, "mv", "db/001_base.sql", "db/003_base.sql")
        self.commit("renomeia 001")

        rc, out, _, log = self.deploy("--aplicar-migracao")

        self.assertEqual(rc, 2)
        self.assertIn("D\tdb/001_base.sql", out)
        self.assertServidorIntocado(log)

    # --- (b) conteudo vem do commit alvo ------------------------------------
    def test_migracao_nova_aplica_o_conteudo_do_commit_e_nao_o_working_tree(self):
        self.escrever("db/002_nova.sql", "-- versao commitada\nCREATE TABLE units (id int);\n")
        self.commit("cria 002")
        # Edicao local NAO commitada: nao pode ir para producao.
        self.escrever("db/002_nova.sql", "-- versao suja\nDROP TABLE stores;\n")

        rc, out, err, log = self.deploy("--aplicar-migracao")

        self.assertEqual(rc, 0, out + err)
        self.assertIn("alteracoes nao commitadas", err)
        self.assertIn("-- versao commitada", log)
        self.assertNotIn("versao suja", log)
        self.assertNotIn("DROP TABLE", log)
        self.assertEqual(log.count("PSQL-STDIN-INICIO"), 1)

    def test_checkout_local_atras_de_origin_aplica_do_commit_alvo(self):
        self.escrever("db/002_nova.sql", "-- so no origin\nCREATE TABLE units (id int);\n")
        self.commit("cria 002")
        # O operador nao atualizou o checkout: o arquivo nem existe localmente.
        self._git(self.work, "reset", "-q", "--hard", self.atual)
        self.assertFalse((self.work / "db/002_nova.sql").exists())

        rc, out, err, log = self.deploy("--aplicar-migracao")

        self.assertEqual(rc, 0, out + err)
        self.assertIn("-- so no origin", log)

    # --- (c) gate antes de qualquer alteracao -------------------------------
    def test_gate_roda_antes_do_backup_e_do_ddl(self):
        self.escrever("db/002_nova.sql", "CREATE TABLE units (id int);\n")
        self.commit("cria 002")

        rc, out, err, log = self.deploy("--aplicar-migracao")

        self.assertEqual(rc, 0, out + err)
        eventos = self.eventos(log)
        self.assertEqual(eventos[:5], ["le_head", "guard", "suite", "backup", "ssh_outro"])
        self.assertLess(eventos.index("suite"), eventos.index("ddl"))
        self.assertLess(eventos.index("ddl"), eventos.index("pull"))

    def test_suite_vermelha_para_antes_de_qualquer_psql_de_migracao(self):
        self.escrever("db/002_nova.sql", "CREATE TABLE units (id int);\n")
        self.commit("cria 002")

        rc, out, err, log = self.deploy("--aplicar-migracao", suite_rc=1)

        self.assertEqual(rc, 1)
        self.assertIn("suite vermelha", err)
        self.assertEqual(self.eventos(log), ["le_head", "guard", "suite"])
        self.assertNotIn("PSQL-STDIN", log)

    def test_guard_vermelho_para_mesmo_com_so_guard(self):
        self.escrever("db/002_nova.sql", "CREATE TABLE units (id int);\n")
        self.commit("cria 002")

        rc, _, err, log = self.deploy("--aplicar-migracao", "--so-guard", guard_rc=1)

        self.assertEqual(rc, 1)
        self.assertIn("o guard reprovou", err)
        # --so-guard pula so a suite; o guard roda e barra antes do servidor.
        self.assertEqual(self.eventos(log), ["le_head", "guard"])

    # --- (d) dry-run --------------------------------------------------------
    def test_dry_run_mostra_novas_e_editadas_sem_tocar_o_servidor(self):
        self.escrever("db/001_base.sql", "CREATE TABLE stores (id int, nome text);\n")
        self.escrever("db/002_nova.sql", "CREATE TABLE units (id int);\n")
        self.commit("edita 001 e cria 002")

        rc, out, err, log = self.deploy("--dry-run", "--aplicar-migracao")

        self.assertEqual(rc, 0, out + err)
        self.assertIn("dry-run (nada foi alterado)", out)
        self.assertIn("db/002_nova.sql", out)
        self.assertIn("M\tdb/001_base.sql", out)
        self.assertIn("BLOQUEIO", out)
        # So leu o HEAD do servidor; nem o gate roda no dry-run.
        self.assertEqual(self.eventos(log), ["le_head"])

    def test_dry_run_so_com_nova_mostra_o_plano_de_aplicacao(self):
        self.escrever("db/002_nova.sql", "CREATE TABLE units (id int);\n")
        self.commit("cria 002")

        rc, out, _, log = self.deploy("--dry-run", "--aplicar-migracao")
        self.assertEqual(rc, 0)
        self.assertIn("faria: aplicar 1 arquivo(s) de db/", out)
        self.assertNotIn("BLOQUEIO", out)
        self.assertEqual(self.eventos(log), ["le_head"])

        rc, out, _, _ = self.deploy("--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("pararia aqui: migracao pendente e nenhuma flag informada", out)

    def test_so_migracao_nova_sem_flag_continua_bloqueando(self):
        self.escrever("db/002_nova.sql", "CREATE TABLE units (id int);\n")
        self.commit("cria 002")

        rc, out, _, log = self.deploy()

        self.assertEqual(rc, 2)
        self.assertIn("Duas saidas", out)
        self.assertServidorIntocado(log)
        self.assertNotIn("guard", self.eventos(log))


if __name__ == "__main__":
    unittest.main()

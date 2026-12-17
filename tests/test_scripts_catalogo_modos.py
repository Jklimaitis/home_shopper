"""Fluxos completos dos 6 scripts de catálogo que ainda tinham linhas sem execução.

O que esta suíte pina:

* `configurar_smtp` — `main()` com argparse, `--test-only` (sucesso, chaves
  faltando, duas tentativas), recusa sem TTY, validação de endereço/senha,
  gravação do `.env` em 0600 sem vazar a senha, e os ramos de erro de
  `_send_test` (login que cai, envio recusado, `quit()` que falha).
* `derivar_atributos` — leitura do `.env`, chamada ao `psql` via
  `subprocess.run`, geração da planilha com `;`/BOM, observação de eixo vazio
  e o guarda `__main__`.
* `retention_common` — defaults e overrides de usuário/base/prefixo psql,
  montagem do comando (`-t -A -F |` só com `colunas=True`), falha do psql vira
  `Erro` com comando e stderr, e leitura do registro de políticas.
* `varrer_brechas` — leitura das rotas da API e chamadas do BFF em árvore
  fake, as detecções (rota/tela/schema/enum), relatório JSON/MD e `main()`
  com e sem `--quiet`.
* `carregar_brand` — montagem do DSN, leitura dos três CSVs de insumo,
  `--dry-run` (CSV do plano), `--verify`, `--rollback` (com dedupe e sem
  eventos) e o despacho do `main()`.
* `carregar_atributos_bebidas` — variante com marca vazia, linha sem tipo fora
  da carga, `aplicar` escrevendo só eixos preenchidos, `dry_run`, `apply` e o
  `main()` delegando para `_comum.executar_modos`.

Sem banco, sem rede e sem tocar no `.env` ou no catálogo reais: conexões são
substituídas e os arquivos vivem em `TemporaryDirectory`.
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import csv
import gc
import importlib.util
import io
import json
import os
import runpy
import stat
import sys
import tempfile
import unittest
import uuid
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for _caminho in (str(ROOT), str(SCRIPTS)):
    if _caminho not in sys.path:
        sys.path.insert(0, _caminho)


def load_script(nome: str, arquivo: str):
    spec = importlib.util.spec_from_file_location(nome, SCRIPTS / arquivo)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nome] = modulo
    assert spec.loader is not None
    spec.loader.exec_module(modulo)
    return modulo


def csv_temp(caminho: Path, campos: list[str], linhas: list[list[str]], *, sep: str = ";") -> None:
    with open(caminho, "w", encoding="utf-8-sig", newline="") as fh:
        escritor = csv.writer(fh, delimiter=sep)
        escritor.writerow(campos)
        for linha in linhas:
            escritor.writerow(linha)


def cursor_falso():
    cur = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    return conn, cur


# --------------------------------------------------------------------------
# configurar_smtp.py
# --------------------------------------------------------------------------


class TestConfigurarSmtpModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_config_smtp_modos", "configurar_smtp.py")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="config-smtp-")
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name)
        self.env_path = self.pasta / ".env"
        patcher = patch.object(self.mod, "ENV_PATH", self.env_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def escrever_env(self, conteudo: str, modo: int = 0o644) -> None:
        self.env_path.write_text(conteudo, encoding="utf-8")
        os.chmod(self.env_path, modo)

    def saida(self, fn) -> tuple[object, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            resultado = fn()
        return resultado, out.getvalue(), err.getvalue()

    def test_importar_sem_a_raiz_no_sys_path_reinsere_a_raiz(self):
        nome = "hs_config_smtp_raiz"
        original = list(sys.path)
        try:
            while str(ROOT) in sys.path:
                sys.path.remove(str(ROOT))
            spec = importlib.util.spec_from_file_location(
                nome, SCRIPTS / "configurar_smtp.py")
            assert spec is not None and spec.loader is not None
            modulo = importlib.util.module_from_spec(spec)
            sys.modules[nome] = modulo
            assert spec.loader is not None
            spec.loader.exec_module(modulo)
            inseriu = str(ROOT) in sys.path
        finally:
            sys.path[:] = original
            sys.modules.pop(nome, None)
        self.assertTrue(inseriu, "sem a raiz no sys.path o script tem de inserir para importar services.mailer")
        self.assertTrue(hasattr(modulo, "ENV_PATH"))

    def test_send_test_erro_generico_no_login_nomeia_a_fase(self):
        server = MagicMock()
        server.login.side_effect = OSError("sessao caiu")
        with patch.object(self.mod, "_connect_smtp", return_value=server):
            with self.assertRaises(RuntimeError) as ctx:
                self.mod._send_test(host="h", port=587, mode="starttls", user="u",
                                    password="***", sender="a@b.co", recipient="a@b.co")
        self.assertIn("conexão caiu durante o login", str(ctx.exception))
        self.assertIn("OSError", str(ctx.exception))
        server.quit.assert_called_once()

    def test_send_test_envio_recusado_fecha_conexao(self):
        server = MagicMock()
        server.send_message.side_effect = RuntimeError("recusado")
        with patch.object(self.mod, "_connect_smtp", return_value=server):
            with self.assertRaises(RuntimeError) as ctx:
                self.mod._send_test(host="h", port=587, mode="starttls", user="u",
                                    password="***", sender="a@b.co", recipient="a@b.co")
        self.assertIn("envio recusado", str(ctx.exception))
        server.quit.assert_called_once()

    def test_send_test_quit_que_falha_nao_derruba_o_sucesso(self):
        server = MagicMock()
        server.quit.side_effect = OSError("socket fechado")
        with patch.object(self.mod, "_connect_smtp", return_value=server):
            resultado = self.mod._send_test(host="h", port=587, mode="starttls", user="u",
                                            password="***", sender="a@b.co", recipient="a@b.co")
        self.assertIsNone(resultado)
        server.send_message.assert_called_once()

    def test_test_only_sem_chaves_lista_o_que_falta_e_sai_com_1(self):
        self.escrever_env("SMTP_HOST=smtp.example.invalid\n")
        with patch("sys.argv", ["configurar_smtp.py", "--test-only"]):
            rc, out, _ = self.saida(self.mod.main)
        self.assertEqual(rc, 1)
        for chave in ("SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD"):
            self.assertIn(chave, out)
        self.assertIn("faltando no .env", out)

    def test_test_only_sucesso_usa_defaults_e_senha_do_env_sem_imprimir(self):
        senha = "senha-sintetica-123"
        self.escrever_env(
            "SMTP_HOST=smtp.example.invalid\nSMTP_PORT=2525\n"
            f"SMTP_USER=remetente@example.invalid\nSMTP_PASSWORD={senha}\n"
        )
        with patch("sys.argv", ["configurar_smtp.py", "--test-only"]), \
                patch.object(self.mod, "_send_test") as enviar:
            rc, out, err = self.saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertIn("envio de teste aceito", out)
        self.assertNotIn(senha, out + err)
        enviar.assert_called_once_with(
            host="smtp.example.invalid", port=2525, mode="starttls",
            user="remetente@example.invalid", password=senha,
            sender="remetente@example.invalid", recipient="remetente@example.invalid",
        )

    def test_test_only_tenta_duas_vezes_e_falha_sem_gravar(self):
        self.escrever_env(
            "SMTP_HOST=smtp.example.invalid\nSMTP_PORT=587\n"
            "SMTP_USER=remetente@example.invalid\nSMTP_PASSWORD=senha-sintetica-123\n"
        )
        with patch("sys.argv", ["configurar_smtp.py", "--test-only"]), \
                patch.object(self.mod, "_send_test", side_effect=[RuntimeError("um"), RuntimeError("dois")]) as enviar:
            rc, out, _ = self.saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertEqual(enviar.call_count, 2)
        self.assertIn("tentativa 1: um", out)
        self.assertIn("tentativa 2: dois", out)

    def test_sem_tty_recusa_antes_de_pedir_dados(self):
        self.escrever_env("DB_HOST=127.0.0.1\n")
        stdin = MagicMock()
        stdin.isatty.return_value = False
        with patch("sys.argv", ["configurar_smtp.py"]), patch("sys.stdin", stdin), \
                patch("builtins.input") as pedir:
            rc, out, _ = self.saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("sem terminal interativo", out)
        pedir.assert_not_called()

    def test_endereco_invalido_e_recusado(self):
        self.escrever_env("DB_HOST=127.0.0.1\n")
        stdin = MagicMock()
        stdin.isatty.return_value = True
        with patch("sys.argv", ["configurar_smtp.py"]), patch("sys.stdin", stdin), \
                patch("builtins.input", return_value="nao-e-email"), \
                patch("getpass.getpass") as senha:
            rc, out, _ = self.saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("endereço inválido", out)
        senha.assert_not_called()

    def test_senha_curta_e_recusada_antes_de_testar_smtp(self):
        self.escrever_env("DB_HOST=127.0.0.1\n")
        stdin = MagicMock()
        stdin.isatty.return_value = True
        with patch("sys.argv", ["configurar_smtp.py"]), patch("sys.stdin", stdin), \
                patch("builtins.input", return_value="remetente@example.invalid"), \
                patch("getpass.getpass", return_value="curta"), \
                patch.object(self.mod, "_send_test") as enviar:
            rc, out, _ = self.saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("16 caracteres", out)
        enviar.assert_not_called()
        self.assertFalse(self.env_path.read_text(encoding="utf-8").count("SMTP"))

    def test_envio_falha_duas_vezes_nao_grava_o_env_e_nao_vaza_segredo(self):
        senha = "abcdefghijklmnop"
        original = "DB_HOST=127.0.0.1\nMAIL_BACKEND=file\n"
        self.escrever_env(original)
        stdin = MagicMock()
        stdin.isatty.return_value = True
        with patch("sys.argv", ["configurar_smtp.py"]), patch("sys.stdin", stdin), \
                patch("builtins.input", return_value="remetente@example.invalid"), \
                patch("getpass.getpass", return_value=senha), \
                patch.object(self.mod, "_send_test", side_effect=RuntimeError("smtp fora")) as enviar:
            rc, out, err = self.saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertEqual(enviar.call_count, 2)
        self.assertIn("nada foi gravado no .env", out)
        self.assertIn("tentativa 2 falhou", out)
        self.assertNotIn(senha, out + err)
        self.assertEqual(self.env_path.read_text(encoding="utf-8"), original)

    def test_sucesso_grava_env_0600_preserva_chaves_e_nao_imprime_senha(self):
        senha = "abcdefghijklmnop"
        self.escrever_env("DB_HOST=127.0.0.1\nMAIL_BACKEND=file\nDB_NAME=home_shopper\n")
        stdin = MagicMock()
        stdin.isatty.return_value = True
        with patch("sys.argv", ["configurar_smtp.py"]), patch("sys.stdin", stdin), \
                patch("builtins.input", return_value="remetente@example.invalid"), \
                patch("getpass.getpass", return_value=senha), \
                patch.object(self.mod, "_send_test") as enviar:
            rc, out, err = self.saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertIn(".env atualizado (0600)", out)
        self.assertNotIn(senha, out + err)
        enviar.assert_called_once_with(
            host="smtp.gmail.com", port=587, mode="starttls",
            user="remetente@example.invalid", password=senha,
            sender="home_shopper <remetente@example.invalid>",
            recipient="remetente@example.invalid",
        )
        conteudo = self.env_path.read_text(encoding="utf-8")
        self.assertIn("DB_HOST=127.0.0.1", conteudo)
        self.assertIn("DB_NAME=home_shopper", conteudo)
        self.assertIn("MAIL_BACKEND=smtp", conteudo)
        self.assertIn("SMTP_HOST=smtp.gmail.com", conteudo)
        self.assertIn("SMTP_PORT=587", conteudo)
        self.assertIn("SMTP_TLS=starttls", conteudo)
        self.assertIn("SMTP_USER=remetente@example.invalid", conteudo)
        self.assertIn(f"SMTP_PASSWORD={senha}", conteudo)
        self.assertIn('MAIL_FROM="home_shopper <remetente@example.invalid>"', conteudo)
        self.assertEqual(stat.S_IMODE(self.env_path.stat().st_mode), 0o600)

    def test_guard_main_executa_e_devolve_codigo_de_saida(self):
        with patch("sys.argv", ["configurar_smtp.py", "--test-only"]), \
                patch("dotenv.dotenv_values", return_value={}), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "configurar_smtp.py"), run_name="__main__")
        self.assertEqual(ctx.exception.code, 1)


# --------------------------------------------------------------------------
# derivar_atributos.py
# --------------------------------------------------------------------------


class TestDerivarAtributosModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_derivar_modos", "derivar_atributos.py")

    def test_conectar_env_le_arquivo_ignora_comentario_e_sem_igual(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text(
                "# comentario\n\nDB_PASSWORD=\"segredo\"\nDB_NAME=home_shopper\nsem_igual\n",
                encoding="utf-8",
            )
            with patch.object(self.mod, "ENV", env):
                dados = self.mod.conectar_env()
        self.assertEqual(dados, {"DB_PASSWORD": '"segredo"', "DB_NAME": "home_shopper"})

    def test_ler_banco_chama_psql_com_ambiente_e_parseia_tab(self):
        stdout = "p1\tDetergente Coco\tMarca\tUN\t500\tML\n\np2\tSem Marca\t\tUN\t\t\n"
        proc = SimpleNamespace(stdout=stdout)
        with patch.object(self.mod, "conectar_env", return_value={"DB_PASSWORD": '"seg"'}):
            with patch.object(self.mod.subprocess, "run", return_value=proc) as rodar:
                linhas = self.mod.ler_banco("limpeza")
        self.assertEqual(linhas, [
            {"id": "p1", "nome": "Detergente Coco", "marca": "Marca",
             "base_unit": "UN", "qtd": "500", "uq": "ML"},
            {"id": "p2", "nome": "Sem Marca", "marca": "",
             "base_unit": "UN", "qtd": "", "uq": ""},
        ])
        args, kwargs = rodar.call_args
        comando = args[0]
        self.assertEqual(comando[0], str(self.mod.PSQL))
        self.assertIn("-At", comando)
        self.assertIn("-F", comando)
        self.assertIn(self.mod.consultar_sql("limpeza"), comando)
        self.assertEqual(kwargs["env"]["PGPASSWORD"], "seg")
        self.assertIn("/home/hermes/pg16/usr/lib/x86_64-linux-gnu", kwargs["env"]["LD_LIBRARY_PATH"])
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])
        self.assertTrue(kwargs["check"])

    def test_main_gera_csv_com_observacao_quando_eixo_fica_vazio(self):
        linhas = [
            {"id": "p1", "nome": "DETERGENTE LIQUIDO COCO 500ML", "marca": "Marca",
             "base_unit": "UN", "qtd": "500", "uq": "ML"},
            {"id": "p2", "nome": "PRODUTO XYZ 123", "marca": "", "base_unit": "UN",
             "qtd": "", "uq": ""},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "catalogo"
            out = io.StringIO()
            with patch.object(self.mod, "ler_banco", return_value=linhas), \
                    patch.object(self.mod, "DEST", dest), \
                    patch("sys.argv", ["derivar_atributos.py", "--categoria", "limpeza"]), \
                    contextlib.redirect_stdout(out):
                rc = self.mod.main()
            arquivo = dest / "atributos-limpeza-2026-11-30.csv"
            self.assertTrue(arquivo.is_file())
            with open(arquivo, encoding="utf-8-sig", newline="") as fh:
                leitor = list(csv.reader(fh, delimiter=";"))
        self.assertEqual(rc, 0)
        eixos = list(self.mod.REGRAS["limpeza"])
        cabecalho = self.mod.CABECALHO_BASE + [f"{e}_sugerido" for e in eixos] + \
            [f"{e}_confianca" for e in eixos] + ["observacao"] + eixos
        self.assertEqual(leitor[0], cabecalho)
        self.assertEqual(len(leitor), 3)
        linha1 = dict(zip(cabecalho, leitor[1]))
        linha2 = dict(zip(cabecalho, leitor[2]))
        self.assertEqual(linha1["product_id"], "p1")
        self.assertEqual(linha1["product_type_sugerido"], "detergente")
        self.assertEqual(linha1["variant_sugerido"], "coco")
        self.assertEqual(linha1["product_type_confianca"], "alta")
        self.assertEqual(linha1["observacao"], "")
        self.assertEqual(linha2["product_type_sugerido"], "")
        self.assertEqual(linha2["variant_sugerido"], "")
        self.assertEqual(linha2["product_type_confianca"], "vazio")
        self.assertIn("eixo sem valor no nome", linha2["observacao"])
        texto = out.getvalue()
        self.assertIn("produtos: 2", texto)
        self.assertIn("product_type sugerido: 1", texto)
        self.assertIn("variant sugerido: 1", texto)

    def test_guard_main_executa_script_como_modulo(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "projects" / "home_shopper").mkdir(parents=True)
            (home / "projects" / "home_shopper" / ".env").write_text(
                'DB_PASSWORD="seg"\n', encoding="utf-8")
            proc = SimpleNamespace(stdout="p1\tDetergente Coco\tMarca\tUN\t500\tML\n")
            with patch.dict(os.environ, {"HOME": tmp}), \
                    patch("subprocess.run", return_value=proc), \
                    patch("sys.argv", ["derivar_atributos.py", "--categoria", "limpeza"]), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    runpy.run_path(str(SCRIPTS / "derivar_atributos.py"), run_name="__main__")
            csv_gerado = home / ".local/share/home_shopper/catalogo/atributos-limpeza-2026-11-30.csv"
            self.assertTrue(csv_gerado.is_file())
        self.assertEqual(ctx.exception.code, 0)


# --------------------------------------------------------------------------
# retention_common.py
# --------------------------------------------------------------------------


class TestRetentionCommonModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_retention_modos", "retention_common.py")

    def test_usuario_prefere_arg_depois_env_depois_default(self):
        args = argparse.Namespace(user="do_arg")
        self.assertEqual(self.mod.usuario(args), "do_arg")
        vazio = argparse.Namespace(user=None)
        with patch.dict(os.environ, {"DB_USER": "do_env"}):
            self.assertEqual(self.mod.usuario(vazio), "do_env")
        with patch.dict(os.environ, {"DB_USER": ""}):
            self.assertEqual(self.mod.usuario(vazio), self.mod.USUARIO_DEFAULT)

    def test_base_prefere_arg_depois_env_depois_default(self):
        self.assertEqual(self.mod.base(argparse.Namespace(dbname="do_arg")), "do_arg")
        vazio = argparse.Namespace(dbname=None)
        with patch.dict(os.environ, {"DB_NAME": "do_env"}):
            self.assertEqual(self.mod.base(vazio), "do_env")
        with patch.dict(os.environ, {"DB_NAME": ""}):
            self.assertEqual(self.mod.base(vazio), self.mod.BASE_DEFAULT)

    def test_prefixo_psql_arg_env_default_e_vazio_recusado(self):
        args = argparse.Namespace(psql="docker exec -i db psql")
        self.assertEqual(self.mod.prefixo_psql(args),
                         ["docker", "exec", "-i", "db", "psql"])
        sem_arg = argparse.Namespace(psql=None)
        with patch.dict(os.environ, {self.mod.PREFIXO_ENV: "psql --foo"}):
            self.assertEqual(self.mod.prefixo_psql(sem_arg), ["psql", "--foo"])
        with patch.dict(os.environ, {self.mod.PREFIXO_ENV: ""}):
            self.assertEqual(self.mod.prefixo_psql(sem_arg), ["psql"])
        with patch.dict(os.environ, {self.mod.PREFIXO_ENV: ""}):
            with self.assertRaises(self.mod.Erro) as ctx:
                self.mod.prefixo_psql(argparse.Namespace(psql="   "))
        self.assertIn("prefixo de psql vazio", str(ctx.exception))

    def test_comando_inclui_saida_parseavel_so_quando_pede_colunas(self):
        args = argparse.Namespace(psql=None, user="u", dbname="d")
        with patch.dict(os.environ, {self.mod.PREFIXO_ENV: ""}):
            com_colunas = self.mod.comando(args, colunas=True)
            sem_colunas = self.mod.comando(args, colunas=False)
        self.assertEqual(com_colunas,
                         ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1",
                          "-U", "u", "-d", "d", "-t", "-A", "-F", "|"])
        self.assertEqual(sem_colunas,
                         ["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1",
                          "-U", "u", "-d", "d"])

    def test_rodar_sql_retorna_stdout_e_erro_vira_excecao_com_comando(self):
        args = argparse.Namespace(psql=None, user="u", dbname="d")
        ok = SimpleNamespace(returncode=0, stdout="a|b\n", stderr="")
        with patch.dict(os.environ, {self.mod.PREFIXO_ENV: ""}), \
                patch.object(self.mod.subprocess, "run", return_value=ok) as rodar:
            saida = self.mod.rodar_sql(args, "SELECT 1;", colunas=False)
        self.assertEqual(saida, "a|b\n")
        kwargs = rodar.call_args.kwargs
        self.assertEqual(kwargs["input"], "SELECT 1;")
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])
        self.assertNotIn("-t", rodar.call_args.args[0])

        falha = SimpleNamespace(returncode=3, stdout="", stderr="permissao negada\n")
        with patch.dict(os.environ, {self.mod.PREFIXO_ENV: ""}), \
                patch.object(self.mod.subprocess, "run", return_value=falha):
            with self.assertRaises(self.mod.Erro) as ctx:
                self.mod.rodar_sql(args, "DELETE FROM x;")
        mensagem = str(ctx.exception)
        self.assertIn("exit 3", mensagem)
        self.assertIn("permissao negada", mensagem)
        self.assertIn("psql", mensagem)

    def test_ler_politicas_le_seis_campos_e_converte_dias(self):
        saida = (
            "products|phone|art. 16|365||2026-01-01\n"
            "products|email|art. 16||2027-01-01|\n"
        )
        with patch.object(self.mod, "rodar_sql", return_value=saida) as rodar:
            politicas = self.mod.ler_politicas(argparse.Namespace())
        self.assertEqual(politicas, [
            {"table": "products", "column": "phone", "basis": "art. 16",
             "days": 365, "expires_at": None, "last_purged_at": "2026-01-01"},
            {"table": "products", "column": "email", "basis": "art. 16",
             "days": None, "expires_at": "2027-01-01", "last_purged_at": None},
        ])
        sql = rodar.call_args.args[1]
        self.assertIn("FROM retention_policy", sql)
        self.assertIn("ORDER BY table_name, column_name", sql)

    def test_ler_politicas_recusa_linha_com_numero_errado_de_campos(self):
        with patch.object(self.mod, "rodar_sql", return_value="products|phone|art. 16\n"):
            with self.assertRaises(self.mod.Erro) as ctx:
                self.mod.ler_politicas(argparse.Namespace())
        self.assertIn("linha inesperada do registro de politicas", str(ctx.exception))

    def test_ler_politicas_revalida_identificador_do_banco(self):
        with patch.object(self.mod, "rodar_sql",
                          return_value="Products|phone|art. 16|1||\n"):
            with self.assertRaises(self.mod.Erro) as ctx:
                self.mod.ler_politicas(argparse.Namespace())
        self.assertIn("identificador invalido", str(ctx.exception))


# --------------------------------------------------------------------------
# varrer_brechas.py
# --------------------------------------------------------------------------


class TestVarrerBrechasModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_varrer_modos", "varrer_brechas.py")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="varrer-modos-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def escrever(self, rel: str, texto: str) -> Path:
        caminho = self.base / rel
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(texto, encoding="utf-8")
        return caminho

    def test_normalizar_troca_parametro_e_remove_query(self):
        self.assertEqual(
            self.mod._normalizar("/staging/receipts/{id}/lines/{line}"),
            "/staging/receipts/*/lines/*",
        )
        self.assertEqual(self.mod._normalizar("/products?page=2"), "/products")

    def test_rotas_da_api_le_app_rotas_e_ignora_o_resto(self):
        self.escrever(
            "api/main.py",
            'from fastapi import FastAPI\napp = FastAPI()\n\n'
            '@app.get("/products")\n'
            'def listar(): ...\n\n'
            '    @app.post("/staging/receipts/{id}/lines")\n'
            '    def linhas(): ...\n',
        )
        with patch.object(self.mod, "ROOT", self.base):
            rotas = self.mod.rotas_da_api()
        self.assertEqual(set(rotas), {"GET /products", "POST /staging/receipts/*/lines"})
        self.assertEqual(rotas["GET /products"],
                         {"metodo": "GET", "caminho": "/products", "linha": 4})
        self.assertEqual(rotas["POST /staging/receipts/*/lines"]["caminho"],
                         "/staging/receipts/{id}/lines")
        self.assertEqual(rotas["POST /staging/receipts/*/lines"]["linha"], 7)

    def test_chamadas_do_bff_le_literal_e_docstring_e_ignora_relativo(self):
        self.escrever(
            "frontend/shell/api_client.py",
            'def listar():\n'
            '    """`GET /products` — lista"""\n'
            '    return _request("GET", "/products")\n\n'
            'def envia():\n'
            '    return _request("POST", "/staging/receipts/{id}/lines")\n\n'
            'def relativo():\n'
            '    return _request("GET", "nao-comeca-com-barra")\n',
        )
        with patch.object(self.mod, "ROOT", self.base):
            chamadas = self.mod.chamadas_do_bff()
        self.assertEqual(set(chamadas), {"GET /products", "POST /staging/receipts/*/lines"})
        self.assertEqual(chamadas["POST /staging/receipts/*/lines"]["metodo"], "POST")
        self.assertEqual(chamadas["GET /products"]["caminho"], "/products")
        self.assertIsInstance(chamadas["GET /products"]["linha"], int)
        self.assertGreaterEqual(chamadas["GET /products"]["linha"], 1)

    def test_rotas_sem_tela_ignora_coberta_e_lista_a_faltante(self):
        rotas = {
            "GET /products": {"metodo": "GET", "caminho": "/products", "linha": 10},
            "POST /orders/*": {"metodo": "POST", "caminho": "/orders/{id}", "linha": 22},
        }
        chamadas = {"GET /products": {"metodo": "GET", "caminho": "/products", "linha": 3}}
        achados = self.mod.detectar_rotas_sem_tela(rotas, chamadas)
        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["tipo"], "rota sem tela")
        self.assertEqual(achados[0]["evidencia"], "api/main.py:22")
        self.assertIn("POST /orders/*", achados[0]["detalhe"])

    def test_rotas_sem_tela_aceita_chamada_equivalente_fora_da_chave(self):
        # chave de chamada com espaço extra ainda casa por método+caminho
        rotas = {"GET /a": {"metodo": "GET", "caminho": "/a", "linha": 1}}
        chamadas = {"GET /a ": {"metodo": "GET", "caminho": "/a", "linha": 2}}
        self.assertEqual(self.mod.detectar_rotas_sem_tela(rotas, chamadas), [])
        self.assertTrue(self.mod._casa("/a", "/a"))
        self.assertFalse(self.mod._casa("/b", "/a"))

    def test_rotas_sem_tela_aceita_chamada_literal_contra_rota_com_curinga(self):
        # A docstring do cliente cita `GET /receipts/123`: o literal casa a rota
        # `/receipts/{id}` e não pode virar "rota sem tela".
        rotas = {
            "GET /receipts/*": {"metodo": "GET", "caminho": "/receipts/{id}", "linha": 5},
            "GET /receipts/*/lines/*": {"metodo": "GET",
                                        "caminho": "/receipts/{id}/lines/{line}", "linha": 6},
        }
        chamadas = {"GET /receipts/123": {"metodo": "GET", "caminho": "/receipts/123",
                                          "linha": 9}}
        achados = self.mod.detectar_rotas_sem_tela(rotas, chamadas)
        self.assertEqual([a["evidencia"] for a in achados], ["api/main.py:6"])
        # método diferente não casa
        self.assertEqual(len(self.mod.detectar_rotas_sem_tela(
            rotas, {"POST /receipts/123": {"metodo": "POST", "caminho": "/receipts/123",
                                           "linha": 9}})), 2)
        self.assertTrue(self.mod._casa("/receipts/123", "/receipts/*"))
        self.assertTrue(self.mod._casa("/receipts/*", "/receipts/*"))
        self.assertFalse(self.mod._casa("/receipts", "/receipts/*"))
        self.assertFalse(self.mod._casa("/receipts/", "/receipts/*"))
        self.assertFalse(self.mod._casa("/receipts/*", "/receipts/123"))
        self.assertFalse(self.mod._casa("/receipts/1/x", "/receipts/*"))

    def test_telas_sem_rota_lista_chamada_que_a_api_nao_declara(self):
        rotas = {"GET /products": {"metodo": "GET", "caminho": "/products", "linha": 4}}
        chamadas = {
            "GET /products": {"metodo": "GET", "caminho": "/products", "linha": 3},
            "DELETE /orders/*": {"metodo": "DELETE", "caminho": "/orders/{id}", "linha": 17},
        }
        achados = self.mod.detectar_telas_sem_rota(rotas, chamadas)
        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["tipo"], "tela sem rota")
        self.assertEqual(achados[0]["evidencia"], "frontend/shell/api_client.py:17")
        self.assertIn("DELETE /orders/*", achados[0]["detalhe"])

    def test_texto_do_codigo_le_py_e_html_e_ignora_dir_de_skip(self):
        self.escrever("api/a.py", "# codigo-a")
        self.escrever("api/sub/b.html", "<b>codigo-b</b>")
        self.escrever("services/c.py", "codigo-c")
        self.escrever("scripts/d.py", "codigo-d")
        self.escrever("frontend/shell/e.py", "codigo-e")
        self.escrever("api/.venv/ignorado.py", "codigo-ignorado")
        self.escrever("api/.venv/ignorado.html", "codigo-ignorado")
        with patch.object(self.mod, "ROOT", self.base):
            texto = self.mod._texto_do_codigo()
        for parte in ("codigo-a", "codigo-b", "codigo-c", "codigo-d", "codigo-e"):
            self.assertIn(parte, texto)
        self.assertNotIn("codigo-ignorado", texto)

    def test_nomes_do_schema_le_tabelas_e_views_publicas(self):
        self.escrever(
            "db/001.sql",
            "CREATE TABLE public.products (id int);\n"
            "CREATE TABLE IF NOT EXISTS public.orders (id int);\n"
            "CREATE OR REPLACE VIEW public.v_retention_due AS SELECT 1;\n"
            "CREATE VIEW public.v_other AS SELECT 1;\n"
            "CREATE TABLE private.nao_conta (id int);\n",
        )
        with patch.object(self.mod, "ROOT", self.base):
            nomes = self.mod.nomes_do_schema()
        self.assertEqual(nomes, [
            ("orders", "tabela"), ("products", "tabela"),
            ("v_other", "view"), ("v_retention_due", "view"),
        ])

    def test_detectar_schema_sem_leitor_so_aponta_o_ausente(self):
        with patch.object(self.mod, "nomes_do_schema", return_value=[
                ("products", "tabela"), ("v_sem_leitor", "view")]):
            achados = self.mod.detectar_schema_sem_leitor("SELECT * FROM products")
        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["tipo"], "view sem leitor")
        self.assertEqual(achados[0]["evidencia"], "db/*.sql · public.v_sem_leitor")
        self.assertIn("api, services, scripts, frontend/shell", achados[0]["detalhe"])

    def test_detectar_estados_sem_saida_compara_sem_caixa(self):
        self.escrever(
            "db/002.sql",
            "CREATE TYPE status AS ENUM ('ATIVO', 'PENDENTE');\n",
        )
        with patch.object(self.mod, "ROOT", self.base):
            achados = self.mod.detectar_estados_sem_saida("if status == 'ativo': pass")
        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["tipo"], "estado sem saída")
        self.assertEqual(achados[0]["evidencia"], "db · tipo status = 'PENDENTE'")
        self.assertIn("nenhum código lê ou escreve", achados[0]["detalhe"])

    def test_carregar_registro_recusa_pendencias_que_nao_sao_lista(self):
        caminho = self.base / self.mod.REGISTRO_REL
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(json.dumps({"pendencias_aceitas": {"a": 1}}), encoding="utf-8")
        with self.assertRaises(SystemExit) as ctx:
            self.mod.carregar_registro(self.base)
        self.assertIn("'pendencias_aceitas' tem de ser lista", str(ctx.exception))

    def test_pendencias_ignoram_diretorio_com_extensao_e_dir_de_skip(self):
        (self.base / "dir.md").mkdir()
        self.escrever("docs/.venv/x.md", "O ciclo de vida da conta não existe e foi declarado fora de escopo hoje.\n")
        with patch.object(self.mod, "ROOT", self.base):
            achados = self.mod.detectar_pendencias_declaradas(self.base, [])
        self.assertEqual(achados, [])

    def test_base_nome_de_base_que_nao_e_nome_nem_atributo_e_vazio(self):
        self.assertEqual(self.mod._base_nome(ast.Constant(value=1)), "")
        self.assertEqual(self.mod._base_nome(ast.Name(id="Base")), "Base")
        self.assertEqual(self.mod._base_nome(ast.parse("mod.Base", mode="eval").body), "Base")

    def test_testes_pulados_ignora_arquivo_com_sintaxe_quebrada(self):
        self.escrever("tests/test_quebrado.py", "def broken(:\n")
        self.assertEqual(self.mod.detectar_testes_pulados(self.base), [])

    def test_varrer_agrega_achados_e_totais_por_tipo(self):
        rotas = {"GET /a": {"metodo": "GET", "caminho": "/a", "linha": 1}}
        chamadas = {"GET /a": {"metodo": "GET", "caminho": "/a", "linha": 1}}
        achado = {"tipo": "tabela sem leitor", "evidencia": "e", "detalhe": "d"}
        with patch.object(self.mod, "rotas_da_api", return_value=rotas), \
                patch.object(self.mod, "chamadas_do_bff", return_value=chamadas), \
                patch.object(self.mod, "_texto_do_codigo", return_value="codigo") as texto, \
                patch.object(self.mod, "detectar_rotas_sem_tela", return_value=[]) as rotas_sem, \
                patch.object(self.mod, "detectar_telas_sem_rota", return_value=[]), \
                patch.object(self.mod, "detectar_schema_sem_leitor", return_value=[achado]) as schema, \
                patch.object(self.mod, "detectar_estados_sem_saida", return_value=[]), \
                patch.object(self.mod, "detectar_pendencias_declaradas", return_value=[]), \
                patch.object(self.mod, "detectar_testes_pulados", return_value=[]):
            relatorio = self.mod.varrer()
        self.assertEqual(relatorio["totais"], {
            "rotas_api": 1, "chamadas_bff": 1, "achados": 1,
            "por_tipo": {"tabela sem leitor": 1},
        })
        self.assertEqual(relatorio["achados"], [achado])
        self.assertIn("T", relatorio["gerado_em"])
        self.assertRegex(relatorio["data"], r"^\d{4}-\d{2}-\d{2}$")
        texto.assert_called_once_with()
        rotas_sem.assert_called_once_with(rotas, chamadas)
        schema.assert_called_once_with("codigo")

    def test_markdown_agrupa_por_tipo_na_ordem_e_conta_os_totais(self):
        relatorio = {
            "data": "2026-12-17",
            "gerado_em": "2026-12-17T00:00:00+00:00",
            "totais": {"rotas_api": 2, "chamadas_bff": 1, "achados": 3,
                       "por_tipo": {"a": 2, "b": 1}},
            "achados": [
                {"tipo": "a", "evidencia": "e1", "detalhe": "d1"},
                {"tipo": "a", "evidencia": "e2", "detalhe": "d2"},
                {"tipo": "b", "evidencia": "e3", "detalhe": "d3"},
            ],
        }
        md = self.mod.markdown(relatorio)
        self.assertIn("# Brechas — 2026-12-17", md)
        self.assertIn("2 rotas de API", md)
        self.assertIn("1 chamadas do BFF", md)
        self.assertIn("**3 achado(s)**", md)
        self.assertIn("| a | 2 |", md)
        self.assertIn("| b | 1 |", md)
        self.assertEqual(md.count("## a"), 1)
        self.assertIn("- `e1` — d1", md)
        self.assertIn("## b", md)

    def test_main_grava_json_e_md_e_respeita_quiet(self):
        relatorio = {
            "data": "2026-12-17",
            "gerado_em": "2026-12-17T00:00:00+00:00",
            "totais": {"rotas_api": 1, "chamadas_bff": 1, "achados": 1,
                       "por_tipo": {"rota sem tela": 1}},
            "achados": [{"tipo": "rota sem tela", "evidencia": "api/main.py:1",
                         "detalhe": "GET /x — sem consumidor"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "sub" / "rel.json"
            md_path = Path(tmp) / "outro" / "rel.md"
            with patch.object(self.mod, "varrer", return_value=relatorio), \
                    patch("sys.argv", ["varrer_brechas.py",
                                       "--json", str(json_path), "--md", str(md_path)]):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    rc = self.mod.main()
            self.assertEqual(rc, 0)
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
            self.assertEqual(json.loads(json_path.read_text(encoding="utf-8")), relatorio)
            self.assertEqual(md_path.read_text(encoding="utf-8"),
                             self.mod.markdown(relatorio))
            texto = out.getvalue()
            self.assertIn("achados: 1 (rota sem tela: 1)", texto)
            self.assertIn("[rota sem tela] api/main.py:1", texto)

            quiet_json = Path(tmp) / "quiet.json"
            quiet_md = Path(tmp) / "quiet.md"
            with patch.object(self.mod, "varrer", return_value=relatorio), \
                    patch("sys.argv", ["varrer_brechas.py", "--quiet",
                                       "--json", str(quiet_json), "--md", str(quiet_md)]):
                out_quiet = io.StringIO()
                with contextlib.redirect_stdout(out_quiet):
                    rc_quiet = self.mod.main()
            self.assertEqual(rc_quiet, 0)
            self.assertEqual(out_quiet.getvalue(), "")
            self.assertTrue(quiet_json.is_file())
            self.assertTrue(quiet_md.is_file())

    def test_guard_main_executa_script_como_modulo(self):
        with tempfile.TemporaryDirectory() as tmp:
            json_path = Path(tmp) / "v.json"
            md_path = Path(tmp) / "v.md"
            with patch("sys.argv", ["varrer_brechas.py", "--quiet",
                                    "--json", str(json_path), "--md", str(md_path)]), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    runpy.run_path(str(SCRIPTS / "varrer_brechas.py"), run_name="__main__")
            self.assertTrue(json_path.is_file())
            self.assertTrue(md_path.is_file())
        self.assertEqual(ctx.exception.code, 0)


# --------------------------------------------------------------------------
# carregar_brand.py
# --------------------------------------------------------------------------


class TestCarregarBrandModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_brand_modos", "carregar_brand.py")

    def test_connect_monta_dsn_e_usa_real_dict_cursor(self):
        env = {"DB_HOST": "dbhost", "DB_PORT": "5433", "DB_NAME": "hs",
               "DB_USER": "usuario", "DB_PASSWORD": "segredo"}
        with patch.object(self.mod, "load_env", return_value=env), \
                patch.object(self.mod.psycopg2, "connect") as conectar:
            conn = self.mod.connect()
        dsn = conectar.call_args.args[0]
        self.assertIn("host=dbhost", dsn)
        self.assertIn("port=5433", dsn)
        self.assertIn("dbname=hs", dsn)
        self.assertIn("user=usuario", dsn)
        self.assertIn("password=segredo", dsn)
        self.assertIs(conectar.call_args.kwargs["cursor_factory"],
                      self.mod.psycopg2.extras.RealDictCursor)
        self.assertIs(conn, conectar.return_value)

    def test_connect_usa_host_e_porta_padrao_quando_faltam(self):
        env = {"DB_NAME": "hs", "DB_USER": "usuario", "DB_PASSWORD": "x"}
        with patch.object(self.mod, "load_env", return_value=env), \
                patch.object(self.mod.psycopg2, "connect") as conectar:
            self.mod.connect()
        dsn = conectar.call_args.args[0]
        self.assertIn("host=127.0.0.1", dsn)
        self.assertIn("port=5432", dsn)

    def test_load_insumos_le_os_tres_csvs_e_pula_override_sem_marca(self):
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            dic = pasta / "dic.csv"
            ov = pasta / "ov.csv"
            sem = pasta / "sem.csv"
            csv_temp(dic, ["token", "marca_canonica"],
                     [["ninho", "Ninho"], ["nestle", "Nestlé"]], sep=";")
            csv_temp(ov, ["produto", "marca", "fonte"],
                     [["p1", "Marca X", "manual"], ["p2", "", "ignorado"]], sep=";")
            csv_temp(sem, ["produto", "fonte"],
                     [["p3", "produção própria"]], sep=";")
            with patch.object(self.mod, "DIC", str(dic)), \
                    patch.object(self.mod, "OVERRIDES", str(ov)), \
                    patch.object(self.mod, "SEM_MARCA", str(sem)), \
                    warnings.catch_warnings(record=True) as avisos:
                warnings.simplefilter("always", ResourceWarning)
                mapa, overrides, sem_marca = self.mod.load_insumos()
                gc.collect()
        # os três CSVs são fechados: nenhum arquivo fica aberto para o GC
        self.assertEqual([a for a in avisos if issubclass(a.category, ResourceWarning)], [])
        self.assertEqual(mapa, {"ninho": "Ninho", "nestle": "Nestlé"})
        self.assertEqual(overrides, {"p1": ("Marca X", "manual")})
        self.assertEqual(sem_marca, {"p3": "produção própria"})

    def test_cmd_dry_run_imprime_plano_e_grava_csv_sem_escrever_no_banco(self):
        plano = [
            {"id": 1, "produto": "a", "marca": "Marca", "origem": "informado",
             "status": "com_marca", "fonte": "override"},
            {"id": 2, "produto": "b", "marca": None, "origem": None,
             "status": "sem_marca", "fonte": "produção própria"},
            {"id": 3, "produto": "c", "marca": None, "origem": None,
             "status": "pendente", "fonte": "conflito de marcas no nome"},
        ]
        conflitos = [("c", ["A", "B"])]
        pendentes = ["d"]
        conn = MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with patch.object(self.mod, "connect", return_value=conn), \
                    patch.object(self.mod, "calcular", return_value=(plano, conflitos, pendentes)), \
                    patch.object(self.mod, "CAT", tmp), \
                    contextlib.redirect_stdout(out):
                resultado = self.mod.cmd_dry_run(argparse.Namespace())
            self.assertIsNone(resultado)
            conn.set_session.assert_called_once_with(readonly=True, autocommit=True)
            conn.close.assert_called_once()
            csv_path = Path(tmp) / "plano-carga-brand-dryrun.csv"
            self.assertTrue(csv_path.is_file())
            with open(csv_path, encoding="utf-8-sig", newline="") as fh:
                leitor = csv.DictReader(fh, delimiter=";")
                self.assertEqual(leitor.fieldnames,
                                 ["produto", "marca", "origem", "status", "fonte"])
                linhas = list(leitor)
        self.assertEqual(len(linhas), 3)
        self.assertEqual(linhas[0]["produto"], "a")
        self.assertEqual(linhas[0]["marca"], "Marca")
        self.assertEqual(linhas[2]["status"], "pendente")
        texto = out.getvalue()
        self.assertIn("== PLANO (nada foi escrito) ==", texto)
        self.assertIn("total de produtos: 3", texto)
        self.assertIn("== CONFLITOS (1)", texto)
        self.assertIn("== SEM COBERTURA (1)", texto)
        self.assertIn("   d", texto)
        self.assertIn("NENHUMA ESCRITA: sessão READ ONLY.", texto)

    def test_cmd_verify_mostra_estado_e_conta_auditoria_do_lote(self):
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchall.return_value = [
            {"brand_status": "com_marca", "brand_origem": "derivado", "n": 2},
            {"brand_status": None, "brand_origem": None, "n": 1},
        ]
        cur.fetchone.return_value = {"n": 4}
        out = io.StringIO()
        with patch.object(self.mod, "connect", return_value=conn), \
                contextlib.redirect_stdout(out):
            self.mod.cmd_verify(argparse.Namespace(lote="lote-abc"))
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)
        conn.close.assert_called_once()
        sqls = [c.args for c in cur.execute.call_args_list]
        self.assertIn("brand_status", sqls[0][0])
        self.assertEqual(sqls[1], (
            "SELECT count(*) n FROM product_brand_audit WHERE lote=%s", ("lote-abc",)))
        texto = out.getvalue()
        self.assertIn("== estado atual ==", texto)
        self.assertIn("status=com_marca", texto)
        self.assertIn("origem=derivado", texto)
        self.assertIn("auditoria do lote: 4", texto)

    def test_cmd_rollback_sem_eventos_avisa_e_nao_escreve(self):
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchall.return_value = []
        out = io.StringIO()
        with patch.object(self.mod, "connect", return_value=conn), \
                contextlib.redirect_stdout(out):
            self.mod.cmd_rollback(argparse.Namespace(lote="l1", autor="autor"))
        self.assertIn("nenhum evento para esse lote", out.getvalue())
        sqls = [c.args[0] for c in cur.execute.call_args_list]
        self.assertEqual(len(sqls), 1)
        self.assertIn("SELECT product_id, brand_antes, origem", sqls[0])
        self.assertFalse(any("UPDATE" in s or "INSERT" in s for s in sqls))
        conn.close.assert_called_once()
        conn.__enter__.assert_called_once()

    def test_cmd_rollback_restaura_uma_vez_por_produto_e_grava_auditoria(self):
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchall.return_value = [
            {"product_id": "p1", "brand_antes": "Antes", "origem": "derivado"},
            {"product_id": "p1", "brand_antes": "Antes", "origem": "derivado"},
            {"product_id": "p2", "brand_antes": None, "origem": "informado"},
        ]
        out = io.StringIO()
        with patch.object(self.mod, "connect", return_value=conn), \
                contextlib.redirect_stdout(out):
            self.mod.cmd_rollback(argparse.Namespace(lote="l1", autor="autor"))
        chamadas = cur.execute.call_args_list
        updates = [c for c in chamadas if str(c.args[0]).lstrip().startswith("UPDATE products")]
        inserts = [c for c in chamadas if "INSERT INTO product_brand_audit" in c.args[0]]
        self.assertEqual(len(updates), 2)
        self.assertEqual(len(inserts), 2)
        self.assertEqual(updates[0].args[1], ("Antes", "autor", "p1"))
        self.assertEqual(updates[1].args[1], (None, "autor", "p2"))
        self.assertEqual(inserts[0].args[1][0], "p1")
        self.assertIsNone(inserts[0].args[1][1])
        self.assertEqual(inserts[0].args[1][2], "Antes")
        uuid.UUID(inserts[0].args[1][3])
        self.assertEqual(inserts[0].args[1][4], "autor")
        self.assertIn("rollback do lote l1: 2 produto(s) restaurados", out.getvalue())
        conn.close.assert_called_once()

    def test_main_despacha_dry_run_apply_verify_e_rollback(self):
        lote = str(uuid.uuid4())
        casos = [
            (["x", "--dry-run"], "cmd_dry_run", None),
            (["x", "--apply", "--lote", lote, "--autor", "jonas"], "cmd_apply", lote),
            (["x", "--verify", "--lote", lote], "cmd_verify", lote),
            (["x", "--rollback", "--lote", lote], "cmd_rollback", lote),
        ]
        for argv, alvo, lote_esperado in casos:
            with self.subTest(argv=argv):
                with patch("sys.argv", argv), patch.object(self.mod, alvo) as funcao:
                    self.mod.main()
                funcao.assert_called_once()
                args = funcao.call_args.args[0]
                self.assertEqual(args.lote, lote_esperado)
                if alvo == "cmd_apply":
                    self.assertEqual(args.autor, "jonas")
                else:
                    self.assertEqual(args.autor, "hermes-default")


# --------------------------------------------------------------------------
# carregar_atributos_bebidas.py
# --------------------------------------------------------------------------


class TestCarregarBebidasModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_bebidas_modos", "carregar_atributos_bebidas.py")

    def test_variante_com_marca_vazia_nao_quebra_e_remove_marca_do_sabor(self):
        self.assertEqual(self.mod.variante("coca cola zero", "refrigerante", ""), "zero")
        self.assertEqual(self.mod.variante("coca cola zero", "refrigerante", None), "zero")

    def test_ler_plano_coloca_linha_sem_tipo_em_notas(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "bebidas.csv"
            csv_temp(arquivo,
                     ["product_id", "nome", "type_sugerido", "type", "observacao", "marca"],
                     [["p1", "sem tipo", "", "", "", ""],
                      ["p2", "suco", "suco", "", "sabor uva", "Aurora"]],
                     sep=",")
            with patch.object(self.mod, "CSV", str(arquivo)):
                plano, notas = self.mod.ler_plano()
        self.assertEqual([i["product_id"] for i in plano], ["p2"])
        self.assertEqual(plano[0]["variante"], "sabor uva")
        self.assertTrue(any("sem tipo, fora da carga" in n for n in notas))

    def test_aplicar_false_conta_so_eixo_preenchido_sem_executar_sql(self):
        conn, cur = cursor_falso()
        plano = [
            {"product_id": "p1", "nome": "a", "tipo": "suco", "variante": "uva"},
            {"product_id": "p2", "nome": "b", "tipo": "cha", "variante": ""},
        ]
        n = self.mod.aplicar(conn, plano, escrever=False)
        self.assertEqual(n, 3)
        self.assertEqual(cur.execute.call_count, 0)
        conn.cursor.return_value.__enter__.assert_called_once()

    def test_aplicar_true_grava_upsert_por_eixo_nao_vazio(self):
        conn, cur = cursor_falso()
        plano = [
            {"product_id": "p1", "nome": "a", "tipo": "suco", "variante": "uva"},
            {"product_id": "p2", "nome": "b", "tipo": "cha", "variante": ""},
        ]
        n = self.mod.aplicar(conn, plano, escrever=True)
        self.assertEqual(n, 3)
        chamadas = cur.execute.call_args_list
        self.assertEqual(len(chamadas), 3)
        for call in chamadas:
            self.assertIn("INSERT INTO product_attributes", call.args[0])
            self.assertIn("ON CONFLICT (product_id, attribute) DO UPDATE", call.args[0])
        self.assertEqual(chamadas[0].args[1], ("product_type", "suco", "p1"))
        self.assertEqual(chamadas[1].args[1], ("variant", "uva", "p1"))
        self.assertEqual(chamadas[2].args[1], ("product_type", "cha", "p2"))

    def test_dry_run_abre_readonly_mostra_notas_e_sem_sabor(self):
        conn = MagicMock()
        plano = [
            {"product_id": "p1", "nome": "a", "tipo": "suco", "variante": "uva"},
            {"product_id": "p2", "nome": "b", "tipo": "cha", "variante": ""},
        ]
        out = io.StringIO()
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_plano", return_value=(plano, ["nota x"])), \
                contextlib.redirect_stdout(out):
            rc = self.mod.dry_run()
        self.assertEqual(rc, 0)
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        texto = out.getvalue()
        self.assertIn("linhas: 2 | valores: 3", texto)
        self.assertIn("  - nota x", texto)
        self.assertIn("sem sabor (ficará sem variante): b", texto)
        self.assertIn("RESULT: PASS -- plano coerente (dry-run, nada escrito)", texto)

    def test_apply_usa_transacao_e_informa_total(self):
        conn = MagicMock()
        plano = [{"product_id": "p1", "nome": "a", "tipo": "suco", "variante": "uva"}]
        out = io.StringIO()
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_plano", return_value=(plano, [])), \
                patch.object(self.mod, "aplicar", return_value=3) as aplicar, \
                contextlib.redirect_stdout(out):
            rc = self.mod.apply()
        self.assertEqual(rc, 0)
        conectar.assert_called_once_with()
        conn.__enter__.assert_called_once()
        aplicar.assert_called_once_with(conn, plano, escrever=True)
        conn.close.assert_called_once()
        self.assertIn("aplicado: 3 valores em 1 produtos", out.getvalue())

    def test_main_despacha_os_tres_modos_pelo_comum(self):
        for flag, alvo in (("--dry-run", "dry_run"), ("--apply", "apply"),
                           ("--verify", "verify")):
            with self.subTest(flag=flag):
                with patch("sys.argv", ["bebidas.py", flag]), \
                        patch.object(self.mod, "dry_run", return_value=11) as dry, \
                        patch.object(self.mod, "apply", return_value=22) as apl, \
                        patch.object(self.mod, "verify", return_value=33) as ver:
                    rc = self.mod.main()
                self.assertEqual(rc, {"dry_run": 11, "apply": 22, "verify": 33}[alvo])
                chamadas = {"dry_run": dry, "apply": apl, "verify": ver}
                for nome, mock in chamadas.items():
                    self.assertEqual(mock.call_count, 1 if nome == alvo else 0)


class TestGuardaMainDosDoisScripts(unittest.TestCase):
    """O `if __name__ == "__main__"` dos dois scripts que restavam sem execução.

    Roda o arquivo como módulo (runpy) com argv inválido: o argparse recusa antes
    de qualquer conexão, então a guarda executa sem tocar no `.env` nem no banco.
    """

    def test_guard_main_de_carregar_brand(self):
        with patch("sys.argv", ["carregar_brand.py"]), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "carregar_brand.py"), run_name="__main__")
        self.assertEqual(ctx.exception.code, 2)

    def test_guard_main_de_carregar_atributos_bebidas(self):
        with patch("sys.argv", ["carregar_atributos_bebidas.py"]), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "carregar_atributos_bebidas.py"), run_name="__main__")
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()

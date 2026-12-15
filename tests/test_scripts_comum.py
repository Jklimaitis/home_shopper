"""O molde comum dos scripts de lote (`scripts/_comum.py`).

A noite de 12/12 pinou que 15 scripts de catálogo faziam o mesmo em cópia: o
mesmo `conectar` em 10 (DSN do `.env`, `readonly` para modo de leitura), o mesmo
`main` em 13 (um modo entre `--dry-run`, `--apply` e `--verify`) e o mesmo
`limpar` em 3. Cópia que diverge é defeito silencioso: um script gravando sem
`readonly`, um aceitando dois modos juntos, uma normalização que só um deles
ganha.

O que este arquivo pina:

* a decisão que o `conectar` compartilhado carrega — `.env` do projeto,
  `DB_SOCKET_DIR` opcional, `readonly` liga `set_session(readonly=True,
  autocommit=True)`;
* o despacho de modo do `executar_modos` (devolve o rc do modo) e do
  `executar_comandos` (legado, não devolve nada); nenhum modo deixa de ser
  obrigatório, e dois modos juntos são recusados;
* a guarda estrutural: os 15 scripts não voltam a definir o próprio `conectar`,
  `limpar` ou o `main` de lote — se voltarem, este teste quebra e a duplicação
  não renasce em silêncio.

Sem banco e sem rede: `psycopg2.connect` e o `.env` são substituídos.
"""
from __future__ import annotations

import ast
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for caminho in (str(ROOT), str(SCRIPTS)):
    if caminho not in sys.path:
        sys.path.insert(0, caminho)

import _comum  # noqa: E402

SCRIPTS_COM_MAIN_LOTE = (
    "carregar_atributos_bebidas.py", "carregar_atributos_carnes.py",
    "carregar_atributos_higiene.py", "carregar_atributos_hortifruti.py",
    "carregar_atributos_limpeza.py", "carregar_atributos_mercearia.py",
    "carregar_atributos_padaria.py", "corrigir_mercearia_pos_revisao.py",
    "recomputar_base_price.py", "carregar_atributos.py",
    "criar_familias_laticinios.py",
)
SCRIPTS_COM_MAIN_CMD = ("carregar_conteudo.py", "corrigir_base_unit.py")
SCRIPTS_COM_CONECTAR = (
    "carregar_atributos_bebidas.py", "carregar_atributos_carnes.py",
    "carregar_atributos_higiene.py", "carregar_atributos_hortifruti.py",
    "carregar_atributos_limpeza.py", "carregar_atributos_mercearia.py",
    "carregar_atributos_padaria.py", "corrigir_mercearia_pos_revisao.py",
    "criar_familias.py", "normalizar_catalogo.py",
)
SCRIPTS_COM_LIMPAR = (
    "carregar_atributos_higiene.py", "carregar_atributos_limpeza.py",
    "carregar_atributos_mercearia.py",
)


class TestConectarComum(unittest.TestCase):
    """O `.env`, o host e o readonly — a parte que gravaria sem querer."""

    def _env(self, tmp: str, conteudo: str) -> None:
        pasta = Path(tmp) / "projects" / "home_shopper"
        pasta.mkdir(parents=True)
        (pasta / ".env").write_text(conteudo, encoding="utf-8")

    def test_conectar_le_o_env_do_projeto_e_o_host_padrao(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._env(tmp, 'DB_PASSWORD="segredo-falso"\n')
            with patch.dict(os.environ, {"HOME": tmp}, clear=False), \
                    patch.dict(os.environ, {}, clear=False), \
                    patch("psycopg2.connect") as conectar:
                os.environ.pop("DB_SOCKET_DIR", None)
                conn = _comum.conectar()
        kwargs = conectar.call_args.kwargs
        self.assertEqual(kwargs["host"], "/home/hermes")
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["user"], "home_shopper")
        self.assertIn("segredo-falso", kwargs["password"])
        self.assertNotIn('"', kwargs["password"])
        conn.set_session.assert_not_called()
        self.assertIs(conn, conectar.return_value)

    def test_conectar_usa_db_socket_dir_quando_definido(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._env(tmp, "DB_PASSWORD=falso\n")
            with patch.dict(os.environ, {"HOME": tmp, "DB_SOCKET_DIR": "/tmp/socket"}, clear=False), \
                    patch("psycopg2.connect") as conectar:
                _comum.conectar()
        self.assertEqual(conectar.call_args.kwargs["host"], "/tmp/socket")

    def test_readonly_marca_a_sessao_e_nao_readonly_nao(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._env(tmp, "DB_PASSWORD=falso\n")
            with patch.dict(os.environ, {"HOME": tmp}, clear=False), \
                    patch("psycopg2.connect") as conectar:
                _comum.conectar(readonly=True)
                conectar.return_value.set_session.assert_called_once_with(
                    readonly=True, autocommit=True)
            conectar.return_value.reset_mock()
            with patch.dict(os.environ, {"HOME": tmp}, clear=False), \
                    patch("psycopg2.connect") as conectar:
                _comum.conectar(readonly=False)
                conectar.return_value.set_session.assert_not_called()

    def test_conectar_ignora_comentario_e_linha_sem_igual_no_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._env(tmp, "# comentario\nsem_igual\nDB_PASSWORD=ok\n")
            with patch.dict(os.environ, {"HOME": tmp}, clear=False), \
                    patch("psycopg2.connect") as conectar:
                _comum.conectar()
        self.assertIn("ok", conectar.call_args.kwargs["password"])


class TestDespachoDeModo(unittest.TestCase):
    """`--dry-run`, `--apply` e `--verify`: um só, e o rc vem do modo."""

    def _modos(self, retornos=(3, 4, 5)):
        chamadas = []

        def fabricar(nome, rc):
            def funcao():
                chamadas.append(nome)
                return rc
            return funcao

        return (fabricar("dry_run", retornos[0]), fabricar("apply", retornos[1]),
                fabricar("verify", retornos[2])), chamadas

    def test_cada_flag_chama_so_o_proprio_modo_e_devolve_o_rc(self):
        for flag, esperado, rc in (("--dry-run", "dry_run", 3),
                                   ("--apply", "apply", 4),
                                   ("--verify", "verify", 5)):
            with self.subTest(flag=flag):
                (dry, apl, ver), chamadas = self._modos()
                with patch("sys.argv", ["x", flag]), patch("sys.stdout"):
                    codigo = _comum.executar_modos("doc", dry, apl, ver)
                self.assertEqual(chamadas, [esperado])
                self.assertEqual(codigo, rc)

    def test_descricao_do_argparse_e_o_docstring_do_script(self):
        (dry, apl, ver), _ = self._modos()
        with patch("sys.argv", ["x", "--apply"]), patch("sys.stdout"):
            with patch("argparse.ArgumentParser") as Parser:
                Parser.return_value.parse_args.return_value = type(
                    "A", (), {"dry_run": False, "apply": True, "verify": False})()
                _comum.executar_modos("meu doc", dry, apl, ver)
        self.assertEqual(Parser.call_args.kwargs.get("description"), "meu doc")

    def test_nenhum_modo_e_dois_modos_sao_recusados(self):
        (dry, apl, ver), chamadas = self._modos()
        for argv in (["x"], ["x", "--dry-run", "--apply"]):
            with self.subTest(argv=argv), patch("sys.argv", argv), \
                    patch("sys.stderr", io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    _comum.executar_modos("doc", dry, apl, ver)
                self.assertEqual(ctx.exception.code, 2)
        self.assertEqual(chamadas, [])

    def test_executar_comandos_despacha_e_nao_devolve_nada(self):
        (dry, apl, ver), chamadas = self._modos()
        with patch("sys.argv", ["x", "--verify"]):
            resultado = _comum.executar_comandos(dry, apl, ver)
        self.assertIsNone(resultado)
        self.assertEqual(chamadas, ["verify"])


class TestLimparComum(unittest.TestCase):
    """A normalização de `product_type`/`variant` que 3 carregadores dividem."""

    def test_limpar_normaliza_caixa_acento_underscore_e_espaco(self):
        self.assertEqual(_comum.limpar("Sacolão_  de Frutas "), "sacolao de frutas")
        self.assertEqual(_comum.limpar("CAFÉ"), "cafe")
        self.assertEqual(_comum.limpar(None), "")


class TestNaoVoltaADuplicar(unittest.TestCase):
    """Guarda estrutural: o molde continua morando só em `scripts/_comum.py`."""

    @staticmethod
    def _topo(nome_arq):
        arvore = ast.parse((SCRIPTS / nome_arq).read_text(encoding="utf-8"))
        return {n.name: n for n in arvore.body if isinstance(n, ast.FunctionDef)}, arvore

    def test_scripts_de_lote_nao_redefinem_conectar_nem_limpar(self):
        for nome in sorted(set(SCRIPTS_COM_CONECTAR) | set(SCRIPTS_COM_LIMPAR)
                           | set(SCRIPTS_COM_MAIN_LOTE) | set(SCRIPTS_COM_MAIN_CMD)):
            with self.subTest(script=nome):
                fns, _ = self._topo(nome)
                if nome in SCRIPTS_COM_CONECTAR:
                    self.assertNotIn("conectar", fns, f"{nome} voltou a definir conectar")
                if nome in SCRIPTS_COM_LIMPAR:
                    self.assertNotIn("limpar", fns, f"{nome} voltou a definir limpar")

    def test_main_de_lote_delega_ao_modulo_comum(self):
        for nome in SCRIPTS_COM_MAIN_LOTE:
            with self.subTest(script=nome):
                fns, _ = self._topo(nome)
                self.assertIn("main", fns)
                chamadas = [n.func.id for n in ast.walk(fns["main"])
                            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
                self.assertEqual(chamadas, ["executar_modos"])
                args = [a.id for a in fns["main"].body[0].value.args
                        if isinstance(a, ast.Name) and a.id != "__doc__"]
                self.assertEqual(args, ["dry_run", "apply", "verify"])
        for nome in SCRIPTS_COM_MAIN_CMD:
            with self.subTest(script=nome):
                fns, _ = self._topo(nome)
                chamadas = [n.func.id for n in ast.walk(fns["main"])
                            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
                self.assertEqual(chamadas, ["executar_comandos"])

    def test_os_scripts_importam_o_comum(self):
        for nome in sorted(set(SCRIPTS_COM_CONECTAR) | set(SCRIPTS_COM_MAIN_LOTE)
                           | set(SCRIPTS_COM_MAIN_CMD)):
            with self.subTest(script=nome):
                _, arvore = self._topo(nome)
                imports = [n for n in ast.walk(arvore)
                           if isinstance(n, ast.ImportFrom) and n.module == "_comum"]
                self.assertEqual(len(imports), 1, f"{nome} não importa de _comum")
                self.assertTrue(imports[0].names)

    def test_a_conexao_com_psycopg2_esta_so_no_comum(self):
        for nome in SCRIPTS_COM_CONECTAR:
            with self.subTest(script=nome):
                texto = (SCRIPTS / nome).read_text(encoding="utf-8")
                self.assertNotIn("psycopg2.connect", texto,
                                 f"{nome} voltou a abrir conexão própria")


if __name__ == "__main__":
    unittest.main()

"""Modos e ramos restantes dos carregadores e comandos de catalogo.

Segunda passada da cobertura de scripts operacionais (2026-12-17). O que esta
suite pina, e por que:

* os seis `carregar_atributos_*` -- o caminho de `--dry-run`, `--apply` e o
  despacho de `main()`: dry-run le sem escrever e fecha a conexao; apply grava
  um UPSERT por eixo nao vazio numa transacao; erro de plano aparece e reprova.
* `corrigir_base_unit` -- `--verify` imprime a distribuicao de `base_unit` e os
  dois contadores que deveriam ser zero, em sessao readonly.
* `corrigir_mercearia_pos_revisao` -- dry-run com erro reprova; apply bem
  sucedido confirma a transacao; verify acusa categoria nao aplicada.
* `normalizar_catalogo` -- relatorio e verify mostram exemplos; main escolhe o
  modo e abre a conexao readonly exceto no apply.
* `carregar_synonyms` -- o apply faz upsert por par e commita; `connect` le o
  `.env` do projeto com `load_dotenv` sem override.
* `aprender_descricoes` -- os dois caminhos de conexao (DSN ou `.env`) e o
  aviso de conflito no dry-run.
* `nome_fantasia` -- `conectar` sem DSN le a senha do `.env` e usa o socket.
* `criar_convite` -- `main()` despacha `--list` e `--revoke` para as funcoes.
* `curadoria_pedidos` -- `conectar` com RealDictCursor, leitura da proposta,
  resumo do dry-run/apply e cada falha do verify.

Sem banco: conexao, cursor e CSV sao substituidos; nada le o `.env` real.
"""
from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for caminho in (str(ROOT), str(SCRIPTS)):
    if caminho not in sys.path:
        sys.path.insert(0, caminho)


def load_script(nome: str, arquivo: str):
    spec = importlib.util.spec_from_file_location(nome, SCRIPTS / arquivo)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nome] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def conn_cursor(respostas=None):
    conn = MagicMock()
    cur = MagicMock()
    cur.__enter__.return_value = cur
    cur.__exit__.return_value = False
    conn.cursor.return_value = cur
    fila = list(respostas or [])
    cur.fetchone.side_effect = lambda: fila.pop(0) if fila else None
    return conn, cur


def sqls(cur) -> list[str]:
    return [str(c.args[0]) for c in cur.execute.call_args_list]


def csv_temp(caminho: Path, campos: list[str], linhas: list[list[str]], sep: str = ",") -> None:
    with open(caminho, "w", encoding="utf-8-sig", newline="") as fh:
        escritor = csv.writer(fh, delimiter=sep)
        escritor.writerow(campos)
        for linha in linhas:
            escritor.writerow(linha)


def rodar_main(arquivo: str, argv: list[str], *, env=None, patches=None):
    """Executa `scripts/<arquivo>` como `__main__`, capturando SystemExit."""
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch("sys.argv", [arquivo, *argv]))
        for p in (patches or []):
            stack.enter_context(p)
        if env is not None:
            stack.enter_context(patch.dict(os.environ, env, clear=False))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            codigo = None
            try:
                runpy.run_path(str(SCRIPTS / arquivo), run_name="__main__")
            except SystemExit as parada:
                codigo = parada.code
    return codigo, out.getvalue(), err.getvalue()


class TestCarregarAtributosPadaria(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_padaria", "carregar_atributos_padaria.py")

    def test_variante_remove_a_marca_so_quando_sobra_sabor(self):
        # docstring: a marca sai do sabor (já tem coluna própria), mas só se
        # sobrar alguma coisa; e só como palavra inteira.
        self.assertEqual(self.mod.variante("Seven Boys integral", "pao", "Seven Boys"),
                         "integral")
        self.assertEqual(self.mod.variante("rosca de coco Kid", "rosca", "Kid"), "coco")
        self.assertEqual(self.mod.variante("original", "pao", "Original"), "original")
        self.assertEqual(self.mod.variante("kidelicia", "bolo", "Kid"), "kidelicia")
        self.assertEqual(self.mod.variante("de milho", "broa", ""), "milho")

    def test_aplicar_escrever_false_conta_sem_emitir_sql(self):
        conn, cur = conn_cursor()
        plano = [{"product_id": "p1", "nome": "x", "tipo": "pao", "variante": "integral"},
                 {"product_id": "p2", "nome": "y", "tipo": "broa", "variante": ""}]
        self.assertEqual(self.mod.aplicar(conn, plano, escrever=False), 3)
        self.assertEqual(sqls(cur), [])

    def test_aplicar_escrever_true_faz_upsert_por_eixo_nao_vazio(self):
        conn, cur = conn_cursor()
        plano = [{"product_id": "p1", "nome": "x", "tipo": "pao", "variante": "integral"}]
        self.assertEqual(self.mod.aplicar(conn, plano, escrever=True), 2)
        chamadas = cur.execute.call_args_list
        self.assertEqual(chamadas[0].args[1], ("product_type", "pao", "p1"))
        self.assertEqual(chamadas[1].args[1], ("variant", "integral", "p1"))
        self.assertIn("ON CONFLICT (product_id, attribute) DO UPDATE", chamadas[0].args[0])

    def test_dry_run_mostra_linhas_notas_e_sem_sabor_sem_escrever(self):
        conn, _ = conn_cursor()
        plano = [{"product_id": "p1", "nome": "broa", "tipo": "broa", "variante": ""}]
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_plano", return_value=(plano, ["sem marca"])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 0)
        texto = saida.getvalue()
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("linhas: 1 | valores: 1", texto)
        self.assertIn("  - sem marca", texto)
        self.assertIn("sem sabor (ficará sem variante): broa", texto)
        self.assertIn("RESULT: PASS -- plano coerente", texto)

    def test_apply_aplica_plano_numa_transacao_e_imprime_total(self):
        conn, _ = conn_cursor()
        plano = [{"product_id": "p1", "nome": "x", "tipo": "pao", "variante": "integral"}]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_plano", return_value=(plano, [])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 0)
        conn.__enter__.assert_called_once()
        conn.close.assert_called_once()
        self.assertIn("aplicado: 2 valores em 1 produtos", saida.getvalue())

    def test_main_despacha_os_tres_modos(self):
        for flag, alvo in (("--dry-run", "dry_run"), ("--apply", "apply"),
                           ("--verify", "verify")):
            with self.subTest(flag=flag), patch.object(self.mod, alvo, return_value=7) as funcao, \
                    patch("sys.argv", ["x", flag]):
                self.assertEqual(self.mod.main(), 7)
            funcao.assert_called_once()

    def test_arquivo_como_main_expoe_systemexit(self):
        codigo, _, _ = rodar_main("carregar_atributos_padaria.py", ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestCarregarAtributosHortifruti(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_hortifruti", "carregar_atributos_hortifruti.py")

    def test_aplicar_grava_product_type_e_variety_quando_ha_valor(self):
        conn, cur = conn_cursor()
        plano = [{"product_id": "p1", "nome": "alface", "tipo": "alface",
                  "variedade": "crespa"},
                 {"product_id": "p2", "nome": "batata", "tipo": "batata",
                  "variedade": ""}]
        self.assertEqual(self.mod.aplicar(conn, plano, escrever=False), 3)
        self.assertEqual(sqls(cur), [])
        conn, cur = conn_cursor()
        self.assertEqual(self.mod.aplicar(conn, plano, escrever=True), 3)
        self.assertEqual(cur.execute.call_args_list[1].args[1],
                         ("variety", "crespa", "p1"))

    def test_dry_run_imprime_produtos_com_variedade_e_notas(self):
        conn, _ = conn_cursor()
        plano = [{"product_id": "p1", "nome": "alface", "tipo": "alface",
                  "variedade": "crespa"}]
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_plano", return_value=(plano, ["tipo corrigido"])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 0)
        texto = saida.getvalue()
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("produtos: 1 | valores: 2", texto)
        self.assertIn("com variedade: 1", texto)
        self.assertIn("  - tipo corrigido", texto)
        self.assertIn("RESULT: PASS", texto)

    def test_apply_grava_e_imprime_o_total(self):
        conn, _ = conn_cursor()
        plano = [{"product_id": "p1", "nome": "alface", "tipo": "alface",
                  "variedade": "crespa"}]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_plano", return_value=(plano, [])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 0)
        conn.__enter__.assert_called_once()
        self.assertIn("aplicado: 2 valores em 1 produtos", saida.getvalue())

    def test_main_e_arquivo_como_main(self):
        for flag, alvo in (("--dry-run", "dry_run"), ("--apply", "apply"),
                           ("--verify", "verify")):
            with patch.object(self.mod, alvo, return_value=5) as funcao, \
                    patch("sys.argv", ["x", flag]):
                self.assertEqual(self.mod.main(), 5)
            funcao.assert_called_once()
        codigo, _, _ = rodar_main("carregar_atributos_hortifruti.py", ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestCarregarAtributosCarnes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_carnes", "carregar_atributos_carnes.py")

    def test_dry_run_lista_produtos_especies_e_notas(self):
        conn, _ = conn_cursor()
        plano = [{"product_id": "p1", "nome": "picanha", "species": "bovino",
                  "cut": "picanha inteira", "seasoning": ""}]
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_plano", return_value=(plano, ["sem espécie"])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 0)
        texto = saida.getvalue()
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("produtos: 1 | valores: 2", texto)
        self.assertIn("  - sem espécie", texto)
        self.assertIn("species=bovino, cut=picanha inteira", texto)
        self.assertIn("RESULT: PASS", texto)

    def test_apply_grava_transacao_e_imprime_total(self):
        conn, _ = conn_cursor()
        plano = [{"product_id": "p1", "nome": "picanha", "species": "bovino",
                  "cut": "picanha inteira", "seasoning": ""}]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_plano", return_value=(plano, [])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 0)
        conn.__enter__.assert_called_once()
        self.assertIn("aplicado: 2 valores em 1 produtos", saida.getvalue())

    def test_main_e_arquivo_como_main(self):
        for flag, alvo in (("--dry-run", "dry_run"), ("--apply", "apply"),
                           ("--verify", "verify")):
            with patch.object(self.mod, alvo, return_value=4) as funcao, \
                    patch("sys.argv", ["x", flag]):
                self.assertEqual(self.mod.main(), 4)
            funcao.assert_called_once()
        codigo, _, _ = rodar_main("carregar_atributos_carnes.py", ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestCarregarAtributosGeneric(unittest.TestCase):
    """Mercearia, Higiene e Limpeza: dry-run, apply e main."""

    MODULOS = {
        "mercearia": "hs_resto_mercearia",
        "higiene": "hs_resto_higiene",
        "limpeza": "hs_resto_limpeza",
    }
    ARQUIVOS = {
        "mercearia": "carregar_atributos_mercearia.py",
        "higiene": "carregar_atributos_higiene.py",
        "limpeza": "carregar_atributos_limpeza.py",
    }

    @classmethod
    def setUpClass(cls):
        cls.mods = {nome: load_script(cls.MODULOS[nome], cls.ARQUIVOS[nome])
                    for nome in cls.MODULOS}

    def _plano(self):
        return [{"product_id": "p1", "nome": "x", "tipo": "sabonete",
                 "variante": "lavanda", "categoria": None}]

    def test_dry_run_imprime_retidas_notas_e_pass(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                conn, _ = conn_cursor()
                with patch.object(mod, "conectar", return_value=conn) as conectar, \
                        patch.object(mod, "ler_plano",
                                     return_value=(self._plano(), ["nota x"], ["retida x"])), \
                        patch.object(mod, "aplicar",
                                     return_value={"valores": 2, "movidos": 0, "erros": []}), \
                        redirect_stdout(io.StringIO()) as saida:
                    self.assertEqual(mod.dry_run(), 0)
                texto = saida.getvalue()
                conectar.assert_called_once_with(readonly=True)
                conn.close.assert_called_once()
                self.assertIn("linhas no plano: 1 | valores: 2", texto)
                self.assertIn("retidas: 1", texto)
                self.assertIn("  - retida x", texto)
                self.assertIn("correções e normalizações: 1", texto)
                self.assertIn("  - nota x", texto)
                self.assertIn("RESULT: PASS", texto)

    def test_apply_sucesso_usa_transacao_e_imprime_resumo(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                conn, _ = conn_cursor()
                with patch.object(mod, "conectar", return_value=conn), \
                        patch.object(mod, "ler_plano", return_value=(self._plano(), [], [])), \
                        patch.object(mod, "aplicar",
                                     return_value={"valores": 2, "movidos": 1, "erros": []}), \
                        redirect_stdout(io.StringIO()) as saida:
                    self.assertEqual(mod.apply(), 0)
                conn.__enter__.assert_called_once()
                conn.close.assert_called_once()
                self.assertIn("aplicado: 2 valores | categorias trocadas: 1",
                              saida.getvalue())

    def test_apply_com_erro_imprime_e_reprova(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                conn, _ = conn_cursor()
                with patch.object(mod, "conectar", return_value=conn), \
                        patch.object(mod, "ler_plano", return_value=([], [], [])), \
                        patch.object(mod, "aplicar",
                                     return_value={"valores": 0, "movidos": 0,
                                                   "erros": ["categoria ausente: X"]}), \
                        redirect_stdout(io.StringIO()) as saida:
                    self.assertEqual(mod.apply(), 1)
                self.assertIn("  ERRO: categoria ausente: X", saida.getvalue())

    def test_main_despacha_os_tres_modos(self):
        for nome, mod in self.mods.items():
            for flag, alvo in (("--dry-run", "dry_run"), ("--apply", "apply"),
                               ("--verify", "verify")):
                with self.subTest(planilha=nome, flag=flag), \
                        patch.object(mod, alvo, return_value=3) as funcao, \
                        patch("sys.argv", ["x", flag]):
                    self.assertEqual(mod.main(), 3)
                funcao.assert_called_once()

    def test_arquivo_como_main(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                codigo, _, _ = rodar_main(self.ARQUIVOS[nome], ["--modo-inexistente"])
                self.assertEqual(codigo, 2)


class TestRegrasEspecificasDosCarregadores(unittest.TestCase):
    """Ramos declarados por planilha que dependem de RETIDAS/NORMALIZACOES."""

    @classmethod
    def setUpClass(cls):
        cls.higiene = load_script("hs_resto_higiene_regras", "carregar_atributos_higiene.py")
        cls.limpeza = load_script("hs_resto_limpeza_regras", "carregar_atributos_limpeza.py")

    def test_higiene_respeita_retidas_e_normalizacoes_declaradas(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "produto", "variante"],
                     [["p1", "sabonete", "sabonete", "var"],
                      ["p2", "retido", "tipo", ""]])
            with patch.object(self.higiene, "CSV", str(arquivo)), \
                    patch.object(self.higiene, "RETIDAS", {"retido": "motivo"}), \
                    patch.object(self.higiene, "NORMALIZACOES",
                                 {"sabonete": {"produto": "sabonete liquido",
                                               "variante": "lavanda"}}):
                plano, notas, retidas = self.higiene.ler_plano()
        self.assertEqual(retidas, ["retido: motivo"])
        self.assertEqual(plano[0]["tipo"], "sabonete liquido")
        self.assertEqual(plano[0]["variante"], "lavanda")
        self.assertIn("sabonete: tipo 'sabonete' -> 'sabonete liquido'", notas)
        self.assertIn("sabonete: variante 'var' -> 'lavanda'", notas)

    def test_limpeza_move_categoria_sem_tipo_preenchido(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "produto", "variante"],
                     [["p1", "prod x", "", ""]])
            with patch.object(self.limpeza, "CSV", str(arquivo)), \
                    patch.object(self.limpeza, "MUDANCA_CATEGORIA",
                                 {"prod x": "Utilidades domésticas"}):
                plano, notas, retidas = self.limpeza.ler_plano()
        self.assertEqual(retidas, [])
        self.assertEqual(plano[0]["categoria"], "Utilidades domésticas")
        self.assertEqual(plano[0]["tipo"], "")
        self.assertIn("prod x: movido de categoria sem tipo preenchido", notas)


class TestCorrigirBaseUnitVerify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_corrigir_base_unit", "corrigir_base_unit.py")

    def test_verify_imprime_distribuicao_e_contadores_zeraveis(self):
        conn, cur = conn_cursor(respostas=[(3,), (1,)])
        cur.fetchall.return_value = [("G", 267), ("UN", 100)]
        with patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar, \
                redirect_stdout(io.StringIO()) as saida:
            self.mod.cmd_verify()
        texto = saida.getvalue()
        conectar.assert_called_once_with(self.mod.DSN)
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)
        self.assertIn("== products.base_unit ==", texto)
        self.assertIn("   G: 267", texto)
        self.assertIn("   UN: 100", texto)
        self.assertIn("FIXED com factor_base <> conteudo (deveria ser 0): 3", texto)
        self.assertIn("sale_unit NULL (deveria ser 0): 1", texto)
        conn.close.assert_called_once()

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("corrigir_base_unit.py", ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestCorrigirMerceariaPosRevisao(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_corrigir_mercearia",
                              "corrigir_mercearia_pos_revisao.py")

    def test_dry_run_com_erro_imprime_e_reprova(self):
        conn, _ = conn_cursor()
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "resolver",
                             return_value=([], ["produto inexistente: x"])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 1)
        texto = saida.getvalue()
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("ERROS:", texto)
        self.assertIn("  - produto inexistente: x", texto)

    def test_apply_sucesso_confirma_transacao_e_imprime_resumo(self):
        conn, _ = conn_cursor()
        plano = [{"id": "p1", "nome_atual": "x", "categoria_id": "c1",
                  "categoria": "Carnes", "eixos": {"species": "frango"}}]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "resolver", return_value=(plano, [])), \
                patch.object(self.mod, "aplicar",
                             return_value={"valores": 2, "limpos": 1, "movidos": 0}), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 0)
        conn.__enter__.assert_called_once()
        conn.close.assert_called_once()
        self.assertIn("aplicado: 2 valores, 1 removidos, categorias trocadas: 0",
                      saida.getvalue())

    def test_verify_acusa_categoria_nao_aplicada(self):
        conn, cur = conn_cursor(respostas=[("Mercearia",)])
        plano = [{"id": "p1", "nome_atual": "chiksupre300gr",
                  "categoria_id": "c1", "categoria": "Carnes", "eixos": {}}]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "resolver", return_value=(plano, [])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.verify(), 1)
        texto = saida.getvalue()
        self.assertIn("chiksupre300gr: categoria não aplicada", texto)
        self.assertIn("divergências: 1", texto)
        self.assertIn("RESULT: FAIL", texto)

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("corrigir_mercearia_pos_revisao.py",
                                  ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestNormalizarCatalogo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_normalizar", "normalizar_catalogo.py")

    def test_relatorio_mostra_contagens_e_amostras(self):
        marcas = [{"id": "p1", "antes": "ACME", "depois": "acme"},
                  {"id": "p2", "antes": "ACME", "depois": "acme"}]
        nomes = [{"id": "p1", "antes": "X  Y", "depois": "X Y"}]
        eixos = [{"id": "a1", "eixo": "product_type", "antes": "ARROZ", "depois": "arroz"}]
        with redirect_stdout(io.StringIO()) as saida:
            self.mod.relatorio(marcas, nomes, eixos)
        texto = saida.getvalue()
        self.assertIn("marcas a normalizar: 2", texto)
        # cada amostra diz de qual campo veio (o parâmetro `campo` de exemplo())
        self.assertIn("    brand: 'ACME' -> 'acme'  (2 produto(s))", texto)
        self.assertIn("nomes a normalizar:  1", texto)
        self.assertIn("    name: 'X  Y' -> 'X Y'  (1 produto(s))", texto)
        self.assertIn("valores de eixo:     1", texto)
        self.assertIn("    product_type: 'ARROZ' -> 'arroz'", texto)

    def test_verificar_imprime_exemplo_de_nome_e_reprova(self):
        conn = MagicMock()
        with patch.object(self.mod, "coletar", return_value=(
                [], [{"id": "p1", "antes": "X  Y", "depois": "X Y"}], [])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.verificar(conn), 1)
        texto = saida.getvalue()
        self.assertIn("  nome:  'X  Y' -> 'X Y'", texto)
        self.assertIn("RESULT: FAIL", texto)

    def test_main_dry_run_apply_verify(self):
        conn = MagicMock()
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "coletar", return_value=([], [], [])), \
                patch.object(self.mod, "relatorio") as relatorio, \
                patch("sys.argv", ["normalizar_catalogo.py"]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.main(), 0)
        relatorio.assert_called_once_with([], [], [])
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("(dry-run: nada foi escrito)", saida.getvalue())

        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "aplicar", return_value=0) as aplicar, \
                patch("sys.argv", ["normalizar_catalogo.py", "--apply"]):
            self.assertEqual(self.mod.main(), 0)
        conectar.assert_called_once_with(readonly=False)
        aplicar.assert_called_once_with(conn)

        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "verificar", return_value=1) as verificar, \
                patch("sys.argv", ["normalizar_catalogo.py", "--verify"]):
            self.assertEqual(self.mod.main(), 1)
        conectar.assert_called_once_with(readonly=True)
        verificar.assert_called_once_with(conn)

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("normalizar_catalogo.py", ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestCarregarSynonymsApply(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_synonyms", "carregar_synonyms.py")

    def test_connect_chama_load_dotenv_e_usa_o_ambiente(self):
        conn = MagicMock()
        with patch.object(self.mod, "load_dotenv") as load_dotenv, \
                patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar, \
                patch.dict(os.environ, {"DB_HOST": "db", "DB_PORT": "5433",
                                        "DB_NAME": "hs", "DB_USER": "u",
                                        "DB_PASSWORD": "p"}, clear=False):
            self.assertIs(self.mod.connect(), conn)
        load_dotenv.assert_called_once_with(self.mod.ROOT / ".env", override=False)
        self.assertEqual(conectar.call_args.kwargs,
                         {"host": "db", "port": "5433", "dbname": "hs",
                          "user": "u", "password": "p"})

    def test_apply_faz_upsert_e_commita(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "seed.tsv"
            arquivo.write_text("refri\tRefrigerante\tbebidas\n", encoding="utf-8")
            conn = MagicMock()
            cur = MagicMock()
            cur.fetchone.return_value = (0,)
            with patch("sys.argv", ["x", "--file", str(arquivo), "--apply"]), \
                    patch.object(self.mod, "connect", return_value=conn), \
                    patch.object(self.mod, "tuple_cursor") as cursor, \
                    patch.object(self.mod, "load", return_value={}), \
                    redirect_stdout(io.StringIO()) as saida:
                cursor.return_value.__enter__.return_value = cur
                self.assertEqual(self.mod.main(), 0)
        insert = [c for c in cur.execute.call_args_list if "INSERT INTO synonyms" in c.args[0]]
        self.assertEqual(len(insert), 1)
        self.assertIn("ON CONFLICT (term, scope) DO UPDATE SET expands_to = EXCLUDED.expands_to",
                      insert[0].args[0])
        self.assertEqual(insert[0].args[1], ("refri", "refrigerante", "bebidas"))
        conn.commit.assert_called_once()
        conn.close.assert_called_once()
        self.assertIn("gravados 1 par(es)", saida.getvalue())

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("carregar_synonyms.py", [])
        self.assertEqual(codigo, 2)


class TestAprenderDescricoesRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_aprender", "aprender_descricoes.py")

    def test_conectar_prefere_dsn_e_cai_no_env_com_real_dict_cursor(self):
        conn = MagicMock()
        with patch.dict(os.environ, {"HS_DB_DSN": "postgresql://x/y"}, clear=False), \
                patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar:
            self.assertIs(self.mod.conectar(), conn)
        self.assertEqual(conectar.call_args.args[0], "postgresql://x/y")
        self.assertIs(conectar.call_args.kwargs["cursor_factory"],
                      self.mod.psycopg2.extras.RealDictCursor)

        with patch.dict(os.environ, {"HS_DB_DSN": ""}, clear=False), \
                patch("builtins.open", return_value=io.StringIO('DB_PASSWORD="segredo"\n')), \
                patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar:
            self.assertIs(self.mod.conectar(), conn)
        kwargs = conectar.call_args.kwargs
        self.assertEqual(kwargs["host"], "/home/hermes")
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["user"], "home_shopper")
        self.assertEqual(kwargs["password"], "segredo")
        self.assertIs(kwargs["cursor_factory"], self.mod.psycopg2.extras.RealDictCursor)

    def test_dry_run_imprime_conflito_sem_tocar_no_mapeamento(self):
        conn, cur = conn_cursor()
        cur.fetchall.side_effect = [
            [{"description_raw": "ARROZ TIO JOAO 5KG", "sale_unit": "UN",
              "store_id": "s1", "presentation_id": "p9"}],
            [{"presentation_id": "p1"}],
        ]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.dict(os.environ, {"CATALOG_ADMIN_USER_IDS":
                                        "00000000-0000-4000-8000-00000000000a"}), \
                patch("sys.argv", ["x", "--dry-run"]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.main(), 0)
        texto = saida.getvalue()
        self.assertIn("mapeamentos novos: 0 | conflitos (não tocados): 1", texto)
        self.assertIn("conflito: 'ARROZ TIO JOAO 5KG' -> apresentação p9", texto)
        self.assertFalse(any("INSERT" in str(c.args[0])
                             for c in cur.execute.call_args_list))

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("aprender_descricoes.py", [])
        self.assertEqual(codigo, 2)


class TestNomeFantasiaConectar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_nome_fantasia", "nome_fantasia.py")

    def test_conectar_sem_dsn_le_env_e_usa_socket(self):
        conn = MagicMock()
        with patch.dict(os.environ, {"HS_DB_DSN": ""}, clear=False), \
                patch("builtins.open", return_value=io.StringIO('DB_PASSWORD="segredo"\n')), \
                patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar:
            self.assertIs(self.mod.conectar(), conn)
        kwargs = conectar.call_args.kwargs
        self.assertEqual(kwargs["host"], "/home/hermes")
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["user"], "home_shopper")
        self.assertEqual(kwargs["password"], "segredo")
        self.assertIs(kwargs["cursor_factory"], self.mod.psycopg2.extras.RealDictCursor)

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("nome_fantasia.py", ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestCriarConviteMain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_criar_convite", "criar_convite.py")

    def test_main_despacha_list_e_revoke_e_fecha_conexao(self):
        conn = MagicMock()
        with patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod, "_list", return_value=7) as listar, \
                patch("sys.argv", ["criar_convite.py", "--list"]):
            self.assertEqual(self.mod.main(), 7)
        listar.assert_called_once_with(conn)
        conn.close.assert_called_once()

        conn = MagicMock()
        with patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod, "_revoke", return_value=5) as revogar, \
                patch("sys.argv", ["criar_convite.py", "--revoke", "CODIGO"]):
            self.assertEqual(self.mod.main(), 5)
        revogar.assert_called_once_with(conn, "CODIGO")
        conn.close.assert_called_once()

    def test_arquivo_como_main(self):
        codigo, texto, _ = rodar_main("criar_convite.py", ["--days", "0"],
                                      patches=[patch("dotenv.load_dotenv")])
        self.assertEqual(codigo, 1)
        self.assertIn("validade fora da faixa", texto)


class TestCuradoriaPedidosRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_curadoria", "curadoria_pedidos.py")

    def test_conectar_le_env_e_abre_readonly_quando_pedido(self):
        conn = MagicMock()
        with patch("builtins.open", return_value=io.StringIO('DB_PASSWORD="segredo"\n')), \
                patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar:
            self.assertIs(self.mod.conectar(readonly=True), conn)
        kwargs = conectar.call_args.kwargs
        self.assertEqual(kwargs["host"], "/home/hermes")
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["user"], "home_shopper")
        self.assertEqual(kwargs["password"], "segredo")
        self.assertIs(kwargs["cursor_factory"], self.mod.psycopg2.extras.RealDictCursor)
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)

        conn = MagicMock()
        with patch("builtins.open", return_value=io.StringIO('DB_PASSWORD="segredo"\n')), \
                patch.object(self.mod.psycopg2, "connect", return_value=conn):
            self.mod.conectar(readonly=False)
        conn.set_session.assert_not_called()

    def test_ler_proposta_le_a_lista_de_itens(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "proposta.json"
            caminho.write_text(json.dumps({"itens": [{"chave": "k1"}]}), encoding="utf-8")
            with patch.object(self.mod, "JSON", str(caminho)):
                self.assertEqual(self.mod.ler_proposta(), [{"chave": "k1"}])

    def test_dry_run_imprime_itens_e_reprova_com_erros(self):
        conn = MagicMock()
        item = {"chave": "k1", "nome": "Arroz", "categoria": "Mercearia",
                "apresentacao": {"content_quantity": 5, "content_unit": "KG",
                                 "sale_unit": "KG"}}
        plano = [{"item": item, "categoria_id": "c1",
                  "pedidos": [{"id": "r1", "nome": "ARROZ"}]}]
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_proposta", return_value=[item]), \
                patch.object(self.mod, "diagnosticar", return_value=(plano, ["erro x"])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 1)
        texto = saida.getvalue()
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("itens na proposta: 1 | pedidos cobertos: 1", texto)
        self.assertIn("Arroz", texto)
        self.assertIn("pedidos=1", texto)
        self.assertIn("ERROS:", texto)
        self.assertIn("  - erro x", texto)

        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_proposta", return_value=[]), \
                patch.object(self.mod, "diagnosticar", return_value=([], [])), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 0)
        self.assertIn("RESULT: PASS -- proposta coerente", saida.getvalue())

    def test_apply_imprime_resumo_puladas_falhas_e_reprova_se_falhar(self):
        conn = MagicMock()
        resumo = {"produtos": 1, "pedidos": 2, "religadas": 0, "consolidadas": 0,
                  "puladas": ["ARROZ: nota CONSOLIDATED"], "falhas": ["ARROZ: travada"]}
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_proposta", return_value=[]), \
                patch.object(self.mod, "diagnosticar", return_value=([], [])), \
                patch.object(self.mod, "criar", return_value=resumo), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 1)
        texto = saida.getvalue()
        conn.close.assert_called_once()
        self.assertIn("produtos: 1 | pedidos fechados: 2 | linhas religadas: 0 | "
                      "em nota consolidada: 0", texto)
        self.assertIn("  NAO RELIGADA: ARROZ: nota CONSOLIDATED", texto)
        self.assertIn("  FALHA: ARROZ: travada", texto)

        resumo = {**resumo, "falhas": [], "puladas": []}
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_proposta", return_value=[]), \
                patch.object(self.mod, "diagnosticar", return_value=([], [])), \
                patch.object(self.mod, "criar", return_value=resumo), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(self.mod.apply(), 0)

    def test_verify_aponta_categoria_apresentacao_e_eixos_errados(self):
        conn, cur = conn_cursor(respostas=[
            {"name": "Outra", "apre": 0, "eixos": 1},
            {"n": 0},
        ])
        item = {"nome": "Arroz", "categoria": "Mercearia",
                "eixos": {"product_type": "arroz", "variant": "tipo1"}}
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_proposta", return_value=[item]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.verify(), 1)
        texto = saida.getvalue()
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("Arroz: categoria Outra ≠ Mercearia", texto)
        self.assertIn("Arroz: sem apresentação", texto)
        self.assertIn("Arroz: 1 eixos de 2", texto)
        self.assertIn("RESULT: FAIL", texto)

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("curadoria_pedidos.py", [])
        self.assertEqual(codigo, 2)


if __name__ == "__main__":
    unittest.main()

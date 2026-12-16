"""A familia de carga de catalogo: 11 scripts, zero comando executado.

`V-04` (2026-12-11) mediu 28 scripts sem nenhuma linha exercitada por teste.
Onze deles sao os carregadores que escrevem atributo de produto: os oito
`carregar_atributos*`, mais `carregar_brand`, `carregar_conteudo` e
`carregar_synonyms`.

O risco aqui nao e a tela: e o catalogo. Uma normalizacao que deixe de aplicar, ou
uma linha retida que volte a entrar, muda a familia que a Tela 2 usa para oferecer
alternativa -- e ninguem ve. O que esta suite pina:

* a leitura do plano (CSV -> dict), com as decisoes declaradas de cada planilha:
  retida, mudanca de categoria, correcao de grafia, variante que repetia o tipo;
* `aplicar(..., escrever=False)` nao emite INSERT/UPDATE -- dry-run e leitura,
  nao "quase escrita";
* `aplicar(..., escrever=True)` grava um UPSERT por eixo nao vazio, e conta erro
  de categoria ausente/produto inexistente sem gravar a linha;
* as regras puras que decidem marca e variante (`resolve_marcas`, `variante`,
  `tokens`, `CONV`), porque sao elas que separam familia.

Sem banco e sem rede: a conexao e substituida; os CSVs sao fixtures em diretorio
temporario.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import os
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT))


def load_script(nome: str, arquivo: str):
    spec = importlib.util.spec_from_file_location(nome, SCRIPTS / arquivo)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nome] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def csv_temp(caminho: Path, campos: list[str], linhas: list[list[str]], *, sep: str = ",") -> None:
    csv_str = ""
    buf = Path(caminho)
    with open(buf, "w", encoding="utf-8-sig", newline="") as fh:
        escritor = csv.writer(fh, delimiter=sep)
        escritor.writerow(campos)
        for linha in linhas:
            escritor.writerow(linha)


def cursor_falso(executes: list[tuple[str, tuple]] | None = None, respostas=None):
    """Cursor que registra o SQL e devolve respostas na ordem dada."""
    cur = MagicMock()
    registrados = executes if executes is not None else []
    fila = list(respostas or [])

    def executar(sql, params=None):
        registrados.append((sql, params))
        return None

    cur.execute.side_effect = executar
    cur.fetchone.side_effect = lambda: fila.pop(0) if fila else None
    cur.fetchall.return_value = []
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    return conn, cur, registrados


class TestFamiliaAtributosGenericos(unittest.TestCase):
    """higiene, limpeza e mercearia compartilham ler_plano/aplicar."""

    MODULOS = {
        "higiene": ("hs_carregar_higiene", "carregar_atributos_higiene.py"),
        "limpeza": ("hs_carregar_limpeza", "carregar_atributos_limpeza.py"),
        "mercearia": ("hs_carregar_mercearia", "carregar_atributos_mercearia.py"),
    }

    @classmethod
    def setUpClass(cls):
        cls.mods = {k: load_script(n, f) for k, (n, f) in cls.MODULOS.items()}

    def test_limpar_tira_acento_maiuscula_e_espaco_repetido(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                self.assertEqual(mod.limpar("  ÁGUA  Sanitária_5L "), "agua sanitaria 5l")
                self.assertEqual(mod.limpar(None), "")
                self.assertEqual(mod.limpar("Pão_de_Forma"), "pao de forma")

    def test_ler_plano_aplica_correcao_e_esvazia_variante_repetida(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                errado = next(iter(mod.CORRECOES), None) if mod.CORRECOES else None
                linhas = [["p2", "arroz", "Arroz", "Arroz"],
                          ["p3", "sem tipo", "", ""]]
                if errado:
                    certo = mod.CORRECOES[errado]
                    linhas.insert(0, ["p1", "cafe", "Café", errado])
                with tempfile.TemporaryDirectory() as tmp:
                    arquivo = Path(tmp) / "plano.csv"
                    csv_temp(arquivo, ["product_id", "nome", "produto", "variante"], linhas)
                    with patch.object(mod, "CSV", str(arquivo)):
                        plano, notas, retidas = mod.ler_plano()
                por_id = {i["product_id"]: i for i in plano}
                if errado:
                    self.assertEqual(por_id["p1"]["variante"], certo)
                self.assertEqual(por_id["p2"]["variante"], "")
                self.assertNotIn("p3", por_id)
                self.assertTrue(any("repetia o tipo" in n for n in notas))
                self.assertTrue(any("sem produto preenchido" in r for r in retidas))


    def test_linha_retida_nao_entra_no_plano(self):
        for nome, mod in self.mods.items():
            if not mod.RETIDAS:
                continue
            with self.subTest(planilha=nome):
                alvo, motivo = next(iter(mod.RETIDAS.items()))
                with tempfile.TemporaryDirectory() as tmp:
                    arquivo = Path(tmp) / "plano.csv"
                    csv_temp(arquivo, ["product_id", "nome", "produto", "variante"],
                             [["p9", alvo, "frango", ""]])
                    with patch.object(mod, "CSV", str(arquivo)):
                        plano, _, retidas = mod.ler_plano()
                self.assertEqual(plano, [])
                self.assertIn(motivo, retidas[0])

    def test_mudanca_de_categoria_sem_tipo_entra_com_categoria(self):
        for nome, mod in self.mods.items():
            if not mod.MUDANCA_CATEGORIA:
                continue
            with self.subTest(planilha=nome):
                alvo, categoria = next(iter(mod.MUDANCA_CATEGORIA.items()))
                with tempfile.TemporaryDirectory() as tmp:
                    arquivo = Path(tmp) / "plano.csv"
                    csv_temp(arquivo, ["product_id", "nome", "produto", "variante"],
                             [["p7", alvo, "", ""]])
                    with patch.object(mod, "CSV", str(arquivo)):
                        plano, notas, _ = mod.ler_plano()
                self.assertEqual(plano[0]["categoria"], categoria)
                self.assertEqual(plano[0]["tipo"], "")
                self.assertTrue(any("movido de categoria" in n for n in notas))

    def test_escrever_false_nao_emite_insert_nem_update(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                plano = [{"product_id": "p1", "nome": "x", "tipo": "limpa",
                          "variante": "lavanda", "categoria": None}]
                conn, cur, registrados = cursor_falso()
                resumo = mod.aplicar(conn, plano, escrever=False)
                self.assertEqual(resumo["valores"], 2)
                self.assertEqual(registrados, [])

    def test_escrever_true_grava_um_upsert_por_eixo_nao_vazio(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                plano = [{"product_id": "p1", "nome": "x", "tipo": "limpa",
                          "variante": "", "categoria": None}]
                conn, cur, registrados = cursor_falso()
                resumo = mod.aplicar(conn, plano, escrever=True)
                self.assertEqual(resumo["valores"], 1)
                self.assertEqual(len(registrados), 1)
                sql, params = registrados[0]
                self.assertIn("INSERT INTO product_attributes", sql)
                self.assertIn("ON CONFLICT (product_id, attribute) DO UPDATE", sql)
                self.assertEqual(params, ("product_type", "limpa", "p1"))

    def test_categoria_ausente_e_erro_sem_gravar_a_linha(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                plano = [{"product_id": "p1", "nome": "x", "tipo": "", "variante": "",
                          "categoria": "Categoria Fantasma"}]
                conn, cur, registrados = cursor_falso(respostas=[None])
                resumo = mod.aplicar(conn, plano, escrever=True)
                self.assertEqual(resumo["erros"], ["categoria ausente: Categoria Fantasma"])
                self.assertEqual(resumo["movidos"], 0)
                self.assertEqual(len(registrados), 1)  # so o SELECT da categoria

    def test_produto_inexistente_e_erro_sem_gravar(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                plano = [{"product_id": "p1", "nome": "x", "tipo": "limpa", "variante": "",
                          "categoria": "Limpeza"}]
                conn, cur, registrados = cursor_falso(respostas=[("cat-1", "Limpeza"), None])
                resumo = mod.aplicar(conn, plano, escrever=True)
                self.assertEqual(resumo["erros"], ["produto inexistente: x"])
                self.assertEqual(len(registrados), 2)
                self.assertTrue(all("UPDATE" not in sql for sql, _ in registrados))

    def test_categoria_diferente_conta_movido_e_atualiza(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                plano = [{"product_id": "p1", "nome": "x", "tipo": "", "variante": "",
                          "categoria": "Mercearia"}]
                conn, cur, registrados = cursor_falso(respostas=[("cat-2", "Mercearia"),
                                                                 ("cat-1",)])
                resumo = mod.aplicar(conn, plano, escrever=True)
                self.assertEqual(resumo["movidos"], 1)
                self.assertTrue(any("UPDATE products SET category_id" in s for s, _ in registrados))

    def test_dry_run_reprova_quando_o_plano_tem_erro(self):
        for nome, mod in self.mods.items():
            with self.subTest(planilha=nome):
                plano = [{"product_id": "p1", "nome": "x", "tipo": "", "variante": "",
                          "categoria": "Fantasma"}]
                conn, _, _ = cursor_falso(respostas=[None])
                with patch.object(mod, "conectar", return_value=conn), \
                        patch.object(mod, "ler_plano", return_value=(plano, [], [])), \
                        patch("sys.stdout"):
                    self.assertEqual(mod.dry_run(), 1)
                conn.close.assert_called_once()


class TestRegrasDeclaradasPorPlanilha(unittest.TestCase):
    """Cada planilha tem decisoes que so valem para ela."""

    def test_higiene_troca_e_por_ampersand_na_variante(self):
        mod = load_script("hs_higiene_amp", "carregar_atributos_higiene.py")
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "produto", "variante"],
                     [["p1", "sabonete", "sabonete", "glicerina & algodao"]])
            with patch.object(mod, "CSV", str(arquivo)):
                plano, notas, _ = mod.ler_plano()
        self.assertEqual(plano[0]["variante"], "glicerina e algodao")
        self.assertTrue(any("->" in n for n in notas))

    def test_limpeza_normaliza_tipo_e_variante_na_mesma_linha(self):
        mod = load_script("hs_limpeza_norm", "carregar_atributos_limpeza.py")
        nome = "limpador azulim pisos lamin.750ml"
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "produto", "variante"],
                     [["p1", nome, "limpador", ""]])
            with patch.object(mod, "CSV", str(arquivo)):
                plano, notas, _ = mod.ler_plano()
        self.assertEqual(plano[0]["tipo"], "limpador de piso")
        self.assertEqual(plano[0]["variante"], "laminado")
        self.assertTrue(any("tipo" in n for n in notas))

    def test_mercearia_move_utensilio_para_utilidades(self):
        mod = load_script("hs_mercearia_cat", "carregar_atributos_mercearia.py")
        nome = "l.seki espatula b un"
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "produto", "variante"],
                     [["p1", nome, "", ""]])
            with patch.object(mod, "CSV", str(arquivo)):
                plano, _, retidas = mod.ler_plano()
        self.assertEqual(plano[0]["categoria"], "Utilidades domésticas")
        self.assertEqual(retidas, [])

    def test_carnes_exige_especie_e_normaliza_os_tres_eixos(self):
        mod = load_script("hs_carnes", "carregar_atributos_carnes.py")
        self.assertEqual(mod.EIXOS, ("species", "cut", "seasoning"))
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "species", "cut", "seasoning"], [
                ["p1", "picanha", "Bovino", "Picanha_Inteira", ""],
                ["p2", "misterio", "", "x", ""],
            ])
            with patch.object(mod, "CSV", str(arquivo)):
                plano, notas = mod.ler_plano()
        self.assertEqual(len(plano), 1)
        self.assertEqual(plano[0]["species"], "bovino")
        self.assertEqual(plano[0]["cut"], "picanha inteira")
        self.assertTrue(any("sem espécie" in n for n in notas))

    def test_carnes_aplicar_conta_so_eixo_preenchido(self):
        mod = load_script("hs_carnes_aplicar", "carregar_atributos_carnes.py")
        plano = [{"product_id": "p1", "nome": "x", "species": "bovino",
                  "cut": "", "seasoning": "barbecue"}]
        conn, cur, registrados = cursor_falso()
        self.assertEqual(mod.aplicar(conn, plano, escrever=False), 2)
        self.assertEqual(registrados, [])
        conn, cur, registrados = cursor_falso()
        self.assertEqual(mod.aplicar(conn, plano, escrever=True), 2)
        self.assertEqual([p[0] for _, p in registrados], ["species", "seasoning"])

    def test_hortifruti_corrige_tipo_e_variedade_e_limpa_apresentacao(self):
        mod = load_script("hs_hortifruti", "carregar_atributos_hortifruti.py")
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "product_type", "variety"], [
                ["p1", "tomilho", "tomilho-limao", ""],
                ["p2", "cogumelo", "cogumelo", "Shimeki"],
                ["p3", "mandioca", "mandioca", "vacuo"],
                ["p4", "abobora", "abobora", "abobora"],
                ["p5", "sem tipo", "", "x"],
            ])
            with patch.object(mod, "CSV", str(arquivo)):
                plano, notas = mod.ler_plano()
        por_id = {i["product_id"]: i for i in plano}
        self.assertEqual(por_id["p1"]["tipo"], "tomilho limao")
        self.assertEqual(por_id["p2"]["variedade"], "shimeji")
        self.assertEqual(por_id["p3"]["variedade"], "")   # apresentacao, nao variedade
        self.assertEqual(por_id["p4"]["variedade"], "")   # repetia o tipo
        self.assertNotIn("p5", por_id)
        self.assertTrue(any("sem tipo" in n for n in notas))

    def test_padaria_tira_o_sabor_do_tipo_e_marca_vazia_gera_nota(self):
        mod = load_script("hs_padaria", "carregar_atributos_padaria.py")
        self.assertEqual(mod.variante("rosca de coco", "rosca", ""), "coco")
        # `tipo` chega ja limpo pelo ler_plano; aqui o comparativo e limpo x limpo.
        self.assertEqual(mod.variante("pão", "pao", ""), "")
        self.assertEqual(mod.variante("de milho", "broa", ""), "milho")

        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "nome", "type_sugerido", "type", "marca"], [
                ["p1", "rosca", "rosca de coco", "coco", "Kid"],
                ["p2", "broa", "broa", "de milho", ""],
                ["p3", "sem tipo", "", "", "X"],
            ])
            with patch.object(mod, "CSV", str(arquivo)):
                plano, notas = mod.ler_plano()
        por_id = {i["product_id"]: i for i in plano}
        self.assertEqual(por_id["p1"]["tipo"], "rosca")
        self.assertEqual(por_id["p1"]["variante"], "coco")
        self.assertEqual(por_id["p2"]["variante"], "milho")
        self.assertNotIn("p3", por_id)
        self.assertTrue(any("sem marca" in n for n in notas))

    def test_bebidas_so_remove_marca_quando_sobra_sabor(self):
        mod = load_script("hs_bebidas", "carregar_atributos_bebidas.py")
        # marca removida do sabor quando ha o que sobrar...
        self.assertEqual(mod.variante("coca cola zero", "refrigerante", "Coca-Cola"), "zero")
        self.assertEqual(mod.variante("suco integral de uva", "suco", "Aurora"), "uva")
        # ACHADO (2026-12-12): "coca original" com marca "Original" perde o
        # sabor -- o token da marca sai e sobra o nome da marca no lugar. O
        # docstring do script diz que o sabor e preservado; o codigo nao faz
        # isso. O comportamento abaixo e o ATUAL, pinado para o dia da correcao.
        self.assertEqual(mod.variante("coca original", "refrigerante", "Original"), "coca")


    def test_bebidas_le_sabor_da_observacao_quando_type_esta_vazio(self):
        mod = load_script("hs_bebidas_obs", "carregar_atributos_bebidas.py")
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo,
                     ["product_id", "nome", "type_sugerido", "type", "observacao", "marca"],
                     [["p1", "suco", "suco integral", "", "sabor uva", "Aurora"]])
            with patch.object(mod, "CSV", str(arquivo)):
                plano, notas = mod.ler_plano()
        self.assertEqual(plano[0]["variante"], "sabor uva")
        self.assertTrue(any("observação" in n for n in notas))


class TestCarregarConteudo(unittest.TestCase):
    """`CONV` e o override decidem o conteudo da apresentacao."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_carregar_conteudo", "carregar_conteudo.py")

    def plano(self, linhas):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "conteudo.csv"
            csv_temp(arquivo,
                     ["presentation_id", "descricao", "content_kind", "content_quantity",
                      "content_unit", "multipack_quantity"],
                     linhas, sep=";")
            with patch.object(self.mod, "CSV_CANONICO", str(arquivo)):
                return self.mod.carregar_plano()

    def test_converte_kg_e_litro_para_grama_e_mililitro(self):
        plano, erros = self.plano([
            ["a", "arroz 5kg", "FIXED", "5", "kg", ""],
            ["b", "leite 1l", "FIXED", "1", "l", ""],
        ])
        self.assertEqual(erros, [])
        self.assertEqual(plano[0][2], ("FIXED", Decimal(5000), "G", None))
        self.assertEqual(plano[1][2], ("FIXED", Decimal(1000), "ML", None))

    def test_multipack_de_unidade_conta_uma_unidade_por_peca(self):
        plano, _ = self.plano([["a", "shampoo 2x", "FIXED", "350", "ml", "2"],
                               ["b", "ovos c/10", "FIXED", "1", "un", "10"]])
        self.assertEqual(plano[0][2], ("FIXED", Decimal(350), "ML", 2))
        self.assertEqual(plano[1][2], ("FIXED", Decimal(1), "UN", 10))

    def test_variavel_e_tipo_desconhecido_nao_recebem_quantidade(self):
        plano, erros = self.plano([["a", "granel", "VARIABLE", "", "kg", ""],
                                   ["b", "caixa", "OUTRO", "1", "un", ""]])
        self.assertEqual([p[2] for p in plano],
                         [("VARIABLE", None, None, None), ("OUTRO", None, None, None)])
        self.assertEqual(erros, [])

    def test_linha_invalida_vai_para_erros_e_nao_para_o_plano(self):
        plano, erros = self.plano([["a", "x", "FIXED", "muito", "kg", ""],
                                   ["b", "y", "FIXED", "1", "saco", ""]])
        self.assertEqual(plano, [])
        self.assertEqual(len(erros), 2)

    def test_override_vence_a_planilha(self):
        pid = next(iter(self.mod.OVERRIDES))
        plano, _ = self.plano([[pid, "palm sh+co", "FIXED", "1", "un", ""]])
        self.assertEqual(plano[0][2], self.mod.OVERRIDES[pid])


class TestCarregarSynonyms(unittest.TestCase):
    """O seed e tabulado; linha invalida PARA o carregamento."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_carregar_synonyms", "carregar_synonyms.py")

    def test_ler_seed_le_tab_ignora_comentario_e_escopo_opcional(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "seed.txt"
            # `acucar -> Açúcar` expande para si mesmo (a normalizacao iguala os
            # dois lados): fica de fora, com aviso.
            arquivo.write_text("# comentario\n\nacucar\tAçúcar\nrefri\tRefrigerante\tbebidas\n",
                               encoding="utf-8")
            with patch("sys.stdout"):
                pares = self.mod.ler_seed(arquivo)
        self.assertEqual(pares, [("refri", "refrigerante", "bebidas")])


    def test_ler_seed_recusa_linha_sem_par(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "seed.txt"
            arquivo.write_text("so_uma_coluna\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                self.mod.ler_seed(arquivo)

    def test_ler_seed_ignora_par_que_expande_para_si_mesmo(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "seed.txt"
            arquivo.write_text("arroz\tArroz\n", encoding="utf-8")
            with patch("sys.stdout"):
                self.assertEqual(self.mod.ler_seed(arquivo), [])

    def test_impacto_conta_o_alcance_de_cada_abreviacao(self):
        cur = MagicMock()
        cur.fetchone.side_effect = [(7,), (0,)]
        with patch("sys.stdout"):
            self.mod.impacto(cur, [("refri", "refrigerante", None),
                                   ("nada", "coisa", None)])
        consultas = [c[0] for c in cur.execute.call_args_list]
        self.assertIn("ILIKE", consultas[0][0])
        self.assertEqual(consultas[0][1], ("%refri%", "%refri%"))

    def test_main_sem_par_no_arquivo_sai_com_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "seed.txt"
            arquivo.write_text("", encoding="utf-8")
            with patch("sys.argv", ["x", "--file", str(arquivo)]), patch("sys.stdout"):
                self.assertEqual(self.mod.main(), 1)

    def test_main_dry_run_nao_grava(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "seed.txt"
            arquivo.write_text("refri\tRefrigerante\n", encoding="utf-8")
            conn = MagicMock()
            cur = MagicMock()
            cur.fetchone.return_value = (0,)
            with patch("sys.argv", ["x", "--file", str(arquivo)]), \
                    patch.object(self.mod, "connect", return_value=conn), \
                    patch.object(self.mod, "tuple_cursor") as cursor, \
                    patch.object(self.mod, "load", return_value={}), \
                    patch("sys.stdout"):
                cursor.return_value.__enter__.return_value = cur
                self.assertEqual(self.mod.main(), 0)
            escritas = [c for c in cur.execute.call_args_list if "INSERT INTO synonyms" in c[0][0]]
            self.assertEqual(escritas, [])
            self.assertFalse(conn.commit.called)
            conn.close.assert_called_once()


class TestCarregarAtributosLaticinios(unittest.TestCase):
    """A planilha de Laticinios: valor vazio nao escreve nada (desconhecido)."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_carregar_laticinios", "carregar_atributos.py")

    def linha(self, **over):
        base = {"produto": "", "gordura": "", "variante": "", "sem_lactose": ""}
        base.update(over)
        return base

    def test_valores_da_linha_mapeia_eixo_para_coluna_e_ignora_vazio(self):
        valores = self.mod.valores_da_linha(self.linha(
            produto="iogurte", gordura="desnatado", sem_lactose="TRUE"))
        self.assertEqual(valores["product_type"], ("value_text", "iogurte"))
        self.assertEqual(valores["fat_content"], ("value_text", "desnatado"))
        self.assertEqual(valores["lactose_free"], ("value_boolean", True))
        self.assertNotIn("variant", valores)   # variante vazia = desconhecido

    def test_sem_lactose_aceita_so_true_ou_false(self):
        self.assertEqual(self.mod.valores_da_linha(self.linha(sem_lactose="FALSE")),
                         {"lactose_free": ("value_boolean", False)})
        with self.assertRaises(ValueError):
            self.mod.valores_da_linha(self.linha(sem_lactose="talvez"))

    def test_ler_plano_le_a_planilha_sem_pular_coluna(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            csv_temp(arquivo, ["product_id", "produto", "gordura", "variante", "sem_lactose"],
                     [["p1", "queijo", "", "mussarela", ""],
                      ["p2", "", "", "", ""]], sep=";")
            with patch.object(self.mod, "CSV_PLANO", str(arquivo)):
                plano = self.mod.ler_plano()
        self.assertEqual(plano[0]["product_id"], "p1")
        self.assertEqual(plano[0]["variante"], "mussarela")
        self.assertEqual(self.mod.valores_da_linha(plano[1]), {})

    def test_diagnosticar_nomeia_cada_motivo_de_recusa(self):
        plano = [
            {"product_id": "p1", "nome": "nao existe", "produto": "", "gordura": "",
             "variante": "", "sem_lactose": ""},
            {"product_id": "p2", "nome": "cafe", "produto": "cafe", "gordura": "",
             "variante": "", "sem_lactose": ""},
            {"product_id": "p3", "nome": "iogurte", "produto": "iogurte", "gordura": "",
             "variante": "", "sem_lactose": ""},
        ]
        respostas = [
            None,                                        # p1 nao existe
            ("cafe", None, "mercearia"), [None],         # p2 fora de Laticinios, eixo ok
            ("iogurte", "uuid-fundido", "laticínios"), [None],  # p3 fundido, eixo ok
        ]
        conn, cur, _ = cursor_falso(respostas=respostas)
        erros = self.mod.diagnosticar(conn, plano)
        self.assertTrue(any("produto inexistente" in e for e in erros))
        self.assertTrue(any("fora de Laticínios: cafe" in e for e in erros))
        self.assertTrue(any("produto fundido: iogurte" in e for e in erros))

    def test_diagnosticar_recusa_eixo_que_a_categoria_nao_declara(self):
        plano = [{"product_id": "p1", "nome": "iogurte", "produto": "iogurte",
                  "gordura": "", "variante": "", "sem_lactose": ""}]
        conn, cur, _ = cursor_falso(respostas=[("iogurte", None, "laticínios"), None])
        erros = self.mod.diagnosticar(conn, plano)
        self.assertEqual(erros, ["eixo não declarado na categoria: iogurte -> product_type"])

    def test_familias_agrupa_pelos_quatro_eixos_e_marca_dentro_da_familia(self):
        linhas = [
            {"nome": "iogurte a", "marca": "Marca X", "produto": "iogurte",
             "gordura": "desnatado", "variante": "", "sem_lactose": ""},
            {"nome": "iogurte b", "marca": "", "produto": "iogurte",
             "gordura": "desnatado", "variante": "", "sem_lactose": ""},
            {"nome": "queijo", "marca": "", "produto": "queijo", "gordura": "",
             "variante": "", "sem_lactose": ""},
        ]
        grupos = self.mod.familias(linhas)
        self.assertEqual(grupos[0][0], ("iogurte", "desnatado", "(vazio)", "(vazio)"))
        self.assertEqual(grupos[0][1], ["iogurte a (Marca X)", "iogurte b"])
        resumo = self.mod.resumo_familias(linhas)
        self.assertIn("2  iogurte", resumo)
        self.assertIn("(1 grupos de 1 produto", resumo)
        self.assertNotIn("queijo |", resumo)



class TestVerifyDosCarregadores(unittest.TestCase):
    """`--verify` compara plano com banco: igual -> 0, divergente -> 1."""

    CICLO = {
        "higiene": ("carregar_atributos_higiene.py", "product_type", "variant"),
        "limpeza": ("carregar_atributos_limpeza.py", "product_type", "variant"),
        "mercearia": ("carregar_atributos_mercearia.py", "product_type", "variant"),
        "bebidas": ("carregar_atributos_bebidas.py", "product_type", "variant"),
        "hortifruti": ("carregar_atributos_hortifruti.py", "product_type", "variety"),
        "carnes": ("carregar_atributos_carnes.py", "species", None),
        "padaria": ("carregar_atributos_padaria.py", "product_type", "variant"),
    }

    def item(self, nome: str):
        if nome == "carnes":
            return {"product_id": "p1", "nome": "picanha", "species": "bovino",
                    "cut": "", "seasoning": ""}
        if nome == "hortifruti":
            return {"product_id": "p1", "nome": "alface", "tipo": "alface",
                    "variedade": "crespa"}
        return {"product_id": "p1", "nome": "sabonete", "tipo": "sabonete",
                "variante": "lavanda"}

    def test_verify_passa_com_banco_igual_e_reprova_com_divergencia(self):
        for nome, (arquivo, attr_tipo, attr_var) in self.CICLO.items():
            with self.subTest(script=nome):
                mod = load_script(f"hs_verify_{nome}", arquivo)
                item = self.item(nome)
                if attr_var:
                    valor_var = item.get("variante") or item.get("variedade")
                    iguais = [("p1", attr_tipo, item[{"hortifruti": "tipo"}.get(nome, "tipo")]),
                              ("p1", attr_var, valor_var)]
                else:
                    iguais = [("p1", attr_tipo, item["species"])]
                for linhas, esperado in ((iguais, 0),
                                         ([(p[0], p[1], "outro") for p in iguais], 1)):
                    conn, cur, _ = cursor_falso()
                    cur.fetchall.return_value = linhas
                    plano = ([item], [], []) if nome in ("higiene", "limpeza", "mercearia") \
                        else ([item], [])
                    with patch.object(mod, "conectar", return_value=conn), \
                            patch.object(mod, "ler_plano", return_value=plano), \
                            patch("sys.stdout"):
                        self.assertEqual(mod.verify(), esperado)
                    conn.close.assert_called_once()


class TestCarregarBrand(unittest.TestCase):
    """Sub-marca vence mae; `informado` nunca vira `derivado`."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_carregar_brand", "carregar_brand.py")

    def test_tokens_normaliza_acento_pontuacao_e_caixa(self):
        self.assertEqual(self.mod.tokens("Leite Moça NINHO® 380g"),
                         ["leite", "moca", "ninho", "380g"])
        self.assertEqual(self.mod.tokens(None), [])

    def test_resolve_marcas_prefere_a_sub_marca(self):
        self.assertEqual(self.mod.resolve_marcas(["Nestlé", "Nescau"]), ("Nescau", False))
        self.assertEqual(self.mod.resolve_marcas(["Nescau"]), ("Nescau", False))
        self.assertEqual(self.mod.resolve_marcas([]), (None, False))

    def test_resolve_marcas_marca_conflito_quando_nao_sao_do_mesmo_pai(self):
        self.assertEqual(self.mod.resolve_marcas(["Nestlé", "Piracanjuba"]), (None, True))
        self.assertEqual(self.mod.resolve_marcas(["Nestlé", "Nescau", "Alpino"]), (None, True))

    def test_load_env_deixa_o_ambiente_ter_a_ultima_palavra(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / ".env"
            arquivo.write_text('DB_NAME=do_arquivo\nDB_USER="com_aspas"\n# lixo\n',
                               encoding="utf-8")
            with patch.dict(os.environ, {"DB_NAME": "do_ambiente"}, clear=False):
                env = self.mod.load_env(str(arquivo))
        self.assertEqual(env["DB_NAME"], "do_ambiente")
        self.assertEqual(env["DB_USER"], "com_aspas")

    def test_calcular_separa_override_sem_marca_derivado_e_conflito(self):
        rows = [
            {"id": 1, "name": "produto com override", "brand": None,
             "brand_origem": None, "brand_status": None},
            {"id": 2, "name": "produto sem marca", "brand": None,
             "brand_origem": None, "brand_status": None},
            {"id": 3, "name": "leite mocа ninho", "brand": None,
             "brand_origem": None, "brand_status": None},
            {"id": 4, "name": "nestle piracanjuba", "brand": None,
             "brand_origem": None, "brand_status": None},
            {"id": 5, "name": "sem nada aqui", "brand": None,
             "brand_origem": None, "brand_status": None},
        ]
        indice = {r["name"]: r for r in rows}
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchall.return_value = rows
        with patch.object(self.mod, "load_insumos", return_value=(
                {"ninho": "Ninho", "nestle": "Nestlé", "piracanjuba": "Piracanjuba"},
                {"produto com override": ("Marca X", "informado pelo Jonas")},
                {"produto sem marca": "produção própria"})):
            plano, conflitos, pendentes = self.mod.calcular(conn)
        por_id = {p["id"]: p for p in plano}
        self.assertEqual(por_id[1]["origem"], "informado")
        self.assertEqual(por_id[1]["marca"], "Marca X")
        self.assertEqual(por_id[2]["status"], "sem_marca")
        self.assertEqual(por_id[3]["marca"], "Ninho")
        self.assertEqual(por_id[3]["origem"], "derivado")
        self.assertEqual([c[0] for c in conflitos], ["nestle piracanjuba"])
        self.assertEqual(por_id[4]["status"], "pendente")
        self.assertEqual(pendentes, ["sem nada aqui"])
        self.assertEqual(por_id[5]["status"], "pendente")

    def test_resumo_agrupa_por_status_e_origem(self):
        plano = [{"status": "com_marca", "origem": "derivado"},
                 {"status": "com_marca", "origem": "derivado"},
                 {"status": "pendente", "origem": None}]
        self.assertEqual(dict(self.mod.resumo(plano)),
                         {("com_marca", "derivado"): 2, ("pendente", None): 1})

    def test_main_recusa_apply_sem_lote(self):
        with patch("sys.argv", ["x", "--apply"]):
            with self.assertRaises(SystemExit):
                self.mod.main()

    # -- cmd_apply ------------------------------------------------------------

    def _apply(self, plano, respostas):
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchone.side_effect = list(respostas)
        args = argparse.Namespace(lote=str(uuid.uuid4()), autor="autor-teste")
        buffer = io.StringIO()
        with patch.object(self.mod, "connect", return_value=conn), \
                patch.object(self.mod, "calcular", return_value=(plano, [], [])):
            with redirect_stdout(buffer):
                self.mod.cmd_apply(args)
        updates = [c.args for c in cur.execute.call_args_list
                   if str(c.args[0]).startswith("UPDATE products")]
        return updates, buffer.getvalue()

    def test_apply_pula_derivado_sem_marca(self):
        """`calcular` nunca produz derivado sem marca; se produzir, não se escreve.

        A guarda anterior era `origem == "derivado" and (marca, origem) ==
        (None, None)` — impossível: exigia `origem` "derivado" e `None` ao mesmo
        tempo. O caso real (derivado com marca nula) passaria direto para o
        UPDATE e gravaria `brand = NULL` como se fosse derivação.
        """
        plano = [
            {"id": "p1", "produto": "um", "marca": None, "origem": "derivado",
             "status": "com_marca", "fonte": "dicionário de tokens"},
            {"id": "p2", "produto": "dois", "marca": "cassini", "origem": "derivado",
             "status": "com_marca", "fonte": "dicionário de tokens"},
        ]
        updates, texto = self._apply(plano, [{"brand": None, "brand_origem": None}])
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0][1][-1], "p2")
        self.assertIn("1 produto(s) escritos", texto)

    def test_apply_nao_sobrescreve_informado_com_derivado(self):
        plano = [{"id": "p1", "produto": "um", "marca": "cassini", "origem": "derivado",
                  "status": "com_marca", "fonte": "dicionário de tokens"}]
        updates, texto = self._apply(plano, [{"brand": "outra", "brand_origem": "informado"}])
        self.assertEqual(updates, [])
        self.assertIn("0 produto(s) escritos", texto)


if __name__ == "__main__":
    unittest.main()

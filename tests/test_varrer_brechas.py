"""Varredura de brechas — o achado de cobertura condicional conta TESTE, não `SkipTest`.

A guarda de DSN mora no `setUpClass` e derruba a classe inteira: contar a linha
do `raise` subestima a cobertura que some sem banco, e chamar isso de "teste que
pula" é falso no gate, onde eles rodam e o placar é zero pulado.

Os testes sintéticos são montados por `metodo()`/`funcao()`, não escritos como
literal: o gate conta as declarações de teste no texto do arquivo, e um exemplo
dentro de string inflaria o placar dele (foi assim que a primeira versão deste
teste reprovou o gate com "815 de 827").
"""
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VARREDURA = ROOT / "scripts" / "varrer_brechas.py"

# Partido de propósito: o gate procura a declaração no texto do arquivo e não
# pode enxergar um teste que só existe dentro de uma string.
_DEF = "def te" "st_"


def metodo(nome: str, corpo: str = "pass", indent: int = 4) -> str:
    """Um método de teste dentro de uma classe."""
    return f"{' ' * indent}{_DEF}{nome}(self):\n{' ' * (indent + 4)}{corpo}\n"


def funcao(nome: str, corpo: str = "pass") -> str:
    """Uma função de teste no nível do módulo."""
    return f"{_DEF}{nome}():\n    {corpo}\n"


def carregar_varredura():
    spec = importlib.util.spec_from_file_location("hs_varrer_brechas", VARREDURA)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


class DetectarTestesPuladosTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modulo = carregar_varredura()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="varredura-guardas-")
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name)

    def escrever(self, nome: str, corpo: str) -> None:
        (self.pasta / nome).write_text(corpo, encoding="utf-8")

    def detalhe_unico(self) -> str:
        achados = self.modulo.detectar_testes_pulados(self.pasta)
        self.assertEqual(len(achados), 1, "a varredura devolve um achado só, agregado")
        self.assertEqual(achados[0]["tipo"], "cobertura condicional")
        return achados[0]["detalhe"]

    def test_guarda_no_set_up_class_conta_os_metodos_da_classe(self):
        self.escrever(
            "test_com_guarda.py",
            "import os\n"
            "import unittest\n\n"
            "class Integracao(unittest.TestCase):\n"
            "    @classmethod\n"
            "    def setUpClass(cls):\n"
            "        if not os.environ.get('DSN'):\n"
            "            raise unittest.SkipTest('Integration requires disposable DSN')\n"
            "\n"
            + metodo("a") + metodo("b") + metodo("c")
            + "\nclass Unitario(unittest.TestCase):\n"
            + metodo("fora_da_guarda"),
        )
        detalhe = self.detalhe_unico()
        self.assertIn("1 guarda(s) de DSN", detalhe)
        self.assertIn("3 teste(s) só provam com banco descartável", detalhe)

    def test_guarda_no_nivel_do_modulo_derruba_o_arquivo(self):
        self.escrever(
            "test_modulo.py",
            "import os\n"
            "import unittest\n\n"
            "if not os.environ.get('DSN'):\n"
            "    raise unittest.SkipTest('Disposable DSN required')\n\n"
            + funcao("a") + funcao("b"),
        )
        detalhe = self.detalhe_unico()
        self.assertIn("1 guarda(s) de DSN", detalhe)
        self.assertIn("2 teste(s) só provam com banco descartável", detalhe)

    def test_skip_test_sem_ponto_tambem_conta(self):
        self.escrever(
            "test_importado.py",
            "import unittest\n"
            "from unittest import SkipTest\n\n"
            "class Integracao(unittest.TestCase):\n"
            "    def setUp(self):\n"
            "        raise SkipTest('sem banco')\n\n"
            + metodo("a"),
        )
        detalhe = self.detalhe_unico()
        self.assertIn("1 guarda(s) de DSN", detalhe)
        self.assertIn("1 teste(s) só provam com banco descartável", detalhe)

    def test_subclasse_de_classe_guardada_conta_porque_herda_o_skip(self):
        self.escrever(
            "test_heranca.py",
            "import unittest\n\n"
            "class BaseIntegracao(unittest.TestCase):\n"
            "    @classmethod\n"
            "    def setUpClass(cls):\n"
            "        raise unittest.SkipTest('DSN')\n\n"
            "class TestUm(BaseIntegracao):\n"
            + metodo("a")
            + "\nclass TestDois(BaseIntegracao):\n"
            + metodo("b") + metodo("c"),
        )
        detalhe = self.detalhe_unico()
        self.assertIn("3 teste(s) só provam com banco descartável", detalhe)

    def test_arquivo_sem_guarda_nao_vira_achado(self):
        self.escrever(
            "test_unitario.py",
            "import unittest\n\n"
            "class Unitario(unittest.TestCase):\n"
            + metodo("a"),
        )
        self.assertEqual(self.modulo.detectar_testes_pulados(self.pasta), [])

    def test_nao_chama_de_pulado_o_que_o_gate_executa(self):
        self.escrever(
            "test_com_guarda.py",
            "import unittest\n\n"
            "class Integracao(unittest.TestCase):\n"
            "    def setUp(self):\n"
            "        raise unittest.SkipTest('DSN')\n\n"
            + metodo("a"),
        )
        detalhe = self.detalhe_unico()
        self.assertNotIn("pulam", detalhe)
        self.assertIn("zero pulado", detalhe)

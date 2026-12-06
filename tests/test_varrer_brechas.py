"""Varredura de brechas — o achado de cobertura condicional conta TESTE, não `SkipTest`.

A guarda de DSN mora no `setUpClass` e derruba a classe inteira: contar a linha
do `raise` subestima a cobertura que some sem banco, e chamar isso de "teste que
pula" é falso no gate, onde eles rodam e o placar é zero pulado.
"""
import importlib.util
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VARREDURA = ROOT / "scripts" / "varrer_brechas.py"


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
        (self.pasta / nome).write_text(textwrap.dedent(corpo), encoding="utf-8")

    def detalhe_unico(self) -> str:
        achados = self.modulo.detectar_testes_pulados(self.pasta)
        self.assertEqual(len(achados), 1, "a varredura devolve um achado só, agregado")
        self.assertEqual(achados[0]["tipo"], "cobertura condicional")
        return achados[0]["detalhe"]

    def test_guarda_no_set_up_class_conta_os_metodos_da_classe(self):
        self.escrever("test_com_guarda.py", """
            import os
            import unittest

            class Integracao(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    if not os.environ.get("DSN"):
                        raise unittest.SkipTest("Integration requires disposable DSN")

                def test_a(self):
                    pass

                def test_b(self):
                    pass

                def test_c(self):
                    pass

            class Unitario(unittest.TestCase):
                def test_fora_da_guarda(self):
                    pass
        """)
        detalhe = self.detalhe_unico()
        self.assertIn("1 guarda(s) de DSN", detalhe)
        self.assertIn("3 teste(s) só provam com banco descartável", detalhe)

    def test_guarda_no_nivel_do_modulo_derruba_o_arquivo(self):
        self.escrever("test_modulo.py", """
            import os
            import unittest

            if not os.environ.get("DSN"):
                raise unittest.SkipTest("Disposable DSN required")


            def test_a():
                pass


            def test_b():
                pass
        """)
        detalhe = self.detalhe_unico()
        self.assertIn("1 guarda(s) de DSN", detalhe)
        self.assertIn("2 teste(s) só provam com banco descartável", detalhe)

    def test_skip_test_sem_ponto_tambem_conta(self):
        self.escrever("test_importado.py", """
            import unittest
            from unittest import SkipTest

            class Integracao(unittest.TestCase):
                def setUp(self):
                    raise SkipTest("sem banco")

                def test_a(self):
                    pass
        """)
        detalhe = self.detalhe_unico()
        self.assertIn("1 guarda(s) de DSN", detalhe)
        self.assertIn("1 teste(s) só provam com banco descartável", detalhe)

    def test_subclasse_de_classe_guardada_conta_porque_herda_o_skip(self):
        self.escrever("test_heranca.py", """
            import unittest

            class BaseIntegracao(unittest.TestCase):
                @classmethod
                def setUpClass(cls):
                    raise unittest.SkipTest("DSN")

            class TestUm(BaseIntegracao):
                def test_a(self):
                    pass

            class TestDois(BaseIntegracao):
                def test_b(self):
                    pass

                def test_c(self):
                    pass
        """)
        detalhe = self.detalhe_unico()
        self.assertIn("3 teste(s) só provam com banco descartável", detalhe)

    def test_arquivo_sem_guarda_nao_vira_achado(self):
        self.escrever("test_unitario.py", """
            import unittest

            class Unitario(unittest.TestCase):
                def test_a(self):
                    pass
        """)
        self.assertEqual(self.modulo.detectar_testes_pulados(self.pasta), [])

    def test_nao_chama_de_pulado_o_que_o_gate_executa(self):
        self.escrever("test_com_guarda.py", """
            import unittest

            class Integracao(unittest.TestCase):
                def setUp(self):
                    raise unittest.SkipTest("DSN")

                def test_a(self):
                    pass
        """)
        detalhe = self.detalhe_unico()
        self.assertNotIn("pulam", detalhe)
        self.assertIn("zero pulado", detalhe)

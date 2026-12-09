"""Varredura: pendência declarada só é "nova" se não estiver no registro.

O defeito que estes testes fixam: as mesmas 14 frases de ausência foram
classificadas à mão em três noites seguidas (N-05 em 2026-12-05, mais as de 06
e 07/12) e voltaram como achado na noite seguinte, porque a decisão não tinha
onde morar. Agora mora em `docs/varredura/pendencias-aceitas.json`
(`arquivo` + `trecho`), e a varredura separa o que é decisão tomada do que é
pendência nova.

O que a suíte pina:

* linha registrada vira `pendência aceita`, com a etiqueta do registro;
* linha fora do registro continua `pendência declarada` (nada é escondido);
* casamento por arquivo: o mesmo trecho em outro arquivo não casa;
* entrada que não casa com nenhuma linha vira UM achado `registro órfão` --
  é o que impede o registro de apodrecer em silêncio;
* sem registro, a varredura volta ao comportamento anterior, sem erro;
* o registro real do repositório carrega, não repete (arquivo, trecho) e tem
  as chaves obrigatórias em toda entrada.
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VARREDURA = ROOT / "scripts" / "varrer_brechas.py"
REGISTRO = ROOT / "docs" / "varredura" / "pendencias-aceitas.json"

FRASE = "O ciclo de vida da conta não existe e foi declarado fora de escopo hoje."


def carregar_varredura():
    spec = importlib.util.spec_from_file_location("hs_varrer_pendencias", VARREDURA)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


class PendenciasAceitasTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.modulo = carregar_varredura()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="varredura-registro-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / "docs").mkdir()

    def escrever(self, rel: str, texto: str) -> None:
        caminho = self.base / rel
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(texto, encoding="utf-8")

    def detectar(self, registro):
        return self.modulo.detectar_pendencias_declaradas(self.base, registro)

    def tipos(self, achados):
        return sorted(a["tipo"] for a in achados)

    def test_linha_registrada_vira_pendencia_aceita(self):
        self.escrever("docs/retention.md", f"# doc\n\n{FRASE}\n")
        achados = self.detectar([
            {"arquivo": "docs/retention.md", "trecho": "declarado fora de escopo",
             "etiqueta": "decisão registrada", "justificativa": "D2 = A", "decidido_em": "2026-12-04"},
        ])
        self.assertEqual(["pendência aceita"], self.tipos(achados))
        self.assertIn("[decisão registrada]", achados[0]["detalhe"])

    def test_linha_fora_do_registro_continua_pendencia_declarada(self):
        self.escrever("docs/retention.md", f"# doc\n\n{FRASE}\n")
        achados = self.detectar([])
        self.assertEqual(["pendência declarada"], self.tipos(achados))

    def test_casamento_exige_o_arquivo_certo(self):
        self.escrever("docs/retention.md", f"# doc\n\n{FRASE}\n")
        achados = self.detectar([
            {"arquivo": "docs/outro.md", "trecho": "declarado fora de escopo",
             "etiqueta": "decisão registrada", "justificativa": "-", "decidido_em": "2026-12-04"},
        ])
        self.assertEqual(["pendência declarada", "registro órfão"], self.tipos(achados))

    def test_casamento_ignora_maiusculas(self):
        self.escrever("docs/retention.md", f"# doc\n\n{FRASE}\n")
        achados = self.detectar([
            {"arquivo": "docs/retention.md", "trecho": "CICLO DE VIDA DA CONTA",
             "etiqueta": "decisão registrada", "justificativa": "-", "decidido_em": "2026-12-04"},
        ])
        self.assertEqual(["pendência aceita"], self.tipos(achados))

    def test_entrada_sem_par_vira_um_achado_de_registro_orfao(self):
        self.escrever("docs/retention.md", f"# doc\n\n{FRASE}\n")
        achados = self.detectar([
            {"arquivo": "docs/retention.md", "trecho": "declarado fora de escopo",
             "etiqueta": "decisão registrada", "justificativa": "-", "decidido_em": "2026-12-04"},
            {"arquivo": "docs/apagado.md", "trecho": "frase que sumiu do documento",
             "etiqueta": "falso positivo", "justificativa": "-", "decidido_em": "2026-12-05"},
        ])
        self.assertEqual(["pendência aceita", "registro órfão"], self.tipos(achados))
        orfao = [a for a in achados if a["tipo"] == "registro órfão"][0]
        self.assertIn("1 entrada(s)", orfao["detalhe"])
        self.assertIn("docs/apagado.md", orfao["detalhe"])

    def test_uma_entrada_cobre_duas_linhas_com_o_mesmo_trecho(self):
        self.escrever("docs/sprints.md", f"# doc\n\n{FRASE}\n{FRASE}\n")
        achados = self.detectar([
            {"arquivo": "docs/sprints.md", "trecho": "declarado fora de escopo",
             "etiqueta": "decisão registrada", "justificativa": "-", "decidido_em": "2026-12-04"},
        ])
        self.assertEqual(["pendência aceita", "pendência aceita"], self.tipos(achados))

    def test_registro_ausente_nao_e_erro(self):
        self.escrever("docs/retention.md", f"# doc\n\n{FRASE}\n")
        achados = self.modulo.detectar_pendencias_declaradas(self.base)
        self.assertEqual(["pendência declarada"], self.tipos(achados))
        self.assertEqual([], self.modulo.carregar_registro(self.base))

    def test_registro_real_nao_repete_alvo_e_tem_as_chaves(self):
        entradas = self.modulo.carregar_registro(ROOT)
        # 12 entradas cobrem as 13 linhas: uma entrada de `docs/SPRINTS.md`
        # casa com as duas linhas de FE-004/FE-006. Eram 13 entradas em
        # 2026-12-08; a de presentations-columns saiu quando a nota datada de
        # N-06 removeu a declaração de ausência (ver o teste da fotografia).
        self.assertGreaterEqual(len(entradas), 12)
        alvos = [(e["arquivo"], e["trecho"]) for e in entradas]
        self.assertEqual(len(alvos), len(set(alvos)), "entrada repetida no registro")
        for entrada in entradas:
            with self.subTest(alvo=entrada.get("arquivo")):
                for chave in ("arquivo", "trecho", "etiqueta", "justificativa", "decidido_em"):
                    self.assertTrue(str(entrada.get(chave, "")).strip(), f"{chave} vazia")
                self.assertTrue((ROOT / entrada["arquivo"]).is_file(),
                                f"registro aponta para arquivo que não existe: {entrada['arquivo']}")
                self.assertIn(entrada["etiqueta"],
                              ("decisão registrada", "obsoleta com nota datada", "falso positivo"))

    def test_registro_real_e_json_valido_e_cobre_todas_as_pendencias_de_hoje(self):
        """O registro de hoje absorve as 13 linhas que a varredura lista.

        Não é um pin de conteúdo: se um documento mudar, a varredura passa a
        reportar a linha como `pendência declarada` (e não quebra o gate) --
        este teste só prova que o arquivo entregue hoje cobre a fotografia.

        Eram 14 em 2026-12-08. A de `docs/reviews/2026-10-05-presentations-
        columns-uniqueness-fks.md` saiu em 2026-12-09: a nota datada de N-06
        (branch `doc-obsoletos`) tirou a declaração de ausência do documento,
        então a entrada deixou de casar e virou `registro órfão` — a integração
        dos dois branches é que revela isso, cada um sozinho fica verde.
        """
        dados = json.loads(REGISTRO.read_text(encoding="utf-8"))
        self.assertEqual("2026-12-09", dados["atualizado_em"])
        achados = self.modulo.detectar_pendencias_declaradas(ROOT)
        self.assertEqual([], [a for a in achados if a["tipo"] == "pendência declarada"])
        self.assertEqual([], [a for a in achados if a["tipo"] == "registro órfão"])
        aceitas = [a for a in achados if a["tipo"] == "pendência aceita"]
        self.assertEqual(13, len(aceitas))


if __name__ == "__main__":
    unittest.main()

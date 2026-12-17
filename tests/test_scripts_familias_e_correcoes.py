"""Seis scripts que decidem familia, derivacao e correcao de catalogo.

Sao os que sobraram do lado "manual" da varredura de 2026-12-11 (V-04): nenhum
comando executado por teste, e todos capazes de mexer no catalogo que a Tela 2
usa para oferecer alternativa.

O que esta suite pina, e por que:

* `criar_familias` -- `product_type` sempre entra; cada outro eixo entra SO para
  os tipos em que alguem o declara; produto sem um eixo usado fica fora (ausente
  nao e igual); grupo de 1 membro nao vira familia; familia retida nao nasce.
  Foi essa regra que subiu Laticinios de 2 para 10 familias no dry-run.
* `criar_familias_laticinios` -- `variant` entra so no tipo que o declara (queijo);
  gordura so aparece no rotulo quando o tipo tem mais de uma; "zero lactose"
  entra pelo booleano, nao pelo texto.
* `derivar_atributos` -- derivacao so do que o nome declara, especifico antes do
  generico, e vazio quando o nome nao diz nada (vazio e resposta, nao falha).
* `confirmar_marcas` -- trava e rele a linha antes de gravar: o que a pessoa ja
  classificou nao e sobrescrito.
* `normalizar_catalogo` -- o apply normaliza marca, nome e valor de eixo com
  `app.user_id` fixado; `--verify` reprova enquanto sobrar linha fora da regra.
* `corrigir_base_unit` -- so entra no plano a linha cujo `base_unit_inferido`
  difere do atual; o apply e uma transacao.

Sem banco: conexao e cursor substituidos; CSV em diretorio temporario.
"""
from __future__ import annotations

import csv
import importlib.util
import sys
import tempfile
import unittest
import uuid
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


def conexao(respostas=None):
    cur = MagicMock()
    fila = list(respostas or [])
    cur.fetchall.return_value = fila.pop(0) if fila else []
    cur.fetchone.side_effect = lambda: fila.pop(0) if fila else None
    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    conn.cursor.return_value = cur
    return conn, cur


def produto(pid, nome, tipo, **eixos):
    dados = {"product_type": tipo}
    dados.update(eixos)
    return {"id": pid, "nome": nome, "marca": None, "eixos": dados}


class TestCriarFamilias(unittest.TestCase):
    """A regra de agrupamento de Mercearia/Laticinios generica."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_criar_familias", "criar_familias.py")

    def test_eixo_tipo_prefere_product_type_e_cai_para_species(self):
        self.assertEqual(self.mod.eixo_tipo(["fat_content", "product_type"]), "product_type")
        self.assertEqual(self.mod.eixo_tipo(["cut", "species"]), "species")
        self.assertEqual(self.mod.eixo_tipo(["cut"]), "cut")

    def test_valor_rotulo_traduz_booleano_e_variante(self):
        self.assertEqual(self.mod.valor_rotulo("lactose_free", True), "zero lactose")
        self.assertEqual(self.mod.valor_rotulo("lactose_free", False), "")
        self.assertEqual(self.mod.valor_rotulo("variant", "minas padrao"), "minas padrão")
        self.assertEqual(self.mod.valor_rotulo("product_type", "leite"), "leite")

    def test_grupo_de_um_membro_nao_vira_familia(self):
        familias, excluidos = self.mod.agrupar(
            [produto("a", "leite A", "leite", fat_content="integral")],
            ["product_type", "fat_content"])
        self.assertEqual(familias, [])
        self.assertEqual(excluidos, 0)

    def test_produto_sem_eixo_usado_pelo_tipo_fica_fora(self):
        produtos = [
            produto("a", "leite A", "leite", fat_content="integral"),
            produto("b", "leite B", "leite", fat_content="integral"),
            produto("c", "leite C", "leite"),          # sem fat_content: fica fora
        ]
        familias, excluidos = self.mod.agrupar(produtos, ["product_type", "fat_content"])
        self.assertEqual(len(familias), 1)
        self.assertEqual(len(familias[0]["membros"]), 2)
        self.assertEqual(excluidos, 1)
        # uma unica gordura no tipo nao separa: o rotulo fica so com o tipo
        self.assertEqual(familias[0]["label"], "Leite")

    def test_gordura_so_entra_no_rotulo_com_dois_valores_no_tipo(self):
        # mesma gordura em todos: o eixo nao separa nada e nao polui o rotulo
        produtos = [produto("a", "leite A", "leite", fat_content="integral"),
                    produto("b", "leite B", "leite", fat_content="integral")]
        familias, _ = self.mod.agrupar(produtos, ["product_type", "fat_content"])
        self.assertEqual(familias[0]["label"], "Leite")

    def test_familia_retida_nao_nasce(self):
        nome_retido = next(iter(self.mod.FAMILIAS_RETIDAS))  # "Shampoo bambu"
        self.assertEqual(nome_retido, "Shampoo bambu")
        produtos = [produto("a", "x", "shampoo", variant="bambu"),
                    produto("b", "y", "shampoo", variant="bambu")]
        familias, _ = self.mod.agrupar(produtos, ["product_type", "variant"])
        self.assertEqual(familias, [])

    def test_membros_ordenados_por_marca_e_nome(self):
        p1 = produto("a", "zeta", "leite", fat_content="integral")
        p1["marca"] = "B"
        p2 = produto("b", "alfa", "leite", fat_content="integral")
        p2["marca"] = "A"
        familias, _ = self.mod.agrupar([p1, p2], ["product_type", "fat_content"])
        self.assertEqual([m["id"] for m in familias[0]["membros"]], ["b", "a"])


class TestCriarFamiliasLaticinios(unittest.TestCase):
    """A variante entra so no tipo que a declara."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_criar_familias_lat", "criar_familias_laticinios.py")

    def leite(self, pid, gordura="integral", lactose=None):
        item = produto(pid, f"leite {pid}", "leite", fat_content=gordura)
        if lactose is not None:
            item["eixos"]["lactose_free"] = lactose
        else:
            item["eixos"]["lactose_free"] = False
        return item

    def queijo(self, pid, variant="mussarela"):
        return produto(pid, f"queijo {pid}", "queijo", fat_content="integral",
                       lactose_free=False, variant=variant)

    def test_eixos_do_tipo_so_exige_variant_onde_ele_aparece(self):
        eixos = self.mod.eixos_do_tipo([self.leite("a"), self.queijo("q")])
        self.assertNotIn("variant", eixos["leite"])
        self.assertIn("variant", eixos["queijo"])

    def test_rotulo_monta_tipo_variante_gordura_e_zero_lactose(self):
        self.assertEqual(self.mod.rotulo({"product_type": "queijo", "variant": "minas padrao",
                                          "fat_content": "integral"}, set()),
                         "Queijo minas padrão")
        self.assertEqual(self.mod.rotulo({"product_type": "leite", "fat_content": "desnatado",
                                          "lactose_free": True}, {"leite"}),
                         "Leite desnatado zero lactose")
        # sem gordura dupla no tipo, o eixo nao entra
        self.assertEqual(self.mod.rotulo({"product_type": "leite",
                                          "fat_content": "desnatado"}, set()), "Leite")

    def test_leite_agrupa_sem_variant_e_queijo_exige(self):
        produtos = [self.leite("a"), self.leite("b"), self.queijo("q1"), self.queijo("q2")]
        produtos.append(produto("q3", "queijo sem variante", "queijo",
                                fat_content="integral", lactose_free=False))
        familias = self.mod.agrupar(produtos)
        labels = [f["label"] for f in familias]
        self.assertIn("Leite", labels)
        self.assertIn("Queijo mussarela", labels)
        membros = {f["label"]: len(f["membros"]) for f in familias}
        self.assertEqual(membros["Queijo mussarela"], 2)   # q3 ficou fora
        self.assertEqual(membros["Leite"], 2)

    def test_gordura_dupla_entra_no_rotulo_e_separa_familia(self):
        produtos = [self.leite("i1", "integral"), self.leite("i2", "integral"),
                    self.leite("d1", "desnatado"), self.leite("d2", "desnatado")]
        familias = self.mod.agrupar(produtos)
        labels = sorted(f["label"] for f in familias)
        self.assertEqual(labels, ["Leite desnatado", "Leite integral"])


class TestDerivarAtributos(unittest.TestCase):
    """Deriva do nome, especifico antes do generico, vazio quando nao sabe."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_derivar", "derivar_atributos.py")

    def test_normalizar_tira_acento_e_caixa(self):
        self.assertEqual(self.mod.normalizar("DETERGENTE Líquido  COCO"), "detergente liquido coco")

    def test_derivar_le_tipo_e_variante_do_nome(self):
        regras = self.mod.REGRAS["limpeza"]
        saida = self.mod.derivar("DETERGENTE LIQUIDO COCO 500ML", regras)
        self.assertEqual(saida["product_type"], "detergente")
        self.assertEqual(saida["product_type_conf"], "alta")
        self.assertEqual(saida["variant"], "coco")

    def test_derivar_deixa_vazio_quando_o_nome_nao_declara(self):
        saida = self.mod.derivar("PRODUTO XYZ 123", self.mod.REGRAS["higiene"])
        self.assertEqual(saida["product_type"], "")
        self.assertEqual(saida["product_type_conf"], "vazio")
        self.assertEqual(saida["variant"], "")

    def test_especifico_vence_o_generico(self):
        # "agua sanitária" nao pode cair em "limpador"
        saida = self.mod.derivar("AGUA SANITARIA Q BOA 2L", self.mod.REGRAS["limpeza"])
        self.assertEqual(saida["product_type"], "agua sanitaria")

    def test_consultar_sql_filtra_categoria_e_ignora_fundido(self):
        sql = self.mod.consultar_sql("limpeza")
        self.assertIn("= 'limpeza'", sql)
        self.assertIn("p.merged_into is null", sql)
        self.assertIn("distinct on (p.id)", sql)



class TestConfirmarMarcas(unittest.TestCase):
    """Nao sobrescreve o que a pessoa ja classificou."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_confirmar_marcas", "confirmar_marcas.py")

    def test_pendentes_le_a_view(self):
        cur = MagicMock()
        cur.fetchall.return_value = [{"id": "p1", "name": "x", "brand": "Marca"}]
        self.assertEqual(len(self.mod.pendentes(cur)), 1)
        self.assertIn("v_products_brand_undeclared", cur.execute.call_args[0][0])

    def test_confirmar_grava_so_o_que_esta_em_aberto(self):
        cur = MagicMock()
        cur.fetchall.return_value = [{"id": "p1", "name": "a", "brand": "Marca A"},
                                     {"id": "p2", "name": "b", "brand": "Marca B"}]
        # p1 em aberto; p2 ja classificado por alguem
        cur.fetchone.side_effect = [{"brand": None, "brand_origem": None, "brand_status": None},
                                    {"brand": "X", "brand_origem": "informado",
                                     "brand_status": "com_marca"}]
        total, lote = self.mod.confirmar(cur, autor="jonas", fonte="conferencia")
        self.assertEqual(total, 1)   # só p1 foi atualizado; p2 pulado no recheck
        uuid.UUID(lote)   # lote e uuid valido
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        updates = [s for s in sqls if "UPDATE products" in s]
        self.assertEqual(len(updates), 1)             # so p1
        self.assertIn("FOR UPDATE", [s for s in sqls if "SELECT brand" in s][0])
        insercoes = [c for c in cur.execute.call_args_list
                     if "INSERT INTO product_brand_audit" in c[0][0]]
        self.assertEqual(len(insercoes), 1)
        # brand_antes vem da releitura travada; brand_depois, da listagem
        self.assertEqual(insercoes[0][0][1][:3], ("p1", None, "Marca A"))
        self.assertEqual(insercoes[0][0][1][3:], (lote, "jonas", "conferencia"))


class TestNormalizarCatalogo(unittest.TestCase):
    """O apply normaliza marca, nome e valor de eixo numa transacao."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_normalizar_catalogo", "normalizar_catalogo.py")

    def conn_coleta(self, linhas, atributos):
        cur = MagicMock()
        cur.fetchall.side_effect = [linhas, atributos]
        cur.__enter__.return_value = cur
        conn = MagicMock()
        conn.cursor.return_value = cur
        return conn, cur

    def test_coletar_separa_marca_nome_e_eixo(self):
        conn, cur = self.conn_coleta(
            [("p1", "ARROZ  TIPO 1", "ACME"), ("p2", "nome ok", "Marca ok")],
            [("a1", "p1", "product_type", "ARROZ")])
        marcas, nomes, eixos = self.mod.coletar(conn)
        # a marca e sempre minuscula: as duas linhas entram no diff de marca
        self.assertEqual([m["id"] for m in marcas], ["p1", "p2"])
        self.assertEqual(marcas[1]["depois"], "marca ok")
        # o nome so muda quando ha espaco dobrado
        self.assertEqual([n["id"] for n in nomes], ["p1"])
        self.assertEqual(eixos[0]["eixo"], "product_type")
        self.assertEqual(eixos[0]["depois"], "arroz")


    def test_aplicar_fixa_ator_e_grava_as_tres_pernas(self):
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        marcas = [{"id": "p1", "antes": "ACME", "depois": "Acme"}]
        nomes = [{"id": "p1", "antes": "X  Y", "depois": "X Y"}]
        eixos = [{"id": "a1", "antes": "ARROZ", "depois": "arroz"}]
        with patch.object(self.mod, "coletar", return_value=(marcas, nomes, eixos)), \
                patch("sys.stdout"):
            self.assertEqual(self.mod.aplicar(conn), 0)
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertEqual(sqls[0], "SELECT set_config('app.user_id', %s, true)")
        self.assertEqual(cur.execute.call_args_list[0][0][1], (self.mod.ADMIN_ID,))
        self.assertTrue(any("UPDATE products SET brand" in s for s in sqls))
        self.assertTrue(any("UPDATE products SET name" in s for s in sqls))
        self.assertTrue(any("UPDATE product_attributes" in s for s in sqls))

    def test_verificar_reprova_enquanto_sobrar_linha(self):
        conn = MagicMock()
        with patch.object(self.mod, "coletar", return_value=([], [], [])), patch("sys.stdout"):
            self.assertEqual(self.mod.verificar(conn), 0)
        with patch.object(self.mod, "coletar",
                          return_value=([{"antes": "A", "depois": "a"}], [], [])), \
                patch("sys.stdout"):
            self.assertEqual(self.mod.verificar(conn), 1)


class TestCorrigirBaseUnit(unittest.TestCase):
    """So entra no plano o que de fato muda de unidade."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_corrigir_base_unit", "corrigir_base_unit.py")

    def test_base_unit_plano_filtra_o_que_nao_muda(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            with open(arquivo, "w", encoding="utf-8-sig", newline="") as fh:
                escritor = csv.writer(fh, delimiter=";")
                escritor.writerow(["product_id", "name", "base_unit_atual", "base_unit_inferido"])
                escritor.writerow(["p1", "arroz", "UN", "G"])
                escritor.writerow(["p2", "sabao", "UN", "UN"])
            with patch.object(self.mod, "CSV", str(arquivo)):
                plano = self.mod.base_unit_plano()
        self.assertEqual(plano, [("p1", "arroz", "UN", "G")])

    def test_dry_run_le_sem_escrever(self):
        base = [("p1", "arroz", "UN", "G"), ("p2", "leite", "UN", "ML")]
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchone.side_effect = [(3,), (2,)]
        with patch.object(self.mod, "base_unit_plano", return_value=base), \
                patch("psycopg2.connect", return_value=conn), patch("sys.stdout"):
            self.assertIsNone(self.mod.cmd_dry_run())
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertTrue(all("UPDATE" not in s.upper() for s in sqls))

    def test_apply_e_uma_transacao_com_as_tres_pernas(self):
        base = [("p1", "arroz", "UN", "G")]
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.rowcount = 4
        with patch.object(self.mod, "base_unit_plano", return_value=base), \
                patch("psycopg2.connect", return_value=conn), patch("sys.stdout"):
            self.mod.cmd_apply()
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertIn("UPDATE products SET base_unit", sqls[0])
        self.assertTrue(any("factor_base = content_quantity" in s for s in sqls))
        self.assertTrue(any("sale_unit_recognized='UN'" in s for s in sqls))
        # `with conn:` e a transacao: sem ele o UPDATE ficaria solto
        conn.__enter__.assert_called_once()
        conn.close.assert_called_once()


    def test_apply_conta_so_o_que_atualizou_e_avisa_do_id_inexistente(self):
        base = [("p1", "arroz", "UN", "G"), ("fantasma", "sumiu", "UN", "ML"),
                ("p3", "leite", "UN", "ML")]
        conn = MagicMock()
        cur = conn.cursor.return_value
        # cada UPDATE de produto devolve seu rowcount; o do "fantasma" e 0
        contagens = iter([1, 0, 1])
        UPDATES_DE_PRODUTO = 3

        def execute(sql, *_args):
            if sql.startswith("UPDATE products"):
                cur.rowcount = next(contagens)
            else:
                cur.rowcount = 7
        cur.execute.side_effect = execute
        self.assertEqual(UPDATES_DE_PRODUTO, len(base))
        with patch.object(self.mod, "base_unit_plano", return_value=base), \
                patch("psycopg2.connect", return_value=conn), \
                patch("sys.stdout") as saida, patch("sys.stderr") as erro:
            self.mod.cmd_apply()
        impresso = "".join(c[0][0] for c in saida.write.call_args_list)
        avisado = "".join(c[0][0] for c in erro.write.call_args_list)
        self.assertIn("base_unit=2 (ids sem produto: 1)", impresso)
        self.assertIn("fantasma", avisado)

    def test_base_unit_plano_fecha_o_arquivo(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "plano.csv"
            arquivo.write_text("product_id;name;base_unit_atual;base_unit_inferido\n"
                               "p1;arroz;UN;G\n", encoding="utf-8-sig")
            abertos = []
            real_open = open

            def espiao(*args, **kwargs):
                fh = real_open(*args, **kwargs)
                abertos.append(fh)
                return fh
            with patch.object(self.mod, "CSV", str(arquivo)), \
                    patch("builtins.open", espiao):
                self.mod.base_unit_plano()
        self.assertTrue(abertos)
        self.assertTrue(all(fh.closed for fh in abertos))

    def test_main_despacha_os_tres_modos(self):
        for flag, alvo in (("--dry-run", "cmd_dry_run"), ("--apply", "cmd_apply"),
                           ("--verify", "cmd_verify")):
            with patch.object(self.mod, alvo) as funcao, \
                    patch("sys.argv", ["x", flag]):
                self.mod.main()
            funcao.assert_called_once()


if __name__ == "__main__":
    unittest.main()

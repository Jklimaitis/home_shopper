"""Modos operacionais de criar_familias, criar_familias_laticinios e confirmar_marcas.

Sem banco: conexao e cursor sao substituidos por MagicMock. Os testes cobrem
dry-run/apply/verify/rebuild, a conexao readonly, as mensagens de recusa e o
despacho do `main()` por `sys.argv`.
"""
from __future__ import annotations

import importlib.util
import io
import os
import runpy
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for caminho in (str(ROOT), str(SCRIPTS)):
    if caminho not in sys.path:
        sys.path.insert(0, caminho)

import _comum  # noqa: E402
import psycopg2.extras  # noqa: E402


def load_script(nome: str, arquivo: str):
    spec = importlib.util.spec_from_file_location(nome, SCRIPTS / arquivo)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nome] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def conexao_falsa(fetchone=None, fetchall=None, rowcount=1):
    cur = MagicMock()
    if fetchone is not None:
        cur.fetchone.side_effect = list(fetchone)
    if fetchall is not None:
        cur.fetchall.side_effect = list(fetchall)
    cur.rowcount = rowcount
    conn = MagicMock()
    conn.cursor.return_value = cur
    conn.cursor.return_value.__enter__.return_value = cur
    return conn, cur


def produto(pid, nome, tipo, **eixos):
    dados = {"product_type": tipo}
    dados.update(eixos)
    return {"id": pid, "nome": nome, "marca": None, "eixos": dados}


class TestCriarFamiliasModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_modos_criar_familias", "criar_familias.py")

    def test_categorias_e_eixos_declarados_consultam_o_banco(self):
        conn, cur = conexao_falsa(fetchall=[[("Laticínios",), ("Mercearia",)]])
        self.assertEqual(self.mod.categorias(conn), ["Laticínios", "Mercearia"])
        sql = cur.execute.call_args[0][0]
        self.assertIn("JOIN category_attributes", sql)
        self.assertIn("ORDER BY c.name", sql)

        conn2, cur2 = conexao_falsa(fetchall=[[("fat_content",), ("product_type",)]])
        self.assertEqual(self.mod.eixos_declarados(conn2, "Laticínios"),
                         ["fat_content", "product_type"])
        sql2, params = cur2.execute.call_args[0]
        self.assertIn("lower(btrim(c.name)) = lower(btrim(%s))", sql2)
        self.assertEqual(params, ("Laticínios",))

    def test_ler_produtos_junta_eixos_e_filtra_quem_nao_tem_tipo(self):
        rows = [
            ("p1", "Leite A", "Marca", "product_type", "leite", None),
            ("p1", "Leite A", "Marca", "lactose_free", None, True),
            ("p2", "Sem tipo", None, "fat_content", "integral", None),
        ]
        conn, cur = conexao_falsa(fetchall=[rows, [("product_type", "lactose_free")]])
        produtos = self.mod.ler_produtos(conn, "Laticínios")
        self.assertEqual(len(produtos), 1)
        self.assertEqual(produtos[0]["id"], "p1")
        self.assertEqual(produtos[0]["eixos"],
                         {"product_type": "leite", "lactose_free": True})
        self.assertEqual(cur.execute.call_args_list[0][0][1], ("Laticínios",))

    def test_eixo_tipo_rotulos_e_grupo_ignorado(self):
        self.assertEqual(self.mod.eixo_tipo(["cut", "species"]), "species")
        self.assertEqual(self.mod.eixo_tipo(["cut"]), "cut")
        self.assertEqual(self.mod.valor_rotulo("lactose_free", True), "zero lactose")
        self.assertEqual(self.mod.valor_rotulo("lactose_free", False), "")
        self.assertEqual(self.mod.valor_rotulo("variant", "minas padrao"), "minas padrão")
        self.assertEqual(self.mod.valor_rotulo("variant", "outro"), "outro")

        # grupo de 1 membro: continua antes de montar rotulo
        familias, _ = self.mod.agrupar(
            [produto("a", "leite a", "leite", fat_content="integral")],
            ["product_type", "fat_content"])
        self.assertEqual(familias, [])

        # rotulo montado com variante, mas familia retida nao nasce
        familias, _ = self.mod.agrupar(
            [produto("a", "x", "shampoo", variant="bambu"),
             produto("b", "y", "shampoo", variant="bambu")],
            ["product_type", "variant"])
        self.assertEqual(familias, [])

    def test_plano_devolve_familias_total_e_excluidos(self):
        itens = [
            produto("a", "Leite A", "leite", fat_content="integral"),
            produto("b", "Leite B", "leite", fat_content="integral"),
            produto("c", "Leite C", "leite"),
        ]
        with patch.object(self.mod, "eixos_declarados",
                          return_value=["product_type", "fat_content"]) as eixos, \
                patch.object(self.mod, "ler_produtos", return_value=itens):
            familias, total, excluidos = self.mod.plano(MagicMock(), "Laticínios")
        self.assertEqual(total, 3)
        self.assertEqual(excluidos, 1)
        self.assertEqual(len(familias), 1)
        self.assertEqual(familias[0]["label"], "Leite")
        eixos.assert_called_once()

    def test_dry_run_sem_familias_e_com_familias(self):
        conn = MagicMock()
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "categorias", return_value=["Mercearia"]), \
                patch.object(self.mod, "plano", return_value=([], 4, 1)), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(None), 0)
        conectar.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("nenhuma família com 2+ membros", saida.getvalue())

        familia = {
            "label": "Leite",
            "membros": [{"nome": "Leite A", "marca": None},
                        {"nome": "Leite B", "marca": "Marca B"}],
        }
        conn2 = MagicMock()
        with patch.object(self.mod, "conectar", return_value=conn2), \
                patch.object(self.mod, "plano",
                             return_value=([familia], 2, 0)), \
                redirect_stdout(io.StringIO()) as saida2:
            self.assertEqual(self.mod.dry_run("Laticínios"), 0)
        self.assertIn("[Leite] 2: Leite A, Marca B", saida2.getvalue())
        self.assertIn("RESULT: PASS", saida2.getvalue())
        conn2.close.assert_called_once()

    def test_apply_cria_vincula_e_limpa_familias_de_um_membro(self):
        familias = [
            {"label": "Leite zero lactose",
             "eixos": {"product_type": "leite", "lactose_free": True},
             "membros": [{"id": "p1", "nome": "Leite A", "marca": None}]},
            {"label": "Queijo integral",
             "eixos": {"product_type": "queijo", "fat_content": "integral"},
             "membros": [{"id": "p2", "nome": "Queijo", "marca": "X"}]},
        ]
        conn, cur = conexao_falsa(
            fetchone=[(1,), (10,), None, (100,), (50,)], rowcount=1)
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "categorias", return_value=["Laticínios"]), \
                patch.object(self.mod, "plano", return_value=(familias, 2, 0)), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(None), 0)
        conectar.assert_called_once_with()
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertTrue(any("INSERT INTO product_family " in s for s in sqls))
        self.assertEqual(sum("INSERT INTO product_family_attribute" in s for s in sqls), 2)
        bool_ins = [c for c in cur.execute.call_args_list
                    if "value_boolean" in c[0][0] and "INSERT" in c[0][0]]
        text_ins = [c for c in cur.execute.call_args_list
                    if "value_text" in c[0][0] and "INSERT" in c[0][0]]
        self.assertEqual(bool_ins[0][0][1], (100, 10, "lactose_free", True))
        self.assertEqual(text_ins[0][0][1], (100, 10, "product_type", "leite"))
        self.assertEqual(sum("UPDATE products SET family_id" in s for s in sqls), 2)
        self.assertTrue(any("DELETE FROM product_family pf" in s for s in sqls))
        self.assertEqual(conn.__enter__.call_count, 2)
        conn.close.assert_called_once()
        self.assertIn("famílias criadas: 1 | produtos vinculados: 2 | "
                      "famílias de 1 membro removidas: 1", saida.getvalue())

    def test_rebuild_apaga_existentes_ignora_ausente_e_chama_apply(self):
        conn, cur = conexao_falsa(fetchone=[(10,), None], rowcount=3)
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "categorias",
                             return_value=["Laticínios", "Fantasma"]), \
                patch.object(self.mod, "apply", return_value=7) as aplicar, \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.rebuild(None), 7)
        aplicar.assert_called_once_with(None)
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertEqual(sum("DELETE FROM product_family WHERE category_id" in s
                             for s in sqls), 1)
        conn.close.assert_called_once()
        self.assertIn("famílias apagadas: 3", saida.getvalue())

        conn2, cur2 = conexao_falsa(fetchone=[(10,)], rowcount=1)
        with patch.object(self.mod, "conectar", return_value=conn2), \
                patch.object(self.mod, "categorias",
                             side_effect=AssertionError("nao deveria listar")), \
                patch.object(self.mod, "apply", return_value=0) as aplicar2, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(self.mod.rebuild("Laticínios"), 0)
        aplicar2.assert_called_once_with("Laticínios")

    def test_verify_pass_e_fail(self):
        conn, cur = conexao_falsa(
            fetchone=[(3,), (5,)], fetchall=[[], [("Laticínios", "Leite", 3)]])
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.verify(), 0)
        conectar.assert_called_once_with(readonly=True)
        self.assertIn("famílias=3 membros=5 incoerentes=0", saida.getvalue())
        self.assertIn("Laticínios", saida.getvalue())
        self.assertIn("RESULT: PASS", saida.getvalue())
        conn.close.assert_called_once()

        conn2, _ = conexao_falsa(
            fetchone=[(1,), (1,)], fetchall=[[("Produto X", "motivo")], []])
        with patch.object(self.mod, "conectar", return_value=conn2), \
                redirect_stdout(io.StringIO()) as saida2:
            self.assertEqual(self.mod.verify(), 1)
        self.assertIn("INCOERENTE: Produto X -- motivo", saida2.getvalue())
        self.assertIn("RESULT: FAIL", saida2.getvalue())

    def test_main_despacha_os_modos_e_exige_exatamente_um(self):
        casos = (
            ("--dry-run", "dry_run", ["--categoria", "Mercearia"], ("Mercearia",)),
            ("--apply", "apply", ["--categoria", "Mercearia"], ("Mercearia",)),
            ("--rebuild", "rebuild", ["--categoria", "Mercearia"], ("Mercearia",)),
            ("--verify", "verify", [], ()),
        )
        for flag, alvo, extra, esperado in casos:
            with self.subTest(flag=flag), \
                    patch.object(self.mod, alvo, return_value=9) as funcao, \
                    patch("sys.argv", ["x", flag, *extra]):
                self.assertEqual(self.mod.main(), 9)
            funcao.assert_called_once_with(*esperado)
        for argv in (["x"], ["x", "--dry-run", "--apply"]):
            with self.subTest(argv=argv), patch("sys.argv", argv), \
                    patch("sys.stderr", io.StringIO()):
                with self.assertRaises(SystemExit) as ctx:
                    self.mod.main()
                self.assertEqual(ctx.exception.code, 2)

    def test_guard_main_verify_quando_executado_como_script(self):
        conn, _ = conexao_falsa(fetchone=[(0,), (0,)], fetchall=[[], []])
        with patch.object(_comum, "conectar", return_value=conn), \
                patch("sys.argv", ["criar_familias.py", "--verify"]), \
                redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "criar_familias.py"), run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)


class TestCriarFamiliasLaticiniosModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_modos_criar_familias_lat",
                              "criar_familias_laticinios.py")

    def test_connect_usa_socket_dir_e_readonly(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DB_SOCKET_DIR", None)
            with patch("psycopg2.connect") as conectar:
                conn = self.mod.connect(readonly=True)
        kwargs = conectar.call_args.kwargs
        self.assertEqual(kwargs["host"], "/home/hermes")
        self.assertEqual(kwargs["port"], 5432)
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["user"], "home_shopper")
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)

        with patch.dict(os.environ, {"DB_SOCKET_DIR": "/tmp/socket"}, clear=False), \
                patch("psycopg2.connect") as conectar2:
            conn2 = self.mod.connect(readonly=False)
        self.assertEqual(conectar2.call_args.kwargs["host"], "/tmp/socket")
        conn2.set_session.assert_not_called()

    def test_rotulo_com_variante_gordura_dupla_e_zero_lactose(self):
        self.assertEqual(
            self.mod.rotulo({"product_type": "queijo", "variant": "minas padrao",
                             "fat_content": "integral"}, {"queijo"}),
            "Queijo minas padrão integral")
        self.assertEqual(
            self.mod.rotulo({"product_type": "leite", "fat_content": "integral",
                             "lactose_free": True}, {"leite"}),
            "Leite integral zero lactose")

    def test_ler_atributos_junta_por_produto(self):
        rows = [
            ("p1", "Leite A", "Marca", "product_type", "leite", None),
            ("p1", "Leite A", "Marca", "lactose_free", None, True),
            ("p2", "Queijo", None, "product_type", "queijo", None),
        ]
        conn, cur = conexao_falsa(fetchall=[rows])
        produtos = self.mod.ler_atributos(conn)
        self.assertEqual(len(produtos), 2)
        por_id = {p["id"]: p for p in produtos}
        self.assertEqual(por_id["p1"]["eixos"],
                         {"product_type": "leite", "lactose_free": True})
        self.assertEqual(cur.execute.call_args[0][1], (self.mod.CATEGORIA,))

    def test_agrupar_ignora_grupo_com_um_membro(self):
        item = produto("a", "leite a", "leite", fat_content="integral",
                       lactose_free=False)
        self.assertEqual(self.mod.agrupar([item]), [])
        self.assertEqual(self.mod.agrupar([]), [])

    def test_dry_run_imprime_plano_e_fecha(self):
        produtos = [
            produto("a", "leite a", "leite", fat_content="integral", lactose_free=False),
            produto("b", "leite b", "leite", fat_content="integral", lactose_free=False),
        ]
        produtos[0]["marca"] = "Marca A"
        conn = MagicMock()
        with patch.object(self.mod, "connect", return_value=conn) as connect, \
                patch.object(self.mod, "ler_atributos", return_value=produtos), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 0)
        connect.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        texto = saida.getvalue()
        self.assertIn("produtos de Laticínios com valores: 2", texto)
        self.assertIn("famílias a criar: 1", texto)
        self.assertIn("[Leite] 2 membros", texto)
        self.assertIn("- leite a (Marca A)", texto)
        self.assertIn("- leite b (sem marca)", texto)
        self.assertIn("RESULT: PASS", texto)

    def test_apply_cria_eixos_texto_e_bool_e_reaproveita_familia(self):
        familias = [
            {"label": "Leite integral",
             "eixos": {"product_type": "leite", "fat_content": "integral",
                       "lactose_free": False},
             "membros": [{"id": "p1", "nome": "Leite A", "marca": None}]},
            {"label": "Queijo",
             "eixos": {"product_type": "queijo"},
             "membros": [{"id": "p2", "nome": "Queijo", "marca": "X"}]},
        ]
        conn, cur = conexao_falsa(
            fetchone=[(1,), (10,), None, (100,), (50,)], rowcount=1)
        with patch.object(self.mod, "connect", return_value=conn) as connect, \
                patch.object(self.mod, "ler_atributos", return_value=[]), \
                patch.object(self.mod, "agrupar", return_value=familias), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 0)
        connect.assert_called_once_with()
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertTrue(any("INSERT INTO product_family " in s for s in sqls))
        bool_ins = [c for c in cur.execute.call_args_list
                    if "value_boolean" in c[0][0] and "INSERT" in c[0][0]]
        text_ins = [c for c in cur.execute.call_args_list
                    if "value_text" in c[0][0] and "INSERT" in c[0][0]]
        self.assertEqual(bool_ins[0][0][1], (100, 10, "lactose_free", False))
        self.assertEqual(text_ins[0][0][1], (100, 10, "product_type", "leite"))
        self.assertEqual(sum("UPDATE products SET family_id" in s for s in sqls), 2)
        conn.close.assert_called_once()
        self.assertIn("famílias criadas: 1 | produtos vinculados: 2", saida.getvalue())

    def test_verify_pass_e_falhas(self):
        passos = [
            ([(3,), (4,), (5,)], [[], [("Leite", 5)]], 0),
            ([(3,), (4,), (5,)], [[("X", "motivo")], []], 1),
            ([(1,), (4,), (5,)], [[], []], 1),
            ([(3,), (4,), (1,)], [[], []], 1),
        ]
        for fetchone, fetchall, esperado in passos:
            with self.subTest(fetchone=fetchone, fetchall=fetchall):
                conn, _ = conexao_falsa(fetchone=fetchone, fetchall=fetchall)
                with patch.object(self.mod, "connect", return_value=conn) as connect, \
                        redirect_stdout(io.StringIO()) as saida:
                    self.assertEqual(self.mod.verify(), esperado)
                connect.assert_called_once_with(readonly=True)
                conn.close.assert_called_once()
                texto = saida.getvalue()
                self.assertIn("famílias=", texto)
                if esperado == 0:
                    self.assertIn("RESULT: PASS", texto)
                else:
                    self.assertIn("RESULT: FAIL", texto)

    def test_main_despacha_modos_e_recusa_sem_modo(self):
        for flag, alvo, rc in (("--dry-run", "dry_run", 3),
                               ("--apply", "apply", 4),
                               ("--verify", "verify", 5)):
            with self.subTest(flag=flag), \
                    patch.object(self.mod, alvo, return_value=rc) as funcao, \
                    patch("sys.argv", ["x", flag]):
                self.assertEqual(self.mod.main(), rc)
            funcao.assert_called_once_with()
        with patch("sys.argv", ["x"]), patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.mod.main()
        self.assertEqual(ctx.exception.code, 2)

    def test_guard_main_verify_quando_executado_como_script(self):
        conn, _ = conexao_falsa(
            fetchone=[(3,), (4,), (5,)], fetchall=[[], [("Leite", 5)]])
        with patch("psycopg2.connect", return_value=conn), \
                patch("sys.argv", ["criar_familias_laticinios.py", "--verify"]), \
                redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "criar_familias_laticinios.py"),
                               run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)


class TestConfirmarMarcasModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_modos_confirmar_marcas", "confirmar_marcas.py")

    def test_conectar_le_env_e_remove_aspas_da_senha(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text('# comentario\nsem_igual\nDB_PASSWORD="segredo-falso"\n',
                           encoding="utf-8")
            with patch.object(self.mod, "ENV_PATH", env), \
                    patch.dict(os.environ, {"DB_SOCKET_DIR": "/tmp/sock"}, clear=False), \
                    patch("psycopg2.connect") as connect:
                self.mod.conectar()
        kwargs = connect.call_args.kwargs
        self.assertEqual(kwargs["host"], "/tmp/sock")
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["user"], "home_shopper")
        self.assertEqual(kwargs["password"], "segredo-falso")
        self.assertIs(kwargs["cursor_factory"], psycopg2.extras.RealDictCursor)

        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("DB_PASSWORD='outra'\n", encoding="utf-8")
            with patch.object(self.mod, "ENV_PATH", env), \
                    patch.dict(os.environ, {}, clear=False), \
                    patch("psycopg2.connect") as connect2:
                os.environ.pop("DB_SOCKET_DIR", None)
                self.mod.conectar()
        self.assertEqual(connect2.call_args.kwargs["host"], "/home/hermes")
        self.assertEqual(connect2.call_args.kwargs["password"], "outra")

    def test_confirmar_pula_linha_que_ja_tem_procedencia(self):
        cur = MagicMock()
        cur.fetchall.return_value = [{"id": "p1", "name": "x", "brand": "Marca"}]
        cur.fetchone.return_value = {"brand": "Marca", "brand_origem": "informado",
                                     "brand_status": "com_marca"}
        total, lote = self.mod.confirmar(cur, "jonas", "conferencia")
        # A linha pulada no recheck não foi atualizada: não entra no total.
        self.assertEqual(total, 0)
        uuid.UUID(lote)
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertFalse(any("UPDATE products" in s for s in sqls))
        self.assertFalse(any("INSERT INTO product_brand_audit" in s for s in sqls))

    def test_confirmar_conta_so_as_linhas_atualizadas(self):
        cur = MagicMock()
        cur.fetchall.return_value = [{"id": "p1", "name": "a", "brand": "A"},
                                     {"id": "p2", "name": "b", "brand": "B"},
                                     {"id": "p3", "name": "c", "brand": "C"}]
        cur.fetchone.side_effect = [
            {"brand": None, "brand_origem": None, "brand_status": None},
            {"brand": "B", "brand_origem": "informado", "brand_status": "com_marca"},
            {"brand": None, "brand_origem": None, "brand_status": None},
        ]
        total, _ = self.mod.confirmar(cur, "jonas", "conferencia")
        self.assertEqual(total, 2)
        updates = [c for c in cur.execute.call_args_list if "UPDATE products" in c[0][0]]
        self.assertEqual([c[0][1][2] for c in updates], ["p1", "p3"])

    def test_main_verify_lista_estado_e_faz_rollback(self):
        conn, cur = conexao_falsa(
            fetchall=[[{"status": "com_marca", "origem": "informado", "n": 5}]],
            fetchone=[{"n": 0}])
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch("sys.argv", ["x", "--verify"]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.main(), 0)
        texto = saida.getvalue()
        self.assertIn("  status=com_marca  origem=informado     5", texto)
        self.assertIn("sem procedencia: 0", texto)
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertIn("GROUP BY 1,2", sqls[0])
        self.assertIn("v_products_brand_undeclared", sqls[1])
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()

    def test_main_dry_run_sem_pendentes(self):
        conn, _ = conexao_falsa(fetchall=[[]])
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch("sys.argv", ["x", "--dry-run"]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.main(), 0)
        self.assertIn("nenhum produto sem procedencia", saida.getvalue())
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()

    def test_main_dry_run_lista_pendentes_sem_gravar(self):
        linhas = [{"id": "p1", "name": "Produto", "brand": "Marca"}]
        conn, cur = conexao_falsa(fetchall=[linhas])
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch("sys.argv", ["x", "--dry-run"]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.main(), 0)
        texto = saida.getvalue()
        self.assertIn("Produto", texto)
        self.assertIn("Marca", texto)
        self.assertIn("seriam marcados com com_marca/informado (dry-run)", texto)
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertFalse(any("UPDATE" in s for s in sqls))
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()

    def test_main_apply_confirma_e_faz_commit(self):
        linhas = [{"id": "p1", "name": "Produto", "brand": "Marca"}]
        conn, cur = conexao_falsa(
            fetchall=[linhas, linhas],
            fetchone=[{"brand": None, "brand_origem": None, "brand_status": None}])
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch("sys.argv", ["x", "--apply", "--autor", "jonas",
                                   "--fonte", "conferencia"]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.main(), 0)
        self.assertIn("1 produto(s) com procedencia declarada", saida.getvalue())
        conn.commit.assert_called_once()
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertTrue(any("UPDATE products" in s for s in sqls))
        auditoria = [c for c in cur.execute.call_args_list
                     if "INSERT INTO product_brand_audit" in c[0][0]]
        self.assertEqual(len(auditoria), 1)
        params = auditoria[0][0][1]
        self.assertEqual(params[0], "p1")
        self.assertEqual(params[1], None)
        self.assertEqual(params[2], "Marca")
        uuid.UUID(params[3])
        self.assertEqual(params[4:], ("jonas", "conferencia"))
        conn.close.assert_called_once()

    def test_main_rollback_e_repropaga_excecao(self):
        conn = MagicMock()
        conn.cursor.side_effect = RuntimeError("falha no cursor")
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch("sys.argv", ["x", "--dry-run"]):
            with self.assertRaises(RuntimeError):
                self.mod.main()
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()

    def test_guard_main_dry_run_quando_executado_como_script(self):
        conn, _ = conexao_falsa(fetchall=[[]])
        with patch("pathlib.Path.read_text", return_value="DB_PASSWORD=falso\n"), \
                patch("psycopg2.connect", return_value=conn), \
                patch("sys.argv", ["confirmar_marcas.py", "--dry-run"]), \
                redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "confirmar_marcas.py"),
                               run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()

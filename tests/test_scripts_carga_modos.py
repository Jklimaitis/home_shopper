"""Modos operacionais de carregar_conteudo, carregar_atributos e load_price_refs.

Sem banco real e sem o catalogo real: conexao e cursor sao MagicMock; CSVs e
saidas vao para diretorio temporario. Cobre dry-run/apply/verify, a conexao
read-only, as mensagens de recusa, o despacho do `main()` por `sys.argv` e as
variantes de TLS/--check de load_price_refs.
"""
from __future__ import annotations

import builtins
import csv
import importlib.util
import io
import os
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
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


class TestCarregarConteudoModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_modos_carregar_conteudo", "carregar_conteudo.py")

    def test_connect_usa_dsn_fixo_e_readonly(self):
        with patch("psycopg2.connect") as connect:
            conn = self.mod.connect(readonly=True)
        connect.assert_called_once_with(
            "host=/home/hermes port=5432 dbname=home_shopper user=home_shopper")
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)

        with patch("psycopg2.connect") as connect2:
            conn2 = self.mod.connect(readonly=False)
        conn2.set_session.assert_not_called()

    def test_carregar_plano_le_csv_canonico_em_temporario(self):
        pid_override = next(iter(self.mod.OVERRIDES))
        linhas = [
            [pid_override, "palm sh+co", "FIXED", "1", "un", ""],
            ["p1", "arroz 5kg", "FIXED", "5", "kg", ""],
            ["p2", "leite 1l", "FIXED", "1", "l", ""],
            ["p3", "ovos c/10", "FIXED", "1", "un", "10"],
            ["p4", "shampoo 2x", "FIXED", "350", "ml", "2"],
            ["p5", "granel", "VARIABLE", "", "kg", ""],
            ["p6", "caixa", "OUTRO", "1", "un", ""],
            ["p7", "quebrado", "FIXED", "muito", "kg", ""],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "conteudo.csv"
            with open(arquivo, "w", encoding="utf-8-sig", newline="") as fh:
                escritor = csv.writer(fh, delimiter=";")
                escritor.writerow(["presentation_id", "descricao", "content_kind",
                                   "content_quantity", "content_unit",
                                   "multipack_quantity"])
                escritor.writerows(linhas)
            with patch.object(self.mod, "CSV_CANONICO", str(arquivo)):
                plano, erros = self.mod.carregar_plano()
        por_id = {p[0]: p[2] for p in plano}
        self.assertEqual(por_id[pid_override], self.mod.OVERRIDES[pid_override])
        self.assertEqual(por_id["p1"], ("FIXED", Decimal(5000), "G", None))
        self.assertEqual(por_id["p2"], ("FIXED", Decimal(1000), "ML", None))
        self.assertEqual(por_id["p3"], ("FIXED", Decimal(1), "UN", 10))
        self.assertEqual(por_id["p4"], ("FIXED", Decimal(350), "ML", 2))
        self.assertEqual(por_id["p5"], ("VARIABLE", None, None, None))
        self.assertEqual(por_id["p6"], ("OUTRO", None, None, None))
        self.assertEqual(len(erros), 1)
        self.assertEqual(erros[0][0], "p7")

    def test_cmd_dry_run_compara_plano_grava_csv_e_lista_erros(self):
        plano = [
            ("p1", "Arroz 5kg", ("FIXED", Decimal("5000"), "G", None)),
            ("p2", "Leite 1l", ("FIXED", Decimal("1000"), "ML", None)),
            ("p3", "Granel", ("VARIABLE", None, None, None)),
        ]
        erros = [("p9", "Linha ruim", "saco", "1", "")]
        atual = [
            ("p1", "FIXED", Decimal("5000"), "G", None),
            ("p2", "FIXED", Decimal("900"), "ML", None),
        ]
        conn, cur = conexao_falsa(fetchall=[atual])
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(self.mod, "CAT", tmp), \
                patch.object(self.mod, "carregar_plano",
                             return_value=(plano, erros)), \
                patch.object(self.mod, "connect", return_value=conn) as connect, \
                redirect_stdout(io.StringIO()) as saida:
            self.mod.cmd_dry_run()
            arquivo = Path(tmp) / "plano-carga-conteudo-dryrun.csv"
            conteudo = arquivo.read_text(encoding="utf-8-sig")
        connect.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        texto = saida.getvalue()
        self.assertIn("apresentações que mudariam: 2 de 3", texto)
        self.assertIn("LINHAS COM PROBLEMA (1)", texto)
        self.assertIn("Linha ruim", texto)
        self.assertIn("content_kind alvo:", texto)
        self.assertIn("presentation_id;descricao;content_kind", conteudo)
        self.assertIn("p2;Leite 1l;FIXED;1000;ML;", conteudo)
        sql = cur.execute.call_args[0][0]
        self.assertIn("FROM presentations", sql)

    def test_cmd_dry_run_conta_quantidade_null_no_banco_como_mudanca(self):
        # Banco com kind/unidade/multipack iguais ao alvo, mas content_quantity
        # NULL: o dry-run não pode cair em InvalidOperation e deve contar a
        # apresentação entre as que mudariam.
        plano = [
            ("p1", "Arroz 5kg", ("FIXED", Decimal("5000"), "G", None)),
            ("p2", "Leite 1l", ("FIXED", Decimal("1000"), "ML", None)),
        ]
        atual = [
            ("p1", "FIXED", None, "G", None),
            ("p2", "FIXED", Decimal("1000"), "ML", None),
        ]
        conn, _ = conexao_falsa(fetchall=[atual])
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(self.mod, "CAT", tmp), \
                patch.object(self.mod, "carregar_plano", return_value=(plano, [])), \
                patch.object(self.mod, "connect", return_value=conn), \
                redirect_stdout(io.StringIO()) as saida:
            self.mod.cmd_dry_run()
        self.assertIn("apresentações que mudariam: 1 de 2", saida.getvalue())

    def test_cmd_apply_recusa_csv_com_problema_sem_conectar(self):
        erros = [("p1", "X", "saco", "1", "")]
        with patch.object(self.mod, "carregar_plano", return_value=([], erros)), \
                patch.object(self.mod, "connect") as connect, \
                redirect_stderr(io.StringIO()) as saida:
            with self.assertRaises(SystemExit) as ctx:
                self.mod.cmd_apply()
        connect.assert_not_called()
        self.assertIn("abortando", str(ctx.exception.code))
        self.assertIn("ERRO em X: un=saco q=1 mp=", saida.getvalue())

    def test_cmd_apply_atualiza_em_uma_transacao(self):
        plano = [
            ("p1", "Arroz", ("FIXED", Decimal("5000"), "G", None)),
            ("p2", "Granel", ("VARIABLE", None, None, None)),
        ]
        conn, cur = conexao_falsa()
        with patch.object(self.mod, "carregar_plano", return_value=(plano, [])), \
                patch.object(self.mod, "connect", return_value=conn) as connect, \
                redirect_stdout(io.StringIO()) as saida:
            self.mod.cmd_apply()
        connect.assert_called_once_with()
        conn.__enter__.assert_called_once()
        conn.close.assert_called_once()
        self.assertIn("apply: 2 apresentações atualizadas em uma transação",
                      saida.getvalue())
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertEqual(len(sqls), 2)
        self.assertTrue(all("UPDATE presentations" in s for s in sqls))
        self.assertEqual(cur.execute.call_args_list[0][0][1],
                         ("FIXED", Decimal("5000"), "G", None, "p1"))

    def test_cmd_verify_mostra_distribuicao_e_incoerentes(self):
        conn, cur = conexao_falsa(
            fetchall=[[("FIXED", 10), ("VARIABLE", 2)]], fetchone=[(0,)])
        with patch.object(self.mod, "connect", return_value=conn) as connect, \
                redirect_stdout(io.StringIO()) as saida:
            self.mod.cmd_verify()
        connect.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        texto = saida.getvalue()
        self.assertIn("== estado atual ==", texto)
        self.assertIn("   FIXED: 10", texto)
        self.assertIn("FIXED sem quantity/unit (deveria ser 0): 0", texto)
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertIn("GROUP BY 1", sqls[0])
        self.assertIn("content_kind='FIXED'", sqls[1])

    def test_main_despacha_comandos(self):
        for flag, alvo in (("--dry-run", "cmd_dry_run"),
                           ("--apply", "cmd_apply"),
                           ("--verify", "cmd_verify")):
            with self.subTest(flag=flag), \
                    patch.object(self.mod, alvo) as funcao, \
                    patch("sys.argv", ["x", flag]):
                self.assertIsNone(self.mod.main())
            funcao.assert_called_once_with()
        with patch("sys.argv", ["x"]), patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.mod.main()
        self.assertEqual(ctx.exception.code, 2)

    def test_guard_main_verify_quando_executado_como_script(self):
        conn, _ = conexao_falsa(fetchall=[[]], fetchone=[(0,)])
        with patch("psycopg2.connect", return_value=conn), \
                patch("sys.argv", ["carregar_conteudo.py", "--verify"]), \
                redirect_stdout(io.StringIO()):
            runpy.run_path(str(SCRIPTS / "carregar_conteudo.py"), run_name="__main__")
        conn.close.assert_called_once()


class TestCarregarAtributosModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_modos_carregar_atributos", "carregar_atributos.py")

    def test_connect_usa_socket_dir_e_readonly(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DB_SOCKET_DIR", None)
            with patch("psycopg2.connect") as connect:
                conn = self.mod.connect(readonly=True)
        kwargs = connect.call_args.kwargs
        self.assertEqual(kwargs["host"], "/home/hermes")
        self.assertEqual(kwargs["port"], 5432)
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["user"], "home_shopper")
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)

        with patch.dict(os.environ, {"DB_SOCKET_DIR": "/tmp/socket"}, clear=False), \
                patch("psycopg2.connect") as connect2:
            conn2 = self.mod.connect(readonly=False)
        self.assertEqual(connect2.call_args.kwargs["host"], "/tmp/socket")
        conn2.set_session.assert_not_called()

    def test_diagnosticar_sem_lactose_invalido_vira_erro_e_continua(self):
        plano = [{"product_id": "p1", "nome": "iogurte", "marca": "",
                  "produto": "iogurte", "gordura": "", "variante": "",
                  "sem_lactose": "talvez"}]
        conn, cur = conexao_falsa(fetchone=[("iogurte", None, "laticínios")])
        erros = self.mod.diagnosticar(conn, plano)
        self.assertEqual(erros, ["iogurte: sem_lactose inválido: 'talvez'"])
        self.assertEqual(len(cur.execute.call_args_list), 1)
        self.assertIn("FROM products", cur.execute.call_args[0][0])

    def test_diagnosticar_nomeia_recusas_e_resumo_de_familias(self):
        plano = [
            {"product_id": "p1", "nome": "nao existe", "marca": "",
             "produto": "", "gordura": "", "variante": "", "sem_lactose": ""},
            {"product_id": "p2", "nome": "cafe", "marca": "",
             "produto": "cafe", "gordura": "", "variante": "", "sem_lactose": ""},
            {"product_id": "p3", "nome": "iogurte", "marca": "",
             "produto": "iogurte", "gordura": "", "variante": "", "sem_lactose": ""},
        ]
        conn, _ = conexao_falsa(fetchone=[
            None,
            ("cafe", None, "mercearia"), None,
            ("iogurte", "uuid-fundido", "laticínios"), None,
        ])
        erros = self.mod.diagnosticar(conn, plano)
        self.assertIn("produto inexistente: p1 (nao existe)", erros)
        self.assertIn("fora de Laticínios: cafe (categoria=mercearia)", erros)
        self.assertIn("produto fundido: iogurte", erros)
        self.assertIn("eixo não declarado na categoria: cafe -> product_type", erros)
        self.assertIn("eixo não declarado na categoria: iogurte -> product_type", erros)

        linhas = [
            {"nome": "iogurte a", "marca": "Marca X", "produto": "iogurte",
             "gordura": "desnatado", "variante": "", "sem_lactose": ""},
            {"nome": "iogurte b", "marca": "", "produto": "iogurte",
             "gordura": "desnatado", "variante": "", "sem_lactose": ""},
        ]
        resumo = self.mod.resumo_familias(linhas)
        self.assertIn("2  iogurte | gordura=desnatado", resumo)

    def test_dry_run_pass_e_com_erros(self):
        plano = [
            {"product_id": "p1", "nome": "iogurte", "marca": "", "produto": "iogurte",
             "gordura": "desnatado", "variante": "", "sem_lactose": "TRUE"},
            {"product_id": "p2", "nome": "queijo", "marca": "X", "produto": "queijo",
             "gordura": "", "variante": "", "sem_lactose": ""},
        ]
        conn = MagicMock()
        with patch.object(self.mod, "connect", return_value=conn) as connect, \
                patch.object(self.mod, "ler_plano", return_value=plano), \
                patch.object(self.mod, "diagnosticar", return_value=[]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.dry_run(), 0)
        connect.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        texto = saida.getvalue()
        self.assertIn("plano: 2 produtos | 4 valores", texto)
        self.assertIn("product_type", texto)
        self.assertIn("famílias que a carga produz:", texto)
        self.assertIn("RESULT: PASS", texto)

        conn2 = MagicMock()
        with patch.object(self.mod, "connect", return_value=conn2), \
                patch.object(self.mod, "ler_plano", return_value=plano), \
                patch.object(self.mod, "diagnosticar", return_value=["erro 1"]), \
                redirect_stdout(io.StringIO()) as saida2:
            self.assertEqual(self.mod.dry_run(), 1)
        self.assertIn("ERROS (1):", saida2.getvalue())
        self.assertIn("  - erro 1", saida2.getvalue())
        conn2.close.assert_called_once()

    def test_apply_recusa_plano_com_erro(self):
        conn = MagicMock()
        with patch.object(self.mod, "connect", return_value=conn) as connect, \
                patch.object(self.mod, "ler_plano", return_value=[]), \
                patch.object(self.mod, "diagnosticar", return_value=["erro x"]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 1)
        connect.assert_called_once_with()
        self.assertIn("recusado: o plano tem erro e nada foi escrito", saida.getvalue())
        self.assertIn("  - erro x", saida.getvalue())
        self.assertFalse(conn.__enter__.called)
        conn.close.assert_called_once()

    def test_apply_grava_upsert_texto_e_booleano(self):
        plano = [{"product_id": "p1", "nome": "iogurte", "marca": "",
                  "produto": "iogurte", "gordura": "", "variante": "",
                  "sem_lactose": "TRUE"}]
        conn, cur = conexao_falsa()
        with patch.object(self.mod, "connect", return_value=conn) as connect, \
                patch.object(self.mod, "ler_plano", return_value=plano), \
                patch.object(self.mod, "diagnosticar", return_value=[]), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.apply(), 0)
        connect.assert_called_once_with()
        conn.__enter__.assert_called_once()
        conn.close.assert_called_once()
        self.assertIn("aplicado: 2 valores em 1 produtos", saida.getvalue())
        chamadas = cur.execute.call_args_list
        self.assertEqual(len(chamadas), 2)
        sql_texto, params_texto = chamadas[0][0]
        self.assertIn("value_text) SELECT", sql_texto)
        self.assertIn("value_boolean = NULL", sql_texto)
        self.assertIn("ON CONFLICT (product_id, attribute) DO UPDATE", sql_texto)
        self.assertEqual(params_texto, ("product_type", "iogurte", "p1"))
        sql_bool, params_bool = chamadas[1][0]
        self.assertIn("value_boolean) SELECT", sql_bool)
        self.assertIn("value_text = NULL", sql_bool)
        self.assertEqual(params_bool, ("lactose_free", True, "p1"))

    def test_verify_pass_e_reprova_por_falta_ou_divergencia(self):
        plano = [{"product_id": "p1", "nome": "iogurte", "marca": "",
                  "produto": "iogurte", "gordura": "", "variante": "",
                  "sem_lactose": "TRUE"}]

        iguais = [("p1", "product_type", "iogurte", None),
                  ("p1", "lactose_free", None, True)]
        conn, cur = conexao_falsa(fetchall=[iguais])
        with patch.object(self.mod, "connect", return_value=conn) as connect, \
                patch.object(self.mod, "ler_plano", return_value=plano), \
                redirect_stdout(io.StringIO()) as saida:
            self.assertEqual(self.mod.verify(), 0)
        connect.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()
        self.assertIn("plano=2 banco=2 faltando=0 divergente=0 extra=0",
                      saida.getvalue())
        self.assertIn("famílias lidas do banco", saida.getvalue())
        self.assertIn("RESULT: PASS", saida.getvalue())

        faltando = [("p1", "lactose_free", None, True)]
        conn2, _ = conexao_falsa(fetchall=[faltando])
        with patch.object(self.mod, "connect", return_value=conn2), \
                patch.object(self.mod, "ler_plano", return_value=plano), \
                redirect_stdout(io.StringIO()) as saida2:
            self.assertEqual(self.mod.verify(), 1)
        self.assertIn("faltando: ('p1', 'product_type')", saida2.getvalue())

        divergente = [("p1", "product_type", "outro", None),
                      ("p1", "lactose_free", None, True)]
        conn3, _ = conexao_falsa(fetchall=[divergente])
        with patch.object(self.mod, "connect", return_value=conn3), \
                patch.object(self.mod, "ler_plano", return_value=plano), \
                redirect_stdout(io.StringIO()) as saida3:
            self.assertEqual(self.mod.verify(), 1)
        self.assertIn("divergente: ('p1', 'product_type') "
                      "esperado='iogurte' atual='outro'", saida3.getvalue())

    def test_main_despacha_modos(self):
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

    def test_guard_main_dry_run_com_csv_em_temporario(self):
        real_open = builtins.open

        def abrir(caminho, *args, **kwargs):
            if str(caminho).endswith("plano-atributos-laticinios-2026-11-30.csv"):
                return io.StringIO(
                    "product_id;produto;gordura;variante;sem_lactose\n")
            return real_open(caminho, *args, **kwargs)

        conn = MagicMock()
        with patch("builtins.open", side_effect=abrir), \
                patch("psycopg2.connect", return_value=conn), \
                patch("sys.argv", ["carregar_atributos.py", "--dry-run"]), \
                redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "carregar_atributos.py"),
                               run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)
        conn.close.assert_called_once()


class TestLoadPriceRefsModos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_modos_load_price_refs", "load_price_refs.py")

    AMBIENTE_DB = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD",
                   "DB_SSL_MODE", "DB_SSL_ROOT_CERT")

    def _sem_db_env(self):
        for chave in self.AMBIENTE_DB:
            os.environ.pop(chave, None)

    def test_connect_readonly_padrao_e_com_tls(self):
        with patch.dict(os.environ, {}, clear=False), \
                patch("psycopg2.connect") as connect:
            self._sem_db_env()
            conn = self.mod._connect_readonly()
        kwargs = connect.call_args.kwargs
        self.assertEqual(kwargs, {
            "host": "localhost", "port": 5432, "dbname": "home_shopper",
            "user": "home_shopper", "password": "", "sslmode": "prefer",
        })
        conn.set_session.assert_called_once_with(readonly=True)

        env = {
            "DB_HOST": "db.exemplo", "DB_PORT": "6543", "DB_NAME": "outra",
            "DB_USER": "u", "DB_PASSWORD": "p", "DB_SSL_MODE": "verify-full",
            "DB_SSL_ROOT_CERT": " /tmp/ca.pem ",
        }
        with patch.dict(os.environ, env, clear=False), \
                patch("psycopg2.connect") as connect2:
            conn2 = self.mod._connect_readonly()
        kwargs2 = connect2.call_args.kwargs
        self.assertEqual(kwargs2["host"], "db.exemplo")
        self.assertEqual(kwargs2["port"], 6543)
        self.assertEqual(kwargs2["dbname"], "outra")
        self.assertEqual(kwargs2["user"], "u")
        self.assertEqual(kwargs2["password"], "p")
        self.assertEqual(kwargs2["sslmode"], "verify-full")
        self.assertEqual(kwargs2["sslrootcert"], "/tmp/ca.pem")
        conn2.set_session.assert_called_once_with(readonly=True)

    def test_connect_readonly_verify_full_exige_ca(self):
        env = {"DB_SSL_MODE": "verify-full", "DB_SSL_ROOT_CERT": "  "}
        with patch.dict(os.environ, env, clear=False), \
                patch("psycopg2.connect") as connect:
            with self.assertRaises(SystemExit) as ctx:
                self.mod._connect_readonly()
        connect.assert_not_called()
        self.assertIn("DB_SSL_ROOT_CERT", str(ctx.exception.code))

    def test_verificar_com_conexao_propria_fecha_e_aceita_filtro(self):
        uid = "00000000-0000-0000-0000-000000000001"
        conn, cur = conexao_falsa(fetchone=[(2, 1, 10)])
        with patch.object(self.mod, "_connect_readonly", return_value=conn) as abrir:
            resultado = self.mod.verificar(uid)
        abrir.assert_called_once_with()
        conn.close.assert_called_once()
        self.assertEqual(resultado, {"faltando": 2, "atualizaria": 1,
                                     "chaves": 10, "codigo": 1})
        sql = cur.execute.call_args[0][0]
        self.assertIn(f"WHERE v.user_id = '{uid}'::uuid", sql)

        conn2, cur2 = conexao_falsa(fetchone=[(0, 0, 5)])
        with patch.object(self.mod, "_connect_readonly", return_value=conn2):
            resultado2 = self.mod.verificar(None)
        conn2.close.assert_called_once()
        self.assertEqual(resultado2["codigo"], 0)
        self.assertNotIn("WHERE v.user_id", cur2.execute.call_args[0][0])

    def test_main_check_devolve_1_quando_defasado_e_0_quando_em_dia(self):
        uid = "00000000-0000-0000-0000-000000000001"
        with patch.object(self.mod, "verificar",
                          return_value={"chaves": 10, "faltando": 2,
                                        "atualizaria": 1, "codigo": 1}) as verif, \
                patch("sys.argv", ["x", "--check"]), \
                redirect_stdout(io.StringIO()) as saida, \
                redirect_stderr(io.StringIO()) as erro:
            self.assertEqual(self.mod.main(), 1)
        verif.assert_called_once_with(None)
        self.assertEqual(saida.getvalue(), "")
        self.assertIn("10 chave(s) na view", erro.getvalue())
        self.assertIn("2 faltando", erro.getvalue())
        self.assertIn("1 com valor divergente", erro.getvalue())
        self.assertIn("# defasagem", erro.getvalue())

        with patch.object(self.mod, "verificar",
                          return_value={"chaves": 10, "faltando": 0,
                                        "atualizaria": 0, "codigo": 0}) as verif2, \
                patch("sys.argv", ["x", "--check", "--user-id", uid]), \
                redirect_stdout(io.StringIO()) as saida2, \
                redirect_stderr(io.StringIO()) as erro2:
            self.assertEqual(self.mod.main(), 0)
        verif2.assert_called_once_with(uid)
        self.assertEqual(saida2.getvalue(), "")
        self.assertIn("# em dia", erro2.getvalue())

    def test_main_emite_sql_transacional_sem_transacao_e_com_user_id(self):
        uid = "00000000-0000-0000-0000-000000000001"
        with patch("sys.argv", ["x"]), redirect_stdout(io.StringIO()) as saida, \
                redirect_stderr(io.StringIO()) as erro:
            self.assertEqual(self.mod.main(), 0)
        texto = saida.getvalue()
        self.assertTrue(texto.startswith("BEGIN;\n"))
        self.assertTrue(texto.rstrip().endswith("COMMIT;"))
        self.assertIn("INSERT INTO price_refs", texto)
        self.assertIn("# price_refs batch: all users", erro.getvalue())

        with patch("sys.argv", ["x", "--no-transaction"]), \
                redirect_stdout(io.StringIO()) as saida2, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(self.mod.main(), 0)
        texto2 = saida2.getvalue()
        self.assertNotIn("BEGIN;", texto2)
        self.assertNotIn("COMMIT;", texto2)
        self.assertIn("INSERT INTO price_refs", texto2)

        with patch("sys.argv", ["x", "--user-id", uid]), \
                redirect_stdout(io.StringIO()) as saida3, \
                redirect_stderr(io.StringIO()) as erro3:
            self.assertEqual(self.mod.main(), 0)
        self.assertIn(f"WHERE va.user_id = '{uid}'::uuid", saida3.getvalue())
        self.assertIn(f"# price_refs batch: user {uid}", erro3.getvalue())

    def test_build_check_sql_recusa_user_id_invalido(self):
        with self.assertRaises(SystemExit) as ctx:
            self.mod.build_check_sql("nao-e-uuid")
        self.assertIn("not a UUID", str(ctx.exception.code))

    def test_main_recusa_user_id_invalido(self):
        with patch("sys.argv", ["x", "--user-id", "nao-e-uuid"]), \
                redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.mod.main()
        self.assertIn("not a UUID", str(ctx.exception.code))

    def test_guard_main_check_quando_executado_como_script(self):
        conn, _ = conexao_falsa(fetchone=[(0, 0, 5)])
        with patch("psycopg2.connect", return_value=conn), \
                patch("sys.argv", ["load_price_refs.py", "--check"]), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_path(str(SCRIPTS / "load_price_refs.py"),
                               run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)
        conn.set_session.assert_called_once_with(readonly=True)
        conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

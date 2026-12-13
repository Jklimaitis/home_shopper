#!/usr/bin/env python3
"""Os quatro scripts administrativos que nenhum teste executava.

Sobraram em zero na medição de 2026-12-12 (`medir_cobertura_scripts.py`):
`provision_owner` (202 comandos), `curadoria_pedidos` (173),
`corrigir_mercearia_pos_revisao` (118) e `nome_fantasia` (72). Nenhum deles roda
sozinho -- todos são rodados à mão pela administração --, e é por isso que a
quebra chega como "o script fez a coisa errada", não como job vermelho.

O que cada um decide, e é o que fica pinado:

* `provision_owner` -- a conta só nasce sobre a identidade confirmada
  (`expected_email`), sem credencial prévia, sem e-mail em uso, com a contagem e
  o hash do histórico idênticos antes e depois; o `.env` só é trocado no fim e
  volta do backup quando a operação cancela;
* `curadoria_pedidos` -- dry-run antes de escrever, proposta que não cobre todos
  os pedidos abertos é recusada inteira, e linha de nota já consolidada **não**
  é religada sem `--religar-consolidadas`;
* `corrigir_mercearia_pos_revisao` -- as dez decisões da revisão de 2026-11-30
  (não inferências), aplicadas só onde divergem, com `--dry-run` sem escrita;
* `nome_fantasia` -- nome vazio recusado, e toda escrita deixa `audit_log` com
  a razão social e a fantasia (renomear loja muda todo histórico de preço).

Sem banco e sem rede: `psycopg2.connect` é substituído, o `.env` é fixture em
diretório temporário (nunca o real, que tem senha).
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
for caminho in (str(ROOT), str(SCRIPTS)):
    if caminho not in sys.path:
        sys.path.insert(0, caminho)


def load_script(nome: str, arquivo: str):
    """Carrega `scripts/<arquivo>` como modulo proprio (sem nome colidente)."""
    spec = importlib.util.spec_from_file_location(nome, SCRIPTS / arquivo)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nome] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def conn_falsa(*, autocommit=False):
    """Conexao com cursor servido por `with conn.cursor() as cur`."""
    conn = MagicMock()
    conn.autocommit = autocommit
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    conn.cursor.return_value.__exit__.return_value = False
    return conn, cur


def saida(funcao, *args, **kwargs) -> tuple[str, object]:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        resultado = funcao(*args, **kwargs)
    return buffer.getvalue(), resultado


def sqls(cur) -> list[str]:
    return [str(c.args[0]) for c in cur.execute.call_args_list]


class NomeFantasiaTests(unittest.TestCase):
    """`--set` grava a fantasia e o rastro; `--clear` volta a razao social."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_nome_fantasia", "nome_fantasia.py")

    def test_listar_mostra_razao_fantasia_e_notas(self):
        conn, cur = conn_falsa()
        cur.fetchall.return_value = [
            {"cnpj": "11111111000111", "razao_social": "ARMAZEM BRASIL LTDA",
             "fantasia": "Sacolão", "notas": 12},
            {"cnpj": "22222222000122", "razao_social": "MERCADO X", "fantasia": None, "notas": 0},
        ]
        texto, rc = saida(self.mod.listar, conn)
        self.assertEqual(rc, 0)
        self.assertIn("Sacolão", texto)
        self.assertIn("—", texto)          # sem fantasia cai no travessao
        self.assertIn("2 loja(s) | com fantasia: 1", texto)

    def test_nome_vazio_e_recusado_sem_tocar_no_banco(self):
        conn, cur = conn_falsa()
        texto, rc = saida(self.mod.definir, conn, "11111111000111", "   ")
        self.assertEqual(rc, 2)
        self.assertIn("recusado: nome fantasia vazio", texto)
        cur.execute.assert_not_called()

    def test_cnpj_inexistente_nao_atualiza_nada(self):
        conn, cur = conn_falsa()
        cur.fetchone.return_value = None
        texto, rc = saida(self.mod.definir, conn, "33333333000133", "Loja")
        self.assertEqual(rc, 2)
        self.assertIn("nenhuma loja com CNPJ", texto)
        self.assertFalse(any(s.startswith("UPDATE") for s in sqls(cur)))

    def test_set_trava_a_linha_e_audita_antes_e_depois(self):
        conn, cur = conn_falsa()
        cur.fetchone.return_value = {"id": "s-1", "name": "ARMAZEM BRASIL LTDA", "trade_name": None}
        texto, rc = saida(self.mod.definir, conn, "11111111000111", "  Sacolão  ")
        self.assertEqual(rc, 0)
        primeiro = sqls(cur)[0]
        self.assertIn("FOR UPDATE", primeiro)
        update_call = [c for c in cur.execute.call_args_list if str(c.args[0]).startswith("UPDATE stores")][0]
        update = str(update_call.args[0])
        self.assertIn("SET trade_name = %s", update)
        audit = [c for c in cur.execute.call_args_list if "INSERT INTO audit_log" in str(c.args[0])][0]
        params = audit.args[1]
        self.assertEqual(params[0], self.mod.ATOR)
        self.assertEqual(params[1], "s-1")
        self.assertEqual(json.loads(params[2]), {"trade_name": None})
        # ACHADO: o banco recebe `nome.strip()`, mas o rastro grava o valor como
        # veio. Com espaco na ponta, `audit_log.after_data` nao e o que ficou
        # gravado. Comportamento atual pinado de proposito; a correcao e um diff
        # de uma linha em `definir` e este assert cai junto.
        self.assertEqual(update_call.args[1], ("Sacolão", "s-1"))
        self.assertEqual(json.loads(params[3]), {"trade_name": "  Sacolão  "})
        # O mesmo vale para a mensagem: mostra o valor como veio, nao o gravado.
        self.assertIn("ARMAZEM BRASIL LTDA: fantasia =   Sacolão", texto)

    def test_clear_volta_para_a_razao_social(self):
        conn, cur = conn_falsa()
        cur.fetchone.return_value = {"id": "s-1", "name": "ARMAZEM", "trade_name": "Sacolão"}
        texto, rc = saida(self.mod.definir, conn, "11111111000111", None)
        self.assertEqual(rc, 0)
        update = [c for c in cur.execute.call_args_list if str(c.args[0]).startswith("UPDATE stores")][0]
        self.assertIsNone(update.args[1][0])
        audit = [c for c in cur.execute.call_args_list if "INSERT INTO audit_log" in str(c.args[0])][0]
        self.assertEqual(json.loads(audit.args[1][2]), {"trade_name": "Sacolão"})
        self.assertEqual(json.loads(audit.args[1][3]), {"trade_name": None})
        self.assertIn("fantasia = (razão social)", texto)

    def test_verify_reprova_fantasia_em_branco(self):
        for vazias, esperado, marcador in ((0, 0, "RESULT: PASS"), (2, 1, "RESULT: FAIL")):
            with self.subTest(vazias=vazias):
                conn, cur = conn_falsa()
                cur.fetchone.side_effect = [{"n": vazias}, {"n": 5}]
                texto, rc = saida(self.mod.verificar, conn)
                self.assertEqual(rc, esperado)
                self.assertIn(marcador, texto)
                self.assertIn("lojas: 5 | fantasias em branco:", texto)

    def test_conectar_com_dsn_de_teste_assina_o_ator(self):
        conn, cur = conn_falsa()
        with patch.dict(os.environ, {"HS_DB_DSN": "postgresql://teste"}, clear=False), \
                patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar:
            self.assertIs(self.mod.conectar(), conn)
        self.assertEqual(conectar.call_args.args[0], "postgresql://teste")
        self.assertIn("set_config('app.user_id'", sqls(cur)[0])
        self.assertEqual(cur.execute.call_args.args[1], (self.mod.ATOR,))
        conn.commit.assert_called_once()

    def test_main_despacha_os_modos(self):
        conn, cur = conn_falsa()
        cur.fetchall.return_value = []
        for argv, alvo in ((["--list"], "listar"),
                           (["--set", "11111111000111", "Loja"], "definir"),
                           (["--clear", "11111111000111"], "definir"),
                           (["--verify"], "verificar")):
            with self.subTest(modo=argv[0]), \
                    patch.object(self.mod, "conectar", return_value=conn), \
                    patch.object(self.mod, alvo, return_value=0) as funcao, \
                    patch.object(sys, "argv", ["nome_fantasia.py", *argv]), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(self.mod.main(), 0)
            funcao.assert_called_once()
        conn.close.assert_called()


class CorrigirMerceariaTests(unittest.TestCase):
    """As dez decisoes da revisao de Mercearia, aplicadas so onde divergem."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_corrigir_mercearia", "corrigir_mercearia_pos_revisao.py")

    def test_as_decisoes_declaradas_continuam_as_mesmas(self):
        ajustes = self.mod.AJUSTES
        self.assertEqual(len(ajustes), 10)
        # Diet + sabor sao a variante da gelatina (decisao dele, nao inferencia).
        self.assertEqual(ajustes["gelat oetker d 12g a"]["eixos"],
                         {"product_type": "gelatina", "variant": "diet morango"})
        # Nissin e macarrao instantaneo, nao macarrao seco.
        self.assertEqual(ajustes["mac nissin cup 69g g"]["eixos"],
                         {"product_type": "macarrao instantaneo"})
        # Marca dentro do tipo: noz mariposa vira noz, variante fica vazia.
        self.assertEqual(ajustes["nozes mariposa l kg"]["eixos"],
                         {"product_type": "noz", "variant": ""})
        # Nome e tipo corrigidos juntos: era o que segurava a familia "Molho tradicional".
        self.assertEqual(ajustes["molho heinz 240g tra"]["nome"], "ketchup heinz 240g")
        self.assertEqual(ajustes["molho heinz 240g tra"]["eixos"]["product_type"], "ketchup")
        # Frango empanado vai para Carnes com os tres eixos da categoria.
        self.assertEqual(ajustes["chiksupre300gr"]["categoria"], "Carnes")
        self.assertEqual(ajustes["chiksupre300gr"]["eixos"],
                         {"species": "frango", "cut": "peito", "seasoning": "empanado"})

    def test_resolver_aceita_nome_atual_e_novo_para_ser_reexecutavel(self):
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [
            ("p-1", "c-1", "Mercearia"),   # produto encontrado
            ("c-1",),                       # categoria existe
            (1,),                           # eixo declarado
            (1,),                           # eixo declarado
        ]
        with patch.object(self.mod, "AJUSTES", {"molho heinz 240g tra": {
                "nome": "ketchup heinz 240g",
                "eixos": {"product_type": "ketchup", "variant": "tradicional"}}}):
            plano, erros = self.mod.resolver(conn)
        self.assertEqual(erros, [])
        primeiro = cur.execute.call_args_list[0]
        self.assertIn("IN (%s, %s)", primeiro.args[0])
        self.assertEqual(primeiro.args[1], ("molho heinz 240g tra", "ketchup heinz 240g"))
        self.assertEqual(plano[0]["categoria_id"], "c-1")
        self.assertEqual(plano[0]["categoria"], "Mercearia")

    def test_resolver_recusa_produto_categoria_e_eixo_inexistentes(self):
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [None, ("p-1", "c-1", "Mercearia"), None]
        with patch.object(self.mod, "AJUSTES",
                          {"sumiu": {"eixos": {"x": "1"}},
                           "sem categoria": {"categoria": "Nada", "eixos": {}}}):
            plano, erros = self.mod.resolver(conn)
        self.assertEqual(plano, [])
        self.assertIn("produto inexistente: sumiu", erros)
        self.assertIn("categoria inexistente: Nada", erros)

    def test_eixo_nao_declarado_na_categoria_e_erro(self):
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [("p-1", "c-1", "Mercearia"), ("c-1",), None]
        with patch.object(self.mod, "AJUSTES", {"prod": {"eixos": {"species": "frango"}}}):
            plano, erros = self.mod.resolver(conn)
        self.assertIn("eixo species não declarado em Mercearia", erros[0])
        self.assertEqual(len(plano), 1)  # o plano segue, o apply é que recusa

    def test_dry_run_nao_emite_um_unico_comando_de_escrita(self):
        conn, cur = conn_falsa()
        plano = [{"id": "p-1", "nome_atual": "velho", "categoria_id": "c-1",
                  "categoria": "Mercearia", "nome": "novo",
                  "eixos": {"product_type": "noz", "variant": ""}}]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "resolver", return_value=(plano, [])), \
                patch.object(sys, "argv", ["x", "--dry-run"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertEqual(sqls(cur), [])
        self.assertIn("nome -> 'novo'", texto)
        self.assertIn("RESULT: PASS -- plano coerente", texto)

    def test_aplicar_sem_escrever_so_conta(self):
        conn, cur = conn_falsa()
        plano = [{"id": "p-1", "nome_atual": "velho", "categoria_id": "c-1",
                  "eixos": {"product_type": "noz", "variant": ""}}]
        resumo = self.mod.aplicar(conn, plano, escrever=False)
        self.assertEqual(resumo, {"renomeados": 0, "movidos": 0, "valores": 2, "limpos": 0})
        self.assertEqual(sqls(cur), [])

    def test_aplicar_escrevendo_renomeia_move_limpa_e_faz_upsert(self):
        conn, cur = conn_falsa()
        type(cur).rowcount = PropertyMock(return_value=1)
        plano = [{"id": "p-1", "nome_atual": "velho", "categoria_id": "c-1",
                  "nome": "novo", "categoria": "Carnes",
                  "eixos": {"product_type": "noz", "variant": "", "species": "frango"}}]
        resumo = self.mod.aplicar(conn, plano, escrever=True)
        comandos = sqls(cur)
        self.assertTrue(comandos[0].startswith("UPDATE products SET name"))
        self.assertIn("category_id IS DISTINCT FROM", comandos[1])
        # Eixo com valor: UPSERT que zera a coluna booleana; eixo vazio: DELETE
        # em vez de gravar string vazia.
        upserts = [s for s in comandos if "ON CONFLICT (product_id, attribute) DO UPDATE" in s]
        self.assertEqual(len(upserts), 2)
        self.assertTrue(all("value_boolean = NULL" in s for s in upserts))
        self.assertEqual(len([s for s in comandos if s.startswith("DELETE FROM product_attributes")]), 1)
        # `valores` conta so o eixo com valor; o eixo limpo entra em `limpos`.
        self.assertEqual(resumo, {"renomeados": 0, "movidos": 1, "valores": 2, "limpos": 1})

    def test_apply_recusa_quando_o_plano_tem_erro(self):
        conn, cur = conn_falsa()
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "resolver", return_value=([], ["produto inexistente: x"])), \
                patch.object(sys, "argv", ["x", "--apply"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("recusado: o plano tem erro e nada foi escrito", texto)
        self.assertFalse(any(s.startswith(("UPDATE", "INSERT", "DELETE")) for s in sqls(cur)))

    def test_verify_compara_o_valor_gravado_e_a_categoria(self):
        conn, cur = conn_falsa()
        plano = [{"id": "p-1", "nome_atual": "velho", "categoria_id": "c-1",
                  "categoria": "Carnes", "eixos": {"species": "frango"}}]
        cur.fetchone.side_effect = [("frango",), ("Carnes",)]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "resolver", return_value=(plano, [])), \
                patch.object(sys, "argv", ["x", "--verify"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertIn("conferidos: 1 produtos | divergências: 0", texto)

    def test_verify_reprova_divergencia_de_valor(self):
        conn, cur = conn_falsa()
        plano = [{"id": "p-1", "nome_atual": "velho", "categoria_id": "c-1",
                  "eixos": {"species": "frango"}}]
        cur.fetchone.side_effect = [("",)]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "resolver", return_value=(plano, [])), \
                patch.object(sys, "argv", ["x", "--verify"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("esperado 'frango' atual ''", texto)
        self.assertIn("RESULT: FAIL", texto)


class CuradoriaPedidosTests(unittest.TestCase):
    """A proposta cria o produto E religa a linha -- sem cobrir tudo, nao roda."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_curadoria_pedidos", "curadoria_pedidos.py")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = Path(self.tmp.name) / ".env"
        self.admin = "11111111-1111-1111-1111-111111111111"

    def _env(self, conteudo: str) -> None:
        self.env.write_text(conteudo, encoding="utf-8")

    def _patch_env(self):
        real = os.path.expanduser

        def expandir(caminho):
            return str(self.env) if str(caminho).endswith(".env") else real(caminho)

        return patch.object(self.mod.os.path, "expanduser", side_effect=expandir)

    def test_admin_vem_da_allowlist_e_recusa_allowlist_vazia_ou_invalida(self):
        self._env(f'CATALOG_ADMIN_USER_IDS="{self.admin},outro-que-nao-importa"\n')
        with self._patch_env():
            self.assertEqual(self.mod.catalogo_admin(), self.admin)

        for conteudo, trecho in (("CATALOG_ADMIN_USER_IDS=\n", "vazio"),
                                 ("CATALOG_ADMIN_USER_IDS=nao-e-uuid\n", "invalido")):
            with self.subTest(trecho=trecho):
                self._env(conteudo)
                with self._patch_env(), self.assertRaises(SystemExit) as erro:
                    self.mod.catalogo_admin()
                self.assertIn(trecho, str(erro.exception))

    def _item(self):
        return {"chave": "k1", "nome": "Arroz Tio Joao 5kg", "marca": "Tio Joao",
                "categoria": "Mercearia", "casa": ["ARROZ TIO JOAO"],
                "eixos": {"product_type": "arroz"},
                "apresentacao": {"sale_unit": "KG", "factor_base": 5, "content_kind": "FIXED",
                                 "content_quantity": 5, "content_unit": "KG",
                                 "multipack_quantity": None}}

    def test_diagnosticar_confere_cada_item_antes_de_escrever(self):
        conn, cur = conn_falsa()
        item = self._item()
        with patch.object(self.mod, "ler_proposta", return_value=[item]):
            cur.fetchall.return_value = [{"id": "r-1", "nome": "ARROZ TIO JOAO 5KG"}]
            cur.fetchone.side_effect = [
                {"id": "c-1"},     # categoria (RealDictCursor: linha por nome)
                {"x": 1},          # eixo declarado
                None,              # produto ainda nao existe
                {"n": 1},          # total de pedidos abertos
            ]
            plano, erros = self.mod.diagnosticar(conn, [item])
        self.assertEqual(erros, [])
        self.assertEqual(plano[0]["categoria_id"], "c-1")
        self.assertEqual(plano[0]["pedidos"], [{"id": "r-1", "nome": "ARROZ TIO JOAO 5KG"}])

    def test_diagnosticar_aponta_cada_defeito_da_proposta(self):
        casos = [
            ("categoria inexistente", [None], self._item()),
            ("eixo 'species' não declarado",
             [{"id": "c-1"}, None, None], {**self._item(), "eixos": {"species": "x"}}),
            ("produto já existe",
             [{"id": "c-1"}, {"x": 1}, {"x": 1}], self._item()),
        ]
        for esperado, respostas, item in casos:
            with self.subTest(esperado=esperado):
                conn, cur = conn_falsa()
                cur.fetchall.return_value = []
                cur.fetchone.side_effect = respostas + [{"n": 0}]
                _, erros = self.mod.diagnosticar(conn, [item])
                self.assertTrue(any(esperado in e for e in erros), erros)

    def test_proposta_que_nao_cobre_todos_os_abertos_e_recusada(self):
        conn, cur = conn_falsa()
        item = self._item()
        cur.fetchall.return_value = [{"id": "r-1", "nome": "ARROZ"}]
        cur.fetchone.side_effect = [{"id": "c-1"}, {"x": 1}, None, {"n": 3}]
        _, erros = self.mod.diagnosticar(conn, [item])
        self.assertTrue(any("a proposta não cobre todos" in e for e in erros), erros)
        # E nada foi escrito: `diagnosticar` so le.
        self.assertFalse(any(s.startswith(("INSERT", "UPDATE", "DELETE")) for s in sqls(cur)))

    def test_fixed_sem_quantidade_e_multipack_invalido_sao_erro(self):
        conn, cur = conn_falsa()
        item = self._item()
        item["apresentacao"] = {**item["apresentacao"], "content_quantity": None,
                                "multipack_quantity": 1}
        cur.fetchall.return_value = []
        cur.fetchone.side_effect = [{"id": "c-1"}, {"x": 1}, None, {"n": 0}]
        _, erros = self.mod.diagnosticar(conn, [item])
        self.assertTrue(any("FIXED sem content_quantity" in e for e in erros), erros)
        self.assertTrue(any("multipack_quantity deve ser > 1" in e for e in erros), erros)
        self.assertTrue(any("nenhum pedido OPEN casa" in e for e in erros), erros)

    def test_criar_assina_o_admin_e_grava_marca_com_procedencia(self):
        conn, cur = conn_falsa()
        plano = [{"item": self._item(), "categoria_id": "c-1",
                  "pedidos": [{"id": "r-1", "nome": "ARROZ"}]}]
        with patch.object(self.mod, "catalogo_admin", return_value=self.admin), \
                patch.object(self.mod, "reopen_review_line") as reopen, \
                patch.object(self.mod, "apply_review_decision") as decidir:
            cur.fetchone.return_value = {"id": "l-1", "receipt_id": "sr-1",
                                         "review_state": "NO_MATCH", "receipt_status": "PENDING"}
            resumo = self.mod.criar(conn, plano)
        comandos = sqls(cur)
        self.assertIn("set_config('app.user_id'", comandos[0])
        produtos = [c for c in cur.execute.call_args_list if "INSERT INTO products" in str(c.args[0])][0]
        # Marca informada exige status e procedencia (db/039).
        self.assertEqual(produtos.args[1][3], "com_marca")
        self.assertEqual(produtos.args[1][4], "informado")
        self.assertEqual(produtos.args[1][6], "G")   # venda KG -> base G
        self.assertEqual(resumo["produtos"], 1)
        self.assertEqual(resumo["pedidos"], 1)
        self.assertEqual(resumo["religadas"], 1)
        reopen.assert_called_once()
        decidir.assert_called_once()
        self.assertEqual(decidir.call_args.args[2], "CONFIRMED")

    def test_eixo_booleano_vai_para_coluna_booleana(self):
        conn, cur = conn_falsa()
        item = {**self._item(), "eixos": {"integral": "true", "product_type": "arroz"}}
        plano = [{"item": item, "categoria_id": "c-1", "pedidos": []}]
        with patch.object(self.mod, "catalogo_admin", return_value=self.admin):
            self.mod.criar(conn, plano)
        inserts = [c for c in cur.execute.call_args_list if "INSERT INTO product_attributes" in str(c.args[0])]
        self.assertIn("value_boolean", inserts[0].args[0])
        self.assertIs(inserts[0].args[1][3], True)
        self.assertIn("value_text", inserts[1].args[0])

    def test_linha_de_nota_consolidada_nao_e_religada_sem_decisao_explicita(self):
        conn, cur = conn_falsa()
        plano = [{"item": self._item(), "categoria_id": "c-1",
                  "pedidos": [{"id": "r-1", "nome": "ARROZ"}]}]
        cur.fetchone.return_value = {"id": "l-1", "receipt_id": "sr-1",
                                     "review_state": "NO_MATCH", "receipt_status": "CONSOLIDATED"}
        with patch.object(self.mod, "catalogo_admin", return_value=self.admin), \
                patch.object(self.mod, "apply_review_decision") as decidir:
            resumo = self.mod.criar(conn, plano, religar_consolidadas=False)
        decidir.assert_not_called()
        self.assertEqual(resumo["puladas"][0], "ARROZ: nota CONSOLIDATED — produto criado, linha não religada")

        with patch.object(self.mod, "catalogo_admin", return_value=self.admin), \
                patch.object(self.mod, "reopen_review_line"), \
                patch.object(self.mod, "apply_review_decision"):
            resumo = self.mod.criar(conn, plano, religar_consolidadas=True)
        self.assertEqual(resumo["consolidadas"], 1)
        self.assertEqual(resumo["religadas"], 1)

    def test_falha_ao_religar_entra_no_resumo_sem_derrubar_o_resto(self):
        conn, cur = conn_falsa()
        plano = [{"item": self._item(), "categoria_id": "c-1",
                  "pedidos": [{"id": "r-1", "nome": "ARROZ"}]}]
        cur.fetchone.return_value = {"id": "l-1", "receipt_id": "sr-1",
                                     "review_state": "NO_MATCH", "receipt_status": "PENDING"}
        with patch.object(self.mod, "catalogo_admin", return_value=self.admin), \
                patch.object(self.mod, "reopen_review_line"), \
                patch.object(self.mod, "apply_review_decision", side_effect=ValueError("linha travada")):
            resumo = self.mod.criar(conn, plano)
        self.assertEqual(resumo["falhas"], ["ARROZ: linha travada"])
        self.assertEqual(resumo["produtos"], 1)

    def test_pedido_sem_linha_de_origem_e_pulado_sem_erro(self):
        conn, cur = conn_falsa()
        plano = [{"item": self._item(), "categoria_id": "c-1",
                  "pedidos": [{"id": "r-1", "nome": "ARROZ"}]}]
        cur.fetchone.return_value = None
        with patch.object(self.mod, "catalogo_admin", return_value=self.admin):
            resumo = self.mod.criar(conn, plano)
        self.assertEqual((resumo["religadas"], resumo["falhas"]), (0, []))

    def test_apply_recusa_proposta_com_erro_sem_escrever(self):
        conn, cur = conn_falsa()
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_proposta", return_value=[]), \
                patch.object(self.mod, "diagnosticar", return_value=([], ["cobertura: 0 de 3"])), \
                patch.object(sys, "argv", ["x", "--apply"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("recusado: a proposta tem erro e nada foi escrito", texto)
        conn.commit.assert_not_called()

    def test_dry_run_abre_conexao_read_only_e_fecha(self):
        conn, cur = conn_falsa()
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch.object(self.mod, "ler_proposta", return_value=[]), \
                patch.object(self.mod, "diagnosticar", return_value=([], [])), \
                patch.object(sys, "argv", ["x", "--dry-run"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertTrue(conectar.call_args.kwargs["readonly"])
        self.assertIn("RESULT: PASS -- proposta coerente (dry-run, nada escrito)", texto)
        conn.close.assert_called_once()

    def test_verify_reprova_produto_ausente_e_pedido_ainda_aberto(self):
        conn, cur = conn_falsa()
        item = self._item()
        cur.fetchone.side_effect = [None, {"n": 2}]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_proposta", return_value=[item]), \
                patch.object(sys, "argv", ["x", "--verify"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("Arroz Tio Joao 5kg: não existe", texto)
        self.assertIn("pedidos ainda abertos: 2", texto)


class ProvisionOwnerTests(unittest.TestCase):
    """A conta so nasce sobre a identidade confirmada; errar cancela inteiro."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_provision_owner", "provision_owner.py")
        cls.uid = "22222222-2222-2222-2222-222222222222"
        cls.email = "dono@exemplo.com"

    def _auth(self):
        auth = MagicMock()
        auth.hash_password.return_value = "hash-novo"
        auth.verify_access_token.return_value = self.uid
        return auth

    def test_change_owner_recusa_autocommit_e_identidade_invalida(self):
        conn, _ = conn_falsa(autocommit=True)
        with self.assertRaises(ValueError) as erro:
            self.mod.change_owner(conn, self.uid, self.email, "senha", self._auth(),
                                  expected_email=self.email)
        self.assertIn("transacao", str(erro.exception))

        conn, _ = conn_falsa()
        with self.assertRaises(ValueError):
            self.mod.change_owner(conn, "nao-e-uuid", self.email, "senha", self._auth(),
                                  expected_email=self.email)
        for invalido in ("sem-arroba", "a@b", "a b@c.d", ""):
            with self.subTest(email=invalido):
                with self.assertRaises(ValueError) as erro:
                    self.mod.change_owner(conn, self.uid, invalido, "senha", self._auth(),
                                          expected_email=self.email)
                self.assertIn("E-mail invalido", str(erro.exception))

    def test_change_owner_recusa_identidade_que_mudou(self):
        for resposta in (None, ("outro@exemplo.com",)):
            with self.subTest(resposta=resposta):
                conn, cur = conn_falsa()
                cur.fetchone.return_value = resposta
                with self.assertRaises(ValueError) as erro:
                    self.mod.change_owner(conn, self.uid, self.email, "senha", self._auth(),
                                          expected_email=self.email)
                self.assertIn("Identidade mudou", str(erro.exception))
                self.assertIn("FOR UPDATE", sqls(cur)[0])

    def test_change_owner_nunca_sobrescreve_credencial_nem_email_em_uso(self):
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [(self.email,), (1,)]
        with self.assertRaises(ValueError) as erro:
            self.mod.change_owner(conn, self.uid, self.email, "senha", self._auth(),
                                  expected_email=self.email)
        self.assertIn("ja possui credencial", str(erro.exception))

        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [(self.email,), None, (1,)]
        with self.assertRaises(ValueError) as erro:
            self.mod.change_owner(conn, self.uid, self.email, "senha", self._auth(),
                                  expected_email=self.email)
        self.assertIn("E-mail ja utilizado", str(erro.exception))
        self.assertTrue(any("lower(email)=lower(%s)" in s for s in sqls(cur)))

    def test_change_owner_exige_update_de_uma_linha_e_historico_intacto(self):
        # rowcount 0 no UPDATE: nada foi atualizado, mas a credencial iria.
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [(self.email,), None, None, (15, "md5")]
        type(cur).rowcount = PropertyMock(return_value=0)
        with self.assertRaises(ValueError) as erro:
            self.mod.change_owner(conn, self.uid, self.email, "senha", self._auth(),
                                  expected_email=self.email)
        self.assertIn("nao afetou exatamente o usuario", str(erro.exception))

        # Historico mudou entre a leitura e a escrita: nem a credencial fica.
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [(self.email,), None, None, (15, "md5-antes"), (14, "md5-depois")]
        type(cur).rowcount = PropertyMock(return_value=1)
        with self.assertRaises(ValueError) as erro:
            self.mod.change_owner(conn, self.uid, self.email, "senha", self._auth(),
                                  expected_email=self.email)
        self.assertIn("Falha na preservacao do historico", str(erro.exception))

    def test_change_owner_grava_hash_e_confirma_email(self):
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [(self.email,), None, None, (15, "md5"), (15, "md5")]
        type(cur).rowcount = PropertyMock(return_value=1)
        auth = self._auth()
        resultado = self.mod.change_owner(conn, self.uid, self.email, "senha-nova", auth,
                                          expected_email=self.email)
        self.assertEqual(resultado, {"notes_preserved": 15, "credential_created": True})
        auth.hash_password.assert_called_once_with("senha-nova")
        update = [c for c in cur.execute.call_args_list if str(c.args[0]).startswith("UPDATE users")][0]
        self.assertIn("coalesce(email_verified_at, now())", update.args[0])
        insert = [c for c in cur.execute.call_args_list if "INSERT INTO user_credentials" in str(c.args[0])][0]
        self.assertEqual(insert.args[1], (self.uid, "hash-novo"))

    def test_note_state_sem_linha_e_erro(self):
        conn, cur = conn_falsa()
        cur.fetchone.return_value = None
        with self.assertRaises(RuntimeError):
            self.mod.note_state(conn, self.uid)

    def test_admin_env_candidate_preserva_o_resto_e_fecha_em_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            outro = "11111111-1111-1111-1111-111111111111"
            env.write_text(f'DB_NAME="home_shopper"\nCATALOG_ADMIN_USER_IDS="{outro}"\n', encoding="utf-8")
            candidato = self.mod.admin_env_candidate(env, Path(tmp), self.uid)
            self.addCleanup(lambda: candidato.exists() and candidato.unlink())
            texto = candidato.read_text(encoding="utf-8")
            self.assertIn("home_shopper", texto)
            self.assertIn(outro, texto)
            self.assertIn(self.uid, texto)
            self.assertEqual(stat.S_IMODE(candidato.stat().st_mode), 0o600)
            # O original nao foi tocado.
            self.assertNotIn(self.uid, env.read_text(encoding="utf-8"))

    def test_admin_env_candidate_nao_duplica_id_existente(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text(f'CATALOG_ADMIN_USER_IDS="{self.uid}"\n', encoding="utf-8")
            candidato = self.mod.admin_env_candidate(env, Path(tmp), self.uid)
            self.addCleanup(lambda: candidato.exists() and candidato.unlink())
            from dotenv import dotenv_values
            ids = dotenv_values(candidato)["CATALOG_ADMIN_USER_IDS"].split(",")
            self.assertEqual(ids, [self.uid])

    def test_admin_env_candidate_recusa_id_invalido_na_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("CATALOG_ADMIN_USER_IDS=lixo\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.mod.admin_env_candidate(env, Path(tmp), self.uid)

    def test_confirmed_input_repete_ate_dois_valores_iguais(self):
        with patch.object(self.mod.getpass, "getpass",
                          side_effect=["", "x", "senha", "senha"]) as getpass, \
                redirect_stdout(io.StringIO()) as buffer:
            self.assertEqual(self.mod.confirmed_input("Senha"), "senha")
        self.assertEqual(getpass.call_count, 4)
        self.assertIn("Valores vazios ou diferentes", buffer.getvalue())

    def test_request_monta_o_pedido_e_traduz_http_error(self):
        import urllib.error

        resposta = MagicMock()
        resposta.status = 200
        resposta.read.return_value = b'{"access_token": "t"}'
        resposta.__enter__.return_value = resposta
        resposta.__exit__.return_value = False
        with patch.object(self.mod.urllib.request, "urlopen", return_value=resposta) as abrir:
            status, corpo = self.mod.request("/login", body={"email": "a"}, token="tok")
        self.assertEqual((status, corpo), (200, {"access_token": "t"}))
        pedido = abrir.call_args.args[0]
        self.assertEqual(pedido.full_url, "http://127.0.0.1:8000/login")
        self.assertEqual(pedido.get_header("Authorization"), "Bearer tok")

        erro = urllib.error.HTTPError("u", 422, "x", {}, io.BytesIO(b'{"detail": "x"}'))
        with patch.object(self.mod.urllib.request, "urlopen", side_effect=erro):
            self.assertEqual(self.mod.request("/products", body={}), (422, {"detail": "x"}))

    # --- main: o encanamento de guardas -----------------------------------

    def _cenario(self, *, database="home_shopper", modo=0o600, hostname=None, os_user="hermes",
                 uid_proc=1000):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        raiz = Path(tmp.name)
        repo = raiz / "repo"
        estado = raiz / "estado"
        repo.mkdir()
        estado.mkdir()
        env = repo / ".env"
        env.write_text('DB_NAME="home_shopper"\nCATALOG_ADMIN_USER_IDS=""\n', encoding="utf-8")
        os.chmod(env, modo)
        cfg = {"repo": str(repo), "state_dir": str(estado), "hostname": hostname or "host-teste",
               "os_user": os_user, "database": database, "owner_id": self.uid,
               "expected_email": self.email, "expected_notes": 15}
        config = raiz / "provision.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        return SimpleNamespace(raiz=raiz, repo=repo, estado=estado, env=env, config=config)

    def _rodar_main(self, cenario, *, connect, auth=None, request=None,
                    subprocess_rc=0, entradas=None, patch_extra=None):
        auth = auth or self._auth()
        pedidos = request or []
        contexto = [
            patch.object(self.mod.socket, "gethostname", return_value="host-teste"),
            patch.object(self.mod.pwd, "getpwuid",
                         return_value=SimpleNamespace(pw_name="hermes")),
            patch.object(self.mod.os, "getuid", return_value=1000),
            patch.object(self.mod.os, "umask", return_value=None),
            patch.object(self.mod.warnings, "simplefilter", return_value=None),
            patch.object(self.mod, "load_dotenv", return_value=None),
            patch.object(self.mod.sys, "stdin", SimpleNamespace(isatty=lambda: True)),
            patch.object(self.mod.sys, "stderr", SimpleNamespace(isatty=lambda: True)),
            patch.object(self.mod.psycopg2, "connect", side_effect=connect),
            patch.object(self.mod, "confirmed_input", side_effect=entradas or [self.email, "senha"]),
            patch.object(self.mod.subprocess, "run",
                         return_value=SimpleNamespace(returncode=subprocess_rc)),
            patch("importlib.import_module", return_value=auth),
            patch.object(self.mod, "request", side_effect=pedidos),
            patch.object(self.mod.time, "sleep", return_value=None),
            patch.dict(os.environ, {"DB_NAME": "home_shopper", "DB_USER": "home_shopper",
                                    "DB_PASSWORD": "x"}, clear=False),
            patch.object(sys, "argv", ["provision_owner.py", "--config", str(cenario.config)]),
        ]
        for extra in (patch_extra or []):
            contexto.append(extra)
        for ctx in contexto:
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_main_recusa_terminal_nao_interativo(self):
        cenario = self._cenario()
        with patch.object(self.mod.sys, "stdin", SimpleNamespace(isatty=lambda: False)), \
                patch.object(sys, "argv", ["x", "--config", str(cenario.config)]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 2)
        self.assertIn("RECUSADO: execute diretamente no terminal interativo", texto)

    def test_main_recusa_host_usuario_env_e_database_diferentes(self):
        casos = [("host", self._cenario(hostname="outro-host")),
                 ("host", self._cenario(os_user="root")),
                 ("host", self._cenario(modo=0o644)),
                 ("host", self._cenario(database="outro_banco"))]
        for _, cenario in casos:
            with self.subTest(cenario=str(cenario.config)):
                with patch.object(self.mod.socket, "gethostname", return_value="host-teste"), \
                        patch.object(self.mod.pwd, "getpwuid",
                                     return_value=SimpleNamespace(pw_name="hermes")), \
                        patch.object(self.mod.os, "getuid", return_value=1000), \
                        patch.object(self.mod.os, "umask", return_value=None), \
                        patch.object(self.mod, "load_dotenv", return_value=None), \
                        patch.object(self.mod.sys, "stdin", SimpleNamespace(isatty=lambda: True)), \
                        patch.object(self.mod.sys, "stderr", SimpleNamespace(isatty=lambda: True)), \
                        patch.dict(os.environ, {"DB_NAME": "home_shopper"}, clear=False), \
                        patch.object(sys, "argv", ["x", "--config", str(cenario.config)]), \
                        patch("importlib.import_module", return_value=self._auth()):
                    texto, rc = saida(self.mod.main)
                self.assertEqual(rc, 2, texto)
                self.assertIn("RECUSADO", texto)

    def test_main_cancelado_nao_instala_env_nem_commita(self):
        cenario = self._cenario()
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [("home_shopper",), (self.email,), (0,), (15, "md5")]
        antes = cenario.env.read_bytes()
        self._rodar_main(cenario, connect=[conn], entradas=[KeyboardInterrupt()])
        texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 3, texto)
        self.assertIn("OPERACAO_CANCELADA", texto)
        self.assertEqual(cenario.env.read_bytes(), antes)   # .env intacto
        conn.commit.assert_not_called()
        conn.rollback.assert_called()
        self.assertFalse((cenario.estado / "owner-provision-result.json").exists())

    def test_main_completa_e_deixa_o_resultado_do_estagio_final(self):
        cenario = self._cenario()
        conn, cur = conn_falsa()
        type(cur).rowcount = PropertyMock(return_value=1)
        cur.fetchone.side_effect = [
            ("home_shopper",), (self.email,), (0,), (15, "md5"),      # guardas
            (self.email,), None, None, (15, "md5"), (15, "md5"),       # change_owner
        ]
        pedidos = [(200, {"access_token": "t"}), (200, [{"id": self.uid}]),
                   (422, {"detail": "x"}), (200, {"data": [{"user_id": self.uid}]})]
        self._rodar_main(cenario, connect=[conn], request=pedidos,
                         entradas=[self.email, "S3nh4-secreta"])
        texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0, texto)
        self.assertIn("CONTA_CONFIGURADA", texto)
        self.assertIn("ADMIN_OK", texto)
        self.assertNotIn("S3nh4-secreta", texto)
        self.assertNotIn("access_token", texto)
        resultado = json.loads((cenario.estado / "owner-provision-result.json").read_text())
        self.assertEqual(resultado["stage"], "complete")
        self.assertEqual(resultado["notes_preserved"], 15)
        self.assertTrue(resultado["admin_permission_confirmed"])
        self.assertTrue(resultado["history_access_confirmed"])
        conn.commit.assert_called_once()
        # O `.env` recebeu o id na allowlist.
        self.assertIn(self.uid, cenario.env.read_text(encoding="utf-8"))

    def test_main_falha_depois_do_commit_nao_manda_repetir(self):
        cenario = self._cenario()
        conn, cur = conn_falsa()
        type(cur).rowcount = PropertyMock(return_value=1)
        cur.fetchone.side_effect = [
            ("home_shopper",), (self.email,), (0,), (15, "md5"),
            (self.email,), None, None, (15, "md5"), (15, "md5"),
        ]
        self._rodar_main(cenario, connect=[conn], subprocess_rc=1)
        texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 3, texto)
        self.assertIn("ESTADO_PENDENTE", texto)
        self.assertIn("Nao repita", texto)
        resultado = json.loads((cenario.estado / "owner-provision-result.json").read_text())
        self.assertEqual(resultado["stage"], "account_created_admin_restart_pending")

    def test_main_recusa_email_de_exemplo_antes_de_copiar_o_env(self):
        cenario = self._cenario()
        conn, cur = conn_falsa()
        cur.fetchone.side_effect = [("home_shopper",), (self.email,), (0,), (15, "md5")]
        self._rodar_main(cenario, connect=[conn], entradas=["dono@example.com", "senha"])
        texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 3, texto)
        self.assertIn("OPERACAO_CANCELADA", texto)
        self.assertFalse(list(cenario.estado.glob("env-before-provision-*")))


if __name__ == "__main__":
    unittest.main()

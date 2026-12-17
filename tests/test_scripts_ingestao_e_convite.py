#!/usr/bin/env python3
"""Os tres scripts de ingestao/administracao que nenhum teste executava.

`ferramentas/medir_cobertura_scripts.py` (2026-12-12) deixou sete scripts em
zero. Estes tres sao os do caminho de entrada de dado:

* `aprender_descricoes` -- grava em `presentation_sources` o que a revisao ja
  decidiu, para a proxima nota do mesmo mercado casar sozinha. Se ele errar, o
  matcher aprende o mapeamento errado em silencio;
* `criar_convite` -- o unico caminho pelo qual nasce conta (cadastro fechado).
  O codigo aparece **uma vez**; o banco guarda so o SHA-256;
* `ingest_pdf` -- PDF da SEFAZ ate `staging_receipts`/`staging_lines`, com o
  parser isolado e a recusa de nota que nao fecha.

Sem banco, sem rede e sem PDF real: `psycopg2.connect`, `connect_database` e
`parse_nfce_pdf` sao substituidos. O que se pina e a decisao de cada script.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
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


# UUIDs sinteticos: so a forma importa (`configured_catalog_admin_ids` valida).
ADMIN_A = "00000000-0000-4000-8000-00000000000a"
ADMIN_B = "00000000-0000-4000-8000-00000000000b"
ENV_ADMIN = {"CATALOG_ADMIN_USER_IDS": f"{ADMIN_B}, {ADMIN_A}"}


def conn_falsa():
    """Conexao com cursor que serve de `with conn.cursor() as cur`."""
    conn = MagicMock()
    cur = MagicMock()
    conn.cursor.return_value.__enter__.return_value = cur
    conn.cursor.return_value.__exit__.return_value = False
    return conn, cur


def saida(funcao, *args, **kwargs) -> tuple[str, object]:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        resultado = funcao(*args, **kwargs)
    return buffer.getvalue(), resultado


class AprenderDescricoesTests(unittest.TestCase):
    """`coletar` decide o que vira memoria, o que e conflito e o que e ruido."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_aprender_descricoes", "aprender_descricoes.py")

    @staticmethod
    def linha(descricao: str, store: str = "s1", pres: str = "p1") -> dict:
        return {"description_raw": descricao, "sale_unit": "UN", "store_id": store,
                "presentation_id": pres}

    def test_deduplica_por_loja_e_frase_normalizada(self):
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [
            # Duas grafias da mesma frase na mesma loja: uma entrada so.
            [self.linha("ARROZ TIO JOAO 5KG", "s1", "p1"),
             self.linha("arroz tio joao 5kg", "s1", "p2"),
             # Mesma frase em outra loja e outra chave: entra.
             self.linha("ARROZ TIO JOAO 5KG", "s2", "p3")],
            [],            # s1: ainda nao mapeado
            [{"presentation_id": "p3"}],  # s2: ja mapeado para a mesma apresentacao
        ]
        novos, conflitos = self.mod.coletar(conn, [ADMIN_A])
        self.assertEqual(len(novos), 1)
        self.assertEqual(novos[0]["store_id"], "s1")
        self.assertEqual(novos[0]["busca"], self.mod.normalize_text("ARROZ TIO JOAO 5KG"))
        self.assertEqual(conflitos, [])
        # Uma consulta de mapeamento por chave distinta -- nao por linha.
        self.assertEqual(cur.execute.call_count, 3)

    def test_mapeamento_para_outra_apresentacao_e_conflito_e_nao_sobrescreve(self):
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[self.linha("CAFE PILAO", "s1", "p9")],
                                    [{"presentation_id": "p1"}]]
        novos, conflitos = self.mod.coletar(conn, [ADMIN_A])
        self.assertEqual(novos, [])
        self.assertEqual(len(conflitos), 1)
        self.assertEqual(conflitos[0]["presentation_id"], "p9")
        # Conflito nao gera INSERT: o matcher trata como ambiguo e a pessoa decide.
        self.assertFalse(any("INSERT" in str(c.args[0]) for c in cur.execute.call_args_list))

    def test_frase_que_normaliza_para_vazio_e_ignorada(self):
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[self.linha("   ", "s1", "p1"), self.linha("\t", "s1", "p2")]]
        novos, conflitos = self.mod.coletar(conn, [ADMIN_A])
        self.assertEqual((novos, conflitos), ([], []))
        self.assertEqual(cur.execute.call_count, 1)

    def test_aplicar_grava_como_manual_e_soma_rowcount(self):
        conn, cur = conn_falsa()
        type(cur).rowcount = PropertyMock(side_effect=[1, 0])
        novos = [{"presentation_id": "p1", "store_id": "s1", "sale_unit": "UN",
                  "description_raw": "ARROZ", "busca": "arroz"},
                 {"presentation_id": "p2", "store_id": "s1", "sale_unit": "KG",
                  "description_raw": "FEIJAO", "busca": "feijao"}]
        gravados = self.mod.aplicar(conn, novos)
        self.assertEqual(gravados, 1)
        sql, params = cur.execute.call_args_list[0].args
        self.assertIn("'MANUAL'", sql)
        self.assertIn("TRUE", sql)
        self.assertIn("uk_presentation_sources_store_key", sql)
        self.assertIn("DO NOTHING", sql)
        self.assertEqual(params, ("p1", "s1", "UN", "ARROZ", "arroz"))

    def test_dry_run_conta_e_nao_grava(self):
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[self.linha("ARROZ")], []]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.dict("os.environ", ENV_ADMIN), \
                patch.object(sys, "argv", ["aprender_descricoes.py", "--dry-run"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertIn("mapeamentos novos: 1", texto)
        self.assertIn("(dry-run: nada escrito)", texto)
        self.assertFalse(any("INSERT" in str(c.args[0]) for c in cur.execute.call_args_list))
        conn.close.assert_called_once()

    def test_apply_grava_e_imprime_o_total(self):
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[self.linha("ARROZ")], []]
        type(cur).rowcount = PropertyMock(return_value=1)
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.dict("os.environ", ENV_ADMIN), \
                patch.object(sys, "argv", ["aprender_descricoes.py", "--apply"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertIn("gravados: 1", texto)

    def test_verify_reprova_quando_falta_mapeamento(self):
        for resposta, esperado, marcador in (([None], 1, "RESULT: FAIL"),
                                             ([(1,)], 0, "RESULT: PASS")):
            with self.subTest(marcador=marcador):
                conn, cur = conn_falsa()
                # `--verify` só lê: a única varredura é a das linhas confirmadas.
                cur.fetchall.side_effect = [[self.linha("ARROZ")]]
                cur.fetchone.side_effect = resposta
                with patch.object(self.mod, "conectar", return_value=conn), \
                        patch.dict("os.environ", ENV_ADMIN), \
                        patch.object(self.mod, "coletar", side_effect=AssertionError(
                            "verify nao paga a varredura de coletar")), \
                        patch.object(sys, "argv", ["aprender_descricoes.py", "--verify"]):
                    texto, rc = saida(self.mod.main)
                self.assertEqual(rc, esperado)
                self.assertIn(marcador, texto)

    def test_verify_compara_com_a_normalizacao_do_python(self):
        # A verificacao tem de usar `normalize_text`, o mesmo do matcher: um
        # regex de SQL em acento faria o verificador mentir sobre a memoria.
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[self.linha("AÇÚCAR UNIÃO")]]
        cur.fetchone.side_effect = [(1,)]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.dict("os.environ", ENV_ADMIN), \
                patch.object(sys, "argv", ["aprender_descricoes.py", "--verify"]):
            saida(self.mod.main)
        params = cur.execute.call_args_list[-1].args[1]
        self.assertEqual(params[1], self.mod.normalize_text("AÇÚCAR UNIÃO"))

    # --- so confirmacao de admin do catalogo vira memoria global ------------
    def test_coletar_filtra_pelos_ids_admin_no_sql_e_nos_parametros(self):
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[]]
        self.mod.coletar(conn, [ADMIN_A, ADMIN_B])
        sql, params = cur.execute.call_args_list[0].args
        self.assertIn("sr.user_id = ANY(%s::uuid[])", sql)
        self.assertEqual(params, ([ADMIN_A, ADMIN_B],))

    def test_coletar_sem_admin_recusa_antes_de_consultar(self):
        conn, cur = conn_falsa()
        with self.assertRaises(self.mod.ConfiguracaoAdminInvalida):
            self.mod.coletar(conn, [])
        cur.execute.assert_not_called()

    def test_main_passa_os_admins_configurados_para_coleta_e_verify(self):
        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[self.linha("ARROZ")], []]
        type(cur).rowcount = PropertyMock(return_value=1)
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.dict("os.environ", ENV_ADMIN), \
                patch.object(sys, "argv", ["aprender_descricoes.py", "--apply"]):
            saida(self.mod.main)
        sql, params = cur.execute.call_args_list[0].args
        self.assertIn("sr.user_id = ANY(%s::uuid[])", sql)
        self.assertEqual(params, (sorted([ADMIN_A, ADMIN_B]),))

        conn, cur = conn_falsa()
        cur.fetchall.side_effect = [[]]
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.dict("os.environ", ENV_ADMIN), \
                patch.object(sys, "argv", ["aprender_descricoes.py", "--verify"]):
            saida(self.mod.main)
        sql, params = cur.execute.call_args_list[0].args
        self.assertIn("sr.user_id = ANY(%s::uuid[])", sql)
        self.assertEqual(params, (sorted([ADMIN_A, ADMIN_B]),))

    def test_config_admin_vazia_ou_invalida_recusa_nos_tres_modos(self):
        for valor in ("", "   ", "nao-e-uuid"):
            for modo in ("--dry-run", "--apply", "--verify"):
                with self.subTest(config=valor, modo=modo):
                    erro = io.StringIO()
                    with patch.object(self.mod, "conectar") as conectar, \
                            patch.object(self.mod, "coletar") as coletar, \
                            patch.object(self.mod, "aplicar") as aplicar, \
                            patch.dict("os.environ", {"CATALOG_ADMIN_USER_IDS": valor}), \
                            patch.object(sys, "argv", ["aprender_descricoes.py", modo]), \
                            redirect_stderr(erro):
                        texto, rc = saida(self.mod.main)
                    self.assertNotEqual(rc, 0)
                    self.assertIn("FALHA: CATALOG_ADMIN_USER_IDS", erro.getvalue())
                    conectar.assert_not_called()
                    coletar.assert_not_called()
                    aplicar.assert_not_called()
                    self.assertNotIn("gravados", texto)


class CriarConviteTests(unittest.TestCase):
    """O convite nasce com o hash; o codigo existe so no stdout, uma vez."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_criar_convite", "criar_convite.py")

    def test_fingerprint_e_sha256_do_codigo_sem_espaco(self):
        esperado = hashlib.sha256(b"abc123").hexdigest()
        self.assertEqual(self.mod._fingerprint(" abc123 "), esperado)

    def test_create_imprime_o_link_uma_vez_e_guarda_so_o_hash(self):
        conn, cur = conn_falsa()
        cur.fetchone.return_value = {"status": "created", "invite_id": 7}
        with patch.object(self.mod.secrets, "token_urlsafe", return_value="CODIGOSECRETO"), \
                patch.object(self.mod, "app_url", return_value="https://app.exemplo"), \
                redirect_stdout(io.StringIO()) as buffer:
            rc = self.mod._create(conn, email="Esposa@Exemplo.com", note="esposa", days=7)
        texto = buffer.getvalue()
        self.assertEqual(rc, 0)
        sql, params = cur.execute.call_args.args
        self.assertIn("app.create_registration_invite", sql)
        self.assertEqual(params[0], hashlib.sha256(b"CODIGOSECRETO").hexdigest())
        self.assertNotIn("CODIGOSECRETO", params)          # so o hash vai ao banco
        self.assertEqual(params[1], "Esposa@Exemplo.com")  # o e-mail fica como veio
        self.assertEqual(params[3], "7 days")
        self.assertIn("https://app.exemplo/auth/register/?convite=CODIGOSECRETO", texto)
        self.assertIn("aparece só desta vez", texto)
        conn.commit.assert_called_once()

    def test_create_recusado_nao_imprime_link(self):
        conn, cur = conn_falsa()
        cur.fetchone.return_value = {"status": "conflict", "invite_id": None}
        with patch.object(self.mod.secrets, "token_urlsafe", return_value="CODIGOSECRETO"), \
                redirect_stdout(io.StringIO()) as buffer:
            rc = self.mod._create(conn, email=None, note=None, days=7)
        self.assertEqual(rc, 1)
        self.assertIn("convite não criado: conflict", buffer.getvalue())
        self.assertNotIn("CODIGOSECRETO", buffer.getvalue())

    def test_list_vazio_e_lista_nao_vazia(self):
        conn, cur = conn_falsa()
        cur.fetchall.return_value = []
        self.assertEqual(self.mod._list(conn), 0)

        vencido = {"id": 3, "email": "(qualquer)", "note": None,
                   "expires_at": __import__("datetime").datetime(2026, 12, 1, 10, 0),
                   "estado": "vencido"}
        cur.fetchall.return_value = [vencido]
        texto, rc = saida(self.mod._list, conn)
        self.assertEqual(rc, 0)
        self.assertIn("vencido", texto)
        self.assertIn("expira 01/12/2026 10:00", texto)

    def test_revoke_traduz_o_status(self):
        for status, esperado in (("revoked", 0), ("not_found", 1)):
            with self.subTest(status=status):
                conn, cur = conn_falsa()
                cur.fetchone.return_value = {"status": status}
                texto, rc = saida(self.mod._revoke, conn, "CODIGO")
                self.assertEqual(rc, esperado)
                self.assertIn(status, texto)
                self.assertEqual(cur.execute.call_args.args[1],
                                 (hashlib.sha256(b"CODIGO").hexdigest(),))

    def test_validade_fora_da_faixa_nao_abre_conexao(self):
        for dias in (0, 91):
            with self.subTest(dias=dias):
                with patch.object(self.mod, "connect_database") as conectar, \
                        patch.object(sys, "argv", ["criar_convite.py", "--days", str(dias)]), \
                        redirect_stdout(io.StringIO()):
                    self.assertEqual(self.mod.main(), 1)
                conectar.assert_not_called()

    def test_default_e_sete_dias_e_fecha_a_conexao(self):
        conn, cur = conn_falsa()
        cur.fetchone.return_value = {"status": "created", "invite_id": 1}
        with patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod.secrets, "token_urlsafe", return_value="X"), \
                patch.object(self.mod, "app_url", return_value="http://local"), \
                patch.object(sys, "argv", ["criar_convite.py", "--note", "review"]), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(self.mod.main(), 0)
        self.assertEqual(cur.execute.call_args.args[1][3], "7 days")
        conn.close.assert_called_once()


class IngestPdfTests(unittest.TestCase):
    """PDF ate staging: recusa antes de escrever e nao grava no titular errado."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_ingest_pdf", "ingest_pdf.py")

    def test_arquivo_inexistente_para_antes_de_ler(self, ):
        with patch.object(self.mod, "parse_nfce_pdf") as parser, \
                patch.object(sys, "argv", ["ingest_pdf.py", "/nao/existe.pdf"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("arquivo não encontrado", texto)
        parser.assert_not_called()

    def test_pdf_recusado_pelo_parser_vira_mensagem_e_rc_1(self):
        with patch.object(self.mod, "parse_nfce_pdf",
                          side_effect=self.mod.NfcePdfError("soma das linhas não fecha")), \
                patch.object(sys, "argv", ["ingest_pdf.py", str(__file__)]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 1)
        self.assertIn("soma das linhas não fecha", texto)

    def test_dry_run_mostra_conferencia_e_nao_abre_conexao(self):
        parsed = SimpleNamespace(
            payload={"store_name": "LOJA", "store_cnpj": "99999999999999",
                     "issued_at": "2026-11-05", "items": [1, 2], "total_gross": "21.00",
                     "discount_total": "0.00", "amount_paid": "21.00", "source_ref": "chave"},
            checks=["soma confere"], warnings=["desconto zero"])
        with patch.object(self.mod, "parse_nfce_pdf", return_value=parsed), \
                patch.object(self.mod, "connect_database") as conectar, \
                patch.object(sys, "argv", ["ingest_pdf.py", str(__file__), "--dry-run"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertIn("2 itens", texto)
        self.assertIn("soma confere", texto)
        self.assertIn("desconto zero", texto)
        self.assertIn("[dry-run] nada foi gravado", texto)
        conectar.assert_not_called()

    def test_titular_unico_ou_erro_explicito(self):
        conn, cur = conn_falsa()
        cur.fetchall.return_value = [("u1",)]
        self.assertEqual(self.mod._single_owner(conn), "u1")

        for donos in ([], [("u1",), ("u2",)]):
            with self.subTest(donos=len(donos)):
                cur.fetchall.return_value = donos
                with self.assertRaises(SystemExit) as erro:
                    self.mod._single_owner(conn)
                self.assertIn("informe --user-id", str(erro.exception))

    def test_gravacao_usa_o_titular_explicito_e_imprime_as_contagens(self):
        conn, cur = conn_falsa()
        parsed = SimpleNamespace(
            payload={"store_name": "LOJA", "store_cnpj": "99999999999999",
                     "issued_at": "2026-11-05", "items": [{"a": 1}], "total_gross": "10.00",
                     "discount_total": "0.00", "amount_paid": "10.00", "source_ref": "chave"},
            checks=[], warnings=[])
        with patch.object(self.mod, "parse_nfce_pdf", return_value=parsed), \
                patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod, "parse_note", return_value={"items": [{"a": 1}]}), \
                patch.object(self.mod, "preserve_source_durable", return_value="/preservado/x.pdf"), \
                patch.object(self.mod, "insert_staging_receipt", return_value="r-1") as receipt, \
                patch.object(self.mod, "insert_staging_lines",
                             return_value={"BARCODE": 1, "DESCRIPTION": 0, "ALIAS": 2, "NONE": 0}) as linhas, \
                patch.object(sys, "argv", ["ingest_pdf.py", str(__file__), "--user-id", "u9"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertEqual(receipt.call_args.kwargs["user_id"], "u9")
        self.assertEqual(receipt.call_args.kwargs["source"], "SEFAZ")
        self.assertEqual(receipt.call_args.kwargs["file_path"], "/preservado/x.pdf")
        linhas.assert_called_once_with(conn, "r-1", [{"a": 1}])
        self.assertIn("staging r-1", texto)
        self.assertIn("alias 2", texto)
        conn.close.assert_called_once()

    def test_uma_nota_recusada_nao_derruba_a_seguinte(self):
        conn, cur = conn_falsa()
        parsed = SimpleNamespace(
            payload={"store_name": "LOJA", "store_cnpj": "9", "issued_at": "2026-11-05",
                     "items": [{"a": 1}], "total_gross": "1.00", "discount_total": "0.00",
                     "amount_paid": "1.00", "source_ref": "k"},
            checks=[], warnings=[])
        arquivos = [__file__, str(ROOT / "scripts" / "ingest_pdf.py")]
        with patch.object(self.mod, "parse_nfce_pdf", return_value=parsed), \
                patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod, "parse_note", side_effect=[{"items": []}, {"items": []}]), \
                patch.object(self.mod, "preserve_source_durable", return_value="/x.pdf"), \
                patch.object(self.mod, "insert_staging_receipt", return_value="r-1"), \
                patch.object(self.mod, "insert_staging_lines",
                             side_effect=[ValueError("total diverge"), {"BARCODE": 1}]), \
                patch.object(sys, "argv", ["ingest_pdf.py", *arquivos, "--user-id", "u9"]):
            texto, rc = saida(self.mod.main)
        self.assertEqual(rc, 0)
        self.assertIn("total diverge", texto)
        conn.rollback.assert_called_once()
        self.assertIn("barcode 1", texto)

    def test_origem_invalida_e_recusada_pelo_argparse(self):
        with patch.object(sys, "argv", ["ingest_pdf.py", __file__, "--source", "WHATSAPP"]):
            with self.assertRaises(SystemExit) as erro:
                saida(self.mod.main)
        self.assertEqual(erro.exception.code, 2)


if __name__ == "__main__":
    unittest.main()

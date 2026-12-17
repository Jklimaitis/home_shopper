"""Fluxos restantes: relatorio, expurgo, carga de notas, guard e provision.

Segunda passada da cobertura de scripts operacionais (2026-12-17). O que fica
pinado:

* `relatorio_fila_revisao` -- conexao readonly pelo ambiente/DSN, tolerancia a
  Decimal invalido, candidato sem descricao, o resumo em texto e a gravacao de
  JSON/CSV pelo `main()`.
* `purge_coupon_image` -- modo art. 18, VI (fila normalizada em 4 campos),
  recusas (fora das raizes, diretorio), caminho vazio/arquivo ausente no apply,
  a verificacao depois do expurgo e o exit 2 de erro de ambiente.
* `load_receipts` -- identidade/chave da nota, validacao de CNPJ/data/valor,
  nota vazia pulada, nota com chave (ON CONFLICT), GTIN rejeitado relatado e o
  `main()` com source-dir invalido/vazio/valido.
* `guard_dados_sensiveis` -- leitura do indice com gitlink e conflito, binario
  com extensao conhecida pulado, extensao desconhecida com utf8 invalido reprova,
  e o relatorio de achados (>50) em processo.
* `provision_owner` -- cada guarda do `main()` antes e depois do commit; falha
  depois de instalar o `.env` restaura o backup; login instavel pede verificacao
  em vez de repetir.
* `purge_expired`, `recover_missing_inputs`, `ingest_receipt`, `ingest_pdf`,
  `raise_alerts`, `recomputar_base_price` -- ramos de impressao, psql_json e o
  caminho `__main__`.

Sem banco: conexao, cursor, rodar_sql, psql_json e subprocesso sao substituidos.
Nunca le o `.env` real do projeto.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
import urllib.error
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


class TestRelatorioFilaRevisaoRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_relatorio", "relatorio_fila_revisao.py")

    def _relatorio(self):
        return {
            "gerado_em": "2026-12-17T00:00:00+00:00",
            "totais": {
                "linhas_sem_decisao": 2,
                "decisoes_distintas": 2,
                "por_bucket": {"sem_produto": 2, "pronta_para_confirmar": 0},
                "por_estado": {"PENDING": 2},
                "por_loja": {"Loja A": 2},
                "linhas_com_conta_divergente": 1,
            },
            "linhas": [],
            "decisoes": [
                {"bucket": "sem_produto", "descricao": "LEITE 1L", "ocorrencias": 2,
                 "lojas": ["Loja A"], "linhas": [],
                 "candidatos": [{"product_id": "p", "nome": "Leite", "marca": "Marca",
                                 "unidade_base": "L", "score": 0.81,
                                 "apresentacoes": 1, "conteudo": "1l",
                                 "tem_unidade_da_linha": True}]},
                {"bucket": "sem_produto", "descricao": "CAFE", "ocorrencias": 1,
                 "lojas": [], "linhas": [], "candidatos": []},
            ],
        }

    def test_connect_readonly_verify_full_sem_ca_recusa(self):
        with patch.dict(os.environ, {"DB_SSL_MODE": "verify-full",
                                     "DB_SSL_ROOT_CERT": ""}, clear=False):
            with self.assertRaises(SystemExit) as erro:
                self.mod.connect_readonly()
        self.assertIn("verify-full exige DB_SSL_ROOT_CERT", str(erro.exception))

    def test_connect_readonly_monta_kwargs_com_tls_e_abre_readonly(self):
        conn = MagicMock()
        ambiente = {"DB_SSL_MODE": "verify-ca", "DB_SSL_ROOT_CERT": "/ca.pem",
                    "DB_HOST": "db", "DB_PORT": "6543", "DB_NAME": "hs",
                    "DB_USER": "u", "DB_PASSWORD": "p"}
        with patch.dict(os.environ, ambiente, clear=False), \
                patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar:
            self.assertIs(self.mod.connect_readonly(), conn)
        self.assertEqual(conectar.call_args.kwargs,
                         {"host": "db", "port": 6543, "dbname": "hs", "user": "u",
                          "password": "p", "sslmode": "verify-ca",
                          "sslrootcert": "/ca.pem"})
        conn.set_session.assert_called_once_with(readonly=True)

    def test_connect_readonly_usa_dsn_quando_dado(self):
        conn = MagicMock()
        with patch.object(self.mod.psycopg2, "connect", return_value=conn) as conectar:
            self.assertIs(self.mod.connect_readonly("postgresql://x/y"), conn)
        conectar.assert_called_once_with("postgresql://x/y")
        conn.set_session.assert_called_once_with(readonly=True)

    def test_dec_tolera_valor_invalido(self):
        self.assertIsNone(self.mod._dec("nao-e-numero"))
        self.assertIsNone(self.mod._dec(None))

    def test_candidatos_sem_descricao_nao_consulta_o_banco(self):
        conn = MagicMock()
        self.assertEqual(self.mod.candidatos(conn, "", "UN"), [])
        conn.cursor.assert_not_called()

    def test_resumo_texto_mostra_baldes_estados_lojas_e_candidatos(self):
        texto = self.mod.resumo_texto(self._relatorio())
        self.assertIn("linhas sem decisão: 2 (2 decisões distintas)", texto)
        self.assertIn("contas de linha que não fecham: 1", texto)
        self.assertIn("  2  sem_produto", texto)
        self.assertIn("por estado: PENDING=2", texto)
        self.assertIn("por loja: Loja A=2", texto)
        self.assertIn("sem produto — candidatos (não são veredito):", texto)
        self.assertIn("2x LEITE 1L: Leite / Marca (0.81; unidade ok, 1l)", texto)
        self.assertIn("1x CAFE: nenhum", texto)

    def test_main_grava_json_csv_e_imprime_resumo(self):
        conn = MagicMock()
        relatorio = self._relatorio()
        with tempfile.TemporaryDirectory() as tmp:
            json_path = os.path.join(tmp, "sub", "fila.json")
            csv_path = os.path.join(tmp, "sub", "fila.csv")
            with patch.object(self.mod, "connect_readonly", return_value=conn) as conectar, \
                    patch.object(self.mod, "montar_relatorio", return_value=relatorio) as montar, \
                    redirect_stdout(io.StringIO()) as saida, \
                    redirect_stderr(io.StringIO()) as erro:
                codigo = self.mod.main(["--json", json_path, "--csv", csv_path,
                                        "--limite-candidatos", "2", "--min-score", "0.5"])
            self.assertEqual(codigo, 0)
            self.assertEqual(json.loads(Path(json_path).read_text(encoding="utf-8")),
                             relatorio)
            self.assertTrue(Path(csv_path).is_file())
        conectar.assert_called_once_with(None)
        montar.assert_called_once_with(conn, limite_candidatos=2, min_score=0.5)
        conn.close.assert_called_once()
        self.assertIn("csv: 0 linhas em " + csv_path, erro.getvalue())
        self.assertIn("linhas sem decisão: 2", saida.getvalue())

    def test_arquivo_como_main(self):
        conn = MagicMock()
        cur = conn.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = []
        codigo, texto, _ = rodar_main(
            "relatorio_fila_revisao.py", ["--dsn", "postgresql://x/y"],
            patches=[patch.object(self.mod.psycopg2, "connect", return_value=conn)])
        self.assertEqual(codigo, 0)
        self.assertIn("linhas sem decisão: 0", texto)


class TestPurgeCouponImageRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_purge_coupon", "purge_coupon_image.py")

    def setUp(self):
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_obj.cleanup)
        self.tmp = Path(self.tmp_obj.name)
        self.storage = self.tmp / "storage"
        self.preserve = self.tmp / "preserve"
        self.storage.mkdir()
        self.preserve.mkdir()
        self.uuid = "ef9bea33-9ad5-4870-90d7-b9f1b9023916"
        self.uuid2 = "11111111-2222-4333-8444-555555555555"
        self.ambiente = {"PATH": os.environ.get("PATH", ""),
                         "HOME": str(self.tmp),
                         "HS_INGEST_PRESERVE_DIR": str(self.preserve)}

    def _main(self, argv, rodar):
        with patch.dict(os.environ, self.ambiente, clear=True), \
                patch.object(self.mod.rc, "rodar_sql", side_effect=rodar):
            with redirect_stdout(io.StringIO()) as saida, \
                    redirect_stderr(io.StringIO()) as erro:
                codigo = self.mod.main(["--storage-dir", str(self.storage), *argv])
        return codigo, saida.getvalue(), erro.getvalue()

    def test_dentro_falha_ao_resolver_devolve_false(self):
        class CaminhoRuim:
            def resolve(self):
                raise OSError("sem permissao")

        self.assertFalse(self.mod.dentro(CaminhoRuim(), self.storage))

    def test_sql_expurgo_recusa_record_id_e_motivo_desconhecidos(self):
        with self.assertRaises(self.mod.rc.Erro) as erro:
            self.mod.sql_expurgo("nao-e-uuid", "/x", True, self.mod.MOTIVO_RETENCAO)
        self.assertIn("record_id que nao e UUID", str(erro.exception))
        with self.assertRaises(self.mod.rc.Erro) as erro:
            self.mod.sql_expurgo(self.uuid, "/x", True, "motivo-invalido")
        self.assertIn("motivo de expurgo desconhecido", str(erro.exception))

    def test_main_user_id_invalido_retorna_2(self):
        codigo, _, erro = self._main(["--user-id", "nao-uuid"], lambda *a: "")
        self.assertEqual(codigo, 2)
        self.assertIn("--user-id nao e UUID", erro)

    def test_main_fila_vazia_dry_run_e_apply(self):
        codigo, texto, _ = self._main([], lambda *a: "")
        self.assertEqual(codigo, 0)
        self.assertIn("(vazia)", texto)
        self.assertIn("DRY-RUN -- nada foi alterado.", texto)

        codigo, texto, _ = self._main(["--apply"], lambda *a: "")
        self.assertEqual(codigo, 0)
        self.assertIn("Nada a fazer: a politica ja estava cumprida.", texto)

    def test_main_linha_inesperada_retorna_2(self):
        codigo, _, erro = self._main([], lambda args, sql: "a|b|c")
        self.assertEqual(codigo, 2)
        self.assertIn("linha inesperada de v_retention_due", erro)

    def test_main_user_mode_dry_run_normaliza_a_fila(self):
        alvo = self.preserve / "cupom.json"
        alvo.write_text("{}", encoding="utf-8")
        chamadas = []

        def rodar(args, sql):
            chamadas.append(sql)
            return f"{self.uuid}|{alvo}"

        codigo, texto, _ = self._main(["--user-id", self.uuid], rodar)
        self.assertEqual(codigo, 0)
        self.assertIn("MODO: eliminacao a pedido do titular (art. 18, VI) -- " + self.uuid,
                      texto)
        self.assertIn("FILA (todas as imagens do titular, sem janela)", texto)
        self.assertIn(f"  {self.uuid}  existe   {alvo}", texto)
        self.assertIn("DRY-RUN -- nenhum arquivo apagado, nenhum caminho zerado.", texto)
        self.assertTrue(alvo.exists())
        self.assertTrue(any("WHERE user_id = '" + self.uuid + "'::uuid" in s
                            for s in chamadas))

    def test_main_user_mode_apply_apaga_e_verifica_ok(self):
        alvo = self.preserve / "cupom.json"
        alvo.write_text("{}", encoding="utf-8")
        contagem = {"titular": 0, "sql": []}

        def rodar(args, sql):
            if "WHERE user_id =" in sql:
                contagem["titular"] += 1
                return f"{self.uuid}|{alvo}" if contagem["titular"] == 1 else ""
            contagem["sql"].append(sql)
            return ""

        codigo, texto, _ = self._main(["--user-id", self.uuid, "--apply"], rodar)
        self.assertEqual(codigo, 0)
        self.assertFalse(alvo.exists())
        emitido = "\n".join(contagem["sql"])
        self.assertIn("'lgpd_erasure'", emitido)
        self.assertIn("UPDATE retention_policy SET last_purged_at = now()", emitido)
        self.assertIn("arquivos apagados do disco : 1", texto)
        self.assertIn("VERIFICACAO: o titular nao deve mais ter caminho de imagem", texto)
        self.assertIn("  nenhum caminho de imagem restante -- ok", texto)

    def test_main_user_mode_restante_sem_recusa_reprova(self):
        alvo = self.preserve / "sumiu.json"

        def rodar(args, sql):
            if "WHERE user_id =" in sql:
                return f"{self.uuid}|{alvo}"
            return ""

        codigo, _, erro = self._main(["--user-id", self.uuid, "--apply"], rodar)
        self.assertEqual(codigo, 1)
        self.assertIn("o titular continua com caminho de imagem", erro)

    def test_main_user_mode_restante_com_recusa_avisa(self):
        fora = self.tmp / "fora.json"

        def rodar(args, sql):
            if "WHERE user_id =" in sql:
                return f"{self.uuid}|{fora}"
            return ""

        codigo, texto, erro = self._main(["--user-id", self.uuid, "--apply"], rodar)
        self.assertEqual(codigo, 1)
        self.assertIn("RECUSA", erro)
        self.assertIn("  restam apenas os alvos recusados", texto)

    def test_main_diretorio_e_recusado(self):
        diretorio = self.storage / "subpasta"
        diretorio.mkdir()

        def rodar(args, sql):
            return f"{self.uuid}|{diretorio}|staging_receipts|file_path"

        codigo, texto, erro = self._main([], rodar)
        self.assertEqual(codigo, 1)
        self.assertIn("e um diretorio -- recusado", erro)
        self.assertIn("DRY-RUN -- nenhum arquivo apagado, nenhum caminho zerado.", texto)

    def test_main_apply_vazio_e_ausente_conta_sem_apagar_arquivo(self):
        ausente = self.storage / "nao-existe.json"
        fila = (f"{self.uuid}||staging_receipts|file_path\n"
                f"{self.uuid2}|{ausente}|staging_receipts|file_path")
        leituras = []
        comandos = []

        def rodar(args, sql):
            if "FROM v_retention_due" in sql:
                leituras.append(sql)
                return fila if len(leituras) == 1 else ""
            comandos.append(sql)
            return ""

        codigo, texto, _ = self._main(["--apply"], rodar)
        self.assertEqual(codigo, 0)
        self.assertIn("arquivos apagados do disco : 0", texto)
        self.assertIn("caminhos sem arquivo       : 1", texto)
        self.assertIn("caminhos zerados no banco  : 2", texto)
        emitido = "\n".join(comandos)
        self.assertEqual(emitido.count("'file_existed', false"), 2)
        self.assertIn("'lgpd_retention_purge'", emitido)

    def test_main_apply_fila_restante_reprova(self):
        alvo = self.storage / "cupom.json"
        alvo.write_text("{}", encoding="utf-8")
        linha = f"{self.uuid}|{alvo}|staging_receipts|file_path"

        def rodar(args, sql):
            if "FROM v_retention_due" in sql:
                return linha
            return ""

        codigo, _, erro = self._main(["--apply"], rodar)
        self.assertEqual(codigo, 1)
        self.assertFalse(alvo.exists())
        self.assertIn("a fila continua com alvos vencidos", erro)

    def test_arquivo_como_main(self):
        codigo, _, erro = rodar_main(
            "purge_coupon_image.py", ["--user-id", "nao-uuid"],
            env={"HS_INGEST_PRESERVE_DIR": str(self.preserve)})
        self.assertEqual(codigo, 2)
        self.assertIn("--user-id nao e UUID", erro)


class TestLoadReceiptsRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_load_receipts", "load_receipts.py")

    def _args(self):
        return self.mod.argparse.Namespace(
            user_id="00000000-0000-0000-0000-0000000000aa",
            user_name="Teste", user_email="teste@example.com",
            transaction=True, dry_run=False)

    def _item(self, line_no=1, descricao="ARROZ 5KG", observed_code=None):
        item = {"line_no": line_no, "description_raw": descricao, "sale_unit": "UN",
                "quantity": "1", "unit_price": "10.00", "line_total": "10.00"}
        if observed_code is not None:
            item["observed_code"] = observed_code
        return item

    def _note(self, items=None, **over):
        note = {"_file": "n.json", "issuer_cnpj": "99999999000199",
                "issuer_label": "Loja", "receipt_label": "lbl",
                "purchase_date": "2026-01-02", "amount_paid": "10.00",
                "items": items if items is not None else [self._item()]}
        note.update(over)
        return note

    def test_note_identity_e_note_id_sql_com_chave_de_acesso(self):
        chave = "3" * 43 + "1"
        note = self._note(access_key=chave)
        self.assertEqual(self.mod.note_identity(note), ("access_key", chave))
        sql = self.mod.note_id_sql(note, self._args())
        self.assertIn("access_key = '" + chave + "'", sql)
        self.assertNotIn("AND access_key IS NULL", sql)

    def test_emit_recusa_cnpj_invalido_e_data_ou_valor_ausente(self):
        with self.assertRaises(ValueError) as erro:
            self.mod.emit([self._note(issuer_cnpj="123")], self._args())
        self.assertIn("invalid issuer_cnpj", str(erro.exception))

        note = self._note()
        note.pop("purchase_date")
        with self.assertRaises(ValueError) as erro:
            self.mod.emit([note], self._args())
        self.assertIn("missing date or amount_paid", str(erro.exception))

        note = self._note()
        note.pop("amount_paid")
        with self.assertRaises(ValueError) as erro:
            self.mod.emit([note], self._args())
        self.assertIn("missing date or amount_paid", str(erro.exception))

    def test_emit_nota_com_chave_pula_nota_vazia_e_usa_on_conflict(self):
        chave = "3" * 43 + "1"
        notas = [self._note(access_key=chave),
                 self._note(items=[], receipt_label="vazia")]
        with redirect_stderr(io.StringIO()) as erro:
            sqls = self.mod.emit(notas, self._args())
        sql = "\n".join(sqls)
        self.assertIn("ON CONFLICT (user_id, access_key) WHERE access_key IS NOT NULL "
                      "DO NOTHING", sql)
        self.assertIn("skip duplicate note: " + chave, sql)
        self.assertIn("empty_skipped=1", erro.getvalue())
        self.assertIn("notes=1", erro.getvalue())

    def test_gtin_rejeitado_e_relatado_sem_reparo(self):
        note = self._note(items=[self._item(observed_code="504")])
        with redirect_stderr(io.StringIO()) as erro:
            sqls = self.mod.emit([note], self._args())
        texto = erro.getvalue()
        self.assertNotIn("INSERT INTO presentation_identifiers", "\n".join(sqls))
        self.assertIn("GTIN observed: 0 line(s) accepted -> 0 distinct GTIN", texto)
        self.assertIn("rejected (never repaired): 1 [short_or_malformed=1]", texto)

    def test_main_source_dir_ausente_vazio_e_valido(self):
        with tempfile.TemporaryDirectory() as tmp:
            ausente = Path(tmp) / "nao-existe"
            with patch("sys.argv", ["x", "--source-dir", str(ausente)]), \
                    redirect_stderr(io.StringIO()) as erro:
                self.assertEqual(self.mod.main(), 2)
            self.assertIn("source dir not found", erro.getvalue())

            vazio = Path(tmp) / "vazio"
            vazio.mkdir()
            with patch("sys.argv", ["x", "--source-dir", str(vazio)]), \
                    redirect_stderr(io.StringIO()) as erro:
                self.assertEqual(self.mod.main(), 2)
            self.assertIn("no receipt JSON found", erro.getvalue())

            cheio = Path(tmp) / "cheio"
            cheio.mkdir()
            (cheio / "nota.json").write_text(
                json.dumps([self._note()]), encoding="utf-8")
            with patch("sys.argv", ["x", "--source-dir", str(cheio), "--dry-run"]), \
                    redirect_stdout(io.StringIO()) as saida, \
                    redirect_stderr(io.StringIO()):
                self.assertEqual(self.mod.main(), 0)
            self.assertEqual(saida.getvalue(), "")
            with patch("sys.argv", ["x", "--source-dir", str(cheio)]), \
                    redirect_stdout(io.StringIO()) as saida, \
                    redirect_stderr(io.StringIO()):
                self.assertEqual(self.mod.main(), 0)
            self.assertIn("INSERT INTO products", saida.getvalue())

    def test_arquivo_como_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            codigo, _, erro = rodar_main(
                "load_receipts.py", ["--source-dir", str(Path(tmp) / "nao-existe")])
        self.assertEqual(codigo, 2)
        self.assertIn("source dir not found", erro)


class TestGuardDadosSensiveisRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_guard", "guard_dados_sensiveis.py")

    def setUp(self):
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_obj.cleanup)
        self.repo = Path(self.tmp_obj.name)

    def _snapshot(self, *entradas):
        return b"".join(entradas)

    def _entrada(self, nome, *, mode="100644", oid=b"oid1", stage=0):
        return (mode.encode() + b" " + oid + b" " + str(stage).encode()
                + b"\t" + nome.encode("utf-8") + b"\0")

    def _git_falso(self, snapshot, blobs, staged=()):
        def falso(repo, *args):
            if args[0] == "rev-parse":
                return str(self.repo).encode()
            if args[0] == "ls-files":
                return snapshot
            if args[0] == "diff":
                return b"".join(n.encode("utf-8") + b"\0" for n in staged)
            if args[0] == "cat-file":
                return blobs[args[2]]
            raise AssertionError(args)
        return falso

    def test_indice_git_separa_gitlinks_e_recusa_conflito(self):
        snapshot = self._snapshot(
            self._entrada("sub", mode="160000", oid=b"abc"),
            self._entrada("arquivo.py", oid=b"def"))
        with patch.object(self.mod, "_git", side_effect=self._git_falso(
                snapshot, {}, ())):
            _, arquivos, gitlinks = self.mod.indice_git(self.repo)
        self.assertEqual(arquivos, {"arquivo.py": "def"})
        self.assertEqual(gitlinks, {"sub"})

        conflito = self._snapshot(self._entrada("x.py", stage=1))
        with patch.object(self.mod, "_git", side_effect=self._git_falso(
                conflito, {}, ())):
            with self.assertRaises(ValueError) as erro:
                self.mod.indice_git(self.repo)
        self.assertIn("Indice com conflitos", str(erro.exception))

    def test_main_pula_gitlink_e_binario_conhecido_e_aprova(self):
        snapshot = self._snapshot(
            self._entrada("sub", mode="160000", oid=b"abc"),
            self._entrada("imagem.png", oid=b"def"))
        blobs = {"abc": b"", "def": b"\xff\xfe"}
        with patch.object(self.mod, "_git", side_effect=self._git_falso(
                snapshot, blobs, ("sub", "imagem.png"))), \
                redirect_stdout(io.StringIO()) as saida, \
                redirect_stderr(io.StringIO()) as erro:
            codigo = self.mod.main(["--repo", str(self.repo), "--staged"])
        self.assertEqual(codigo, 0, erro.getvalue())
        self.assertIn("guard: OK -- 0 arquivo(s) do indice verificado(s)", saida.getvalue())

    def test_main_reprova_binario_desconhecido_com_utf8_invalido(self):
        snapshot = self._snapshot(self._entrada("dados.bin", oid=b"x"))
        blobs = {"x": b"\xff\xfe"}
        with patch.object(self.mod, "_git", side_effect=self._git_falso(
                snapshot, blobs, ("dados.bin",))), \
                redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()) as erro:
            codigo = self.mod.main(["--repo", str(self.repo), "--staged"])
        self.assertEqual(codigo, 2)
        self.assertIn("guard: ERRO", erro.getvalue())

    def test_main_relata_mais_de_50_achados_e_retorna_1(self):
        snapshot = self._snapshot(self._entrada("control.txt", oid=b"x"))
        valor_sintetico = "1" * 10 + "2"   # 11 digitos montados em runtime: o guard nao le literal
        conteudo = ("\n".join([valor_sintetico] * 51) + "\n").encode("utf-8")
        with patch.object(self.mod, "_git", side_effect=self._git_falso(
                snapshot, {"x": conteudo}, ("control.txt",))), \
                redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main(["--repo", str(self.repo), "--staged"])
        texto = saida.getvalue()
        self.assertEqual(codigo, 1)
        self.assertIn("guard: FALHOU", texto)
        self.assertIn("control.txt:1", texto)
        self.assertIn("  ... e mais 1", texto)
        self.assertIn("CNPJ de pessoa juridica NAO e sinalizado", texto)

    def test_arquivo_como_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            codigo, _, erro = rodar_main(
                "guard_dados_sensiveis.py", ["--repo", str(Path(tmp) / "nao-existe")])
        self.assertEqual(codigo, 2)
        self.assertIn("guard: ERRO", erro)


class TestProvisionOwnerRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_provision_owner", "provision_owner.py")
        cls.uid = "22222222-2222-2222-2222-222222222222"
        cls.email = "dono@exemplo.com"

    def _auth(self):
        auth = MagicMock()
        auth.hash_password.return_value = "hash-novo"
        auth.verify_access_token.return_value = self.uid
        return auth

    def _conn(self, respostas, *, rollback_side_effect=None):
        conn, cur = conn_cursor(respostas)
        if rollback_side_effect is not None:
            conn.rollback.side_effect = rollback_side_effect
        return conn, cur

    def test_admin_env_candidate_remove_candidato_se_alterar_outra_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            env = raiz / "env-real"
            env.write_text('DB_NAME="home_shopper"\nCATALOG_ADMIN_USER_IDS=""\n',
                           encoding="utf-8")
            trabalho = raiz / "trabalho"
            trabalho.mkdir()
            with patch.object(self.mod, "dotenv_values",
                              side_effect=[{"DB_NAME": "home_shopper",
                                            "CATALOG_ADMIN_USER_IDS": ""},
                                           {"DB_NAME": "outro",
                                            "CATALOG_ADMIN_USER_IDS": self.uid}]):
                with self.assertRaises(ValueError) as erro:
                    self.mod.admin_env_candidate(env, trabalho, self.uid)
            self.assertIn("alterou outras configuracoes", str(erro.exception))
            self.assertEqual(list(trabalho.iterdir()), [])

    def _cenario(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        raiz = Path(tmp.name)
        repo = raiz / "repo"
        estado = raiz / "estado"
        repo.mkdir()
        estado.mkdir()
        env = repo / ".env"
        env.write_text('DB_NAME="home_shopper"\nCATALOG_ADMIN_USER_IDS=""\n',
                       encoding="utf-8")
        os.chmod(env, 0o600)
        cfg = {"repo": str(repo), "state_dir": str(estado), "hostname": "host-teste",
               "os_user": "hermes", "database": "home_shopper",
               "owner_id": self.uid, "expected_email": self.email,
               "expected_notes": 15}
        config = raiz / "provision.json"
        config.write_text(json.dumps(cfg), encoding="utf-8")
        return SimpleNamespace(raiz=raiz, repo=repo, estado=estado, env=env, config=config)

    def _rodar_main(self, cenario, *, connect, auth=None, request=None,
                    subprocess_rc=0, entradas=None, patch_extra=None):
        auth = auth or self._auth()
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
            patch.object(self.mod, "confirmed_input",
                         side_effect=entradas or [self.email, "senha"]),
            patch.object(self.mod.subprocess, "run",
                         return_value=SimpleNamespace(returncode=subprocess_rc)),
            patch("importlib.import_module", return_value=auth),
            patch.object(self.mod, "request", side_effect=request or []),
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

    def test_main_recusa_database_identidade_e_estado_divergentes(self):
        casos = [
            ("database", [("outro_banco",)]),
            ("identidade", [("home_shopper",), (None,)]),
            ("credencial_ausente", [("home_shopper",), (self.email,), (None,)]),
            ("credencial_existente", [("home_shopper",), (self.email,), (1,)]),
            ("notas_divergentes", [("home_shopper",), (self.email,), (0,), (14, "md5")]),
        ]
        for nome, respostas in casos:
            with self.subTest(caso=nome):
                cenario = self._cenario()
                conn, _ = self._conn(respostas)
                self._rodar_main(cenario, connect=[conn],
                                 entradas=[self.email, "senha"])
                with redirect_stdout(io.StringIO()) as saida:
                    codigo = self.mod.main()
                self.assertEqual(codigo, 3)
                self.assertIn("OPERACAO_CANCELADA", saida.getvalue())
                conn.commit.assert_not_called()
                self.assertFalse(
                    (cenario.estado / "owner-provision-result.json").exists())

    def test_main_falha_antes_do_env_remove_o_candidato(self):
        cenario = self._cenario()
        conn, _ = self._conn([("home_shopper",), (self.email,), (0,), (15, "md5")])
        self._rodar_main(
            cenario, connect=[conn],
            patch_extra=[patch.object(self.mod, "change_owner",
                                      side_effect=ValueError("linha travada"))])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        self.assertEqual(codigo, 3)
        self.assertIn("OPERACAO_CANCELADA", saida.getvalue())
        self.assertEqual(list(cenario.estado.glob("admin-env-*")), [])

    def test_main_notas_preservadas_diferentes_cancela(self):
        cenario = self._cenario()
        conn, _ = self._conn([("home_shopper",), (self.email,), (0,), (15, "md5")])
        self._rodar_main(
            cenario, connect=[conn],
            patch_extra=[patch.object(self.mod, "change_owner",
                                      return_value={"notes_preserved": 14,
                                                    "credential_created": True})])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        self.assertEqual(codigo, 3)
        self.assertIn("OPERACAO_CANCELADA", saida.getvalue())
        self.assertEqual(list(cenario.estado.glob("admin-env-*")), [])

    def test_main_falha_apos_instalar_env_restaura_o_backup(self):
        cenario = self._cenario()
        conn, _ = self._conn([("home_shopper",), (self.email,), (0,), (15, "md5")])
        self._rodar_main(
            cenario, connect=[conn],
            patch_extra=[
                patch.object(self.mod, "change_owner",
                             return_value={"notes_preserved": 15,
                                           "credential_created": True}),
                patch.object(self.mod.Path, "write_text",
                             side_effect=OSError("disco cheio")),
            ])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        self.assertEqual(codigo, 3)
        self.assertIn("OPERACAO_CANCELADA", saida.getvalue())
        self.assertNotIn(self.uid, cenario.env.read_text(encoding="utf-8"))
        conn.rollback.assert_called()
        conn.commit.assert_not_called()

    def test_main_env_alterado_por_outro_processo_cancela(self):
        cenario = self._cenario()
        conn, _ = self._conn([("home_shopper",), (self.email,), (0,), (15, "md5")])

        def trocar_env(conn, uid, email, password, auth, *, expected_email):
            cenario.env.write_text('DB_NAME="outro"\n', encoding="utf-8")
            return {"notes_preserved": 15, "credential_created": True}

        self._rodar_main(
            cenario, connect=[conn],
            patch_extra=[patch.object(self.mod, "change_owner", side_effect=trocar_env)])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        self.assertEqual(codigo, 3)
        self.assertIn("OPERACAO_CANCELADA", saida.getvalue())
        self.assertEqual(list(cenario.estado.glob("admin-env-*")), [])

    def test_main_login_instavel_tenta_quarenta_vezes_e_pede_verificacao(self):
        cenario = self._cenario()
        conn, _ = self._conn([("home_shopper",), (self.email,), (0,), (15, "md5")])
        tentativas = {"n": 0}

        def instavel(*args, **kwargs):
            tentativas["n"] += 1
            if tentativas["n"] == 1:
                raise urllib.error.URLError("rede fora")
            return (500, {})

        self._rodar_main(
            cenario, connect=[conn], request=instavel,
            patch_extra=[patch.object(self.mod, "change_owner",
                                      return_value={"notes_preserved": 15,
                                                    "credential_created": True})])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        self.assertEqual(codigo, 3)
        self.assertEqual(tentativas["n"], 40)
        self.assertIn("ESTADO_PENDENTE", saida.getvalue())
        conn.commit.assert_called_once()

    def _verificacao_pos_login(self, pedidos, *, auth=None):
        """Roda o main até a conferência pós-login e devolve (rc, saída, cenário, conn)."""
        cenario = self._cenario()
        conn, _ = self._conn([("home_shopper",), (self.email,), (0,), (15, "md5")])
        self._rodar_main(
            cenario, connect=[conn], auth=auth, request=pedidos,
            patch_extra=[patch.object(self.mod, "change_owner",
                                      return_value={"notes_preserved": 15,
                                                    "credential_created": True})])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        return codigo, saida.getvalue(), cenario, conn

    def _assert_estado_pendente(self, codigo, saida, cenario, conn):
        self.assertEqual(codigo, 3)
        self.assertIn("ESTADO_PENDENTE", saida)
        self.assertNotIn("CONTA_CONFIGURADA", saida)
        resultado = json.loads((cenario.estado / "owner-provision-result.json").read_text())
        self.assertEqual(resultado["stage"], "account_created_admin_restart_pending")
        self.assertTrue(conn.close.called)

    def test_main_sucesso_relata_as_notas_efetivamente_preservadas(self):
        # O total de notas vem da configuração/resultado, não de um 15 fixo.
        cenario = self._cenario()
        cfg = json.loads(cenario.config.read_text(encoding="utf-8"))
        cfg["expected_notes"] = 7
        cenario.config.write_text(json.dumps(cfg), encoding="utf-8")
        conn, _ = self._conn([("home_shopper",), (self.email,), (0,), (7, "md5")])
        pedidos = [(200, {"access_token": "t"}), (200, [{"id": self.uid}]),
                   (422, {"detail": "x"}), (200, {"data": [{"user_id": self.uid}]})]
        self._rodar_main(
            cenario, connect=[conn], request=pedidos,
            patch_extra=[patch.object(self.mod, "change_owner",
                                      return_value={"notes_preserved": 7,
                                                    "credential_created": True})])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        texto = saida.getvalue()
        self.assertEqual(codigo, 0, texto)
        self.assertIn("identificador original e 7 notas preservados.", texto)
        self.assertNotIn("15 notas", texto)

    def test_main_recusa_token_que_nao_e_do_titular(self):
        # Caso separado: um subTest dentro do mesmo método herdaria os patches do
        # anterior (os cleanups só rodam no fim do teste) e todos cairiam aqui.
        auth = self._auth()
        auth.verify_access_token.return_value = "outro"
        codigo, saida, cenario, conn = self._verificacao_pos_login(
            [(200, {"access_token": "t"})], auth=auth)
        self._assert_estado_pendente(codigo, saida, cenario, conn)

    def test_main_recusa_perfil_de_outro_titular(self):
        codigo, saida, cenario, conn = self._verificacao_pos_login(
            [(200, {"access_token": "t"}), (200, [{"id": "outro"}])])
        self._assert_estado_pendente(codigo, saida, cenario, conn)

    def test_main_recusa_privilegio_admin_nao_confirmado(self):
        codigo, saida, cenario, conn = self._verificacao_pos_login(
            [(200, {"access_token": "t"}), (200, [{"id": self.uid}]), (200, {})])
        self._assert_estado_pendente(codigo, saida, cenario, conn)

    def test_main_recusa_historico_vazio_no_fim_da_verificacao(self):
        codigo, saida, cenario, conn = self._verificacao_pos_login(
            [(200, {"access_token": "t"}), (200, [{"id": self.uid}]), (422, {}),
             (200, {"data": []})])
        self._assert_estado_pendente(codigo, saida, cenario, conn)

    def test_main_ignora_erro_de_rollback_no_cancelamento(self):
        cenario = self._cenario()
        conn, _ = self._conn(
            [("home_shopper",), (self.email,), (0,), (15, "md5")],
            rollback_side_effect=self.mod.psycopg2.Error("conexao caiu"))
        self._rodar_main(cenario, connect=[conn], entradas=[KeyboardInterrupt()])
        with redirect_stdout(io.StringIO()) as saida:
            codigo = self.mod.main()
        self.assertEqual(codigo, 3)
        self.assertIn("OPERACAO_CANCELADA", saida.getvalue())
        conn.rollback.assert_called()

    def test_arquivo_como_main(self):
        codigo, _, erro = rodar_main("provision_owner.py", [])
        self.assertEqual(codigo, 2)
        self.assertIn("--config", erro)


class TestPurgeExpiredRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_purge_expired", "purge_expired.py")

    def test_imprimir_sem_prazo_lista_linhas_e_ignora_vazio(self):
        with redirect_stdout(io.StringIO()) as saida:
            self.mod.imprimir_sem_prazo([])
        self.assertEqual(saida.getvalue(), "")
        linhas = [["purchase_notes.cpf", "3", "art. 15, I", "2027-01-01T00:00:00"]]
        with redirect_stdout(io.StringIO()) as saida:
            self.mod.imprimir_sem_prazo(linhas)
        texto = saida.getvalue()
        self.assertIn("SEM PRAZO FIXO -- nao expurgado por decisao registrada (art. 15, I)",
                      texto)
        self.assertIn("purchase_notes.cpf", texto)
        self.assertIn("art. 15, I", texto)
        self.assertIn("revisao: 2027-01-01", texto)

    def test_sem_alvo_registrado_sai_com_2(self):
        politica = {"table": "purchase_notes", "column": "cpf", "basis": "art. 15, I",
                    "days": None, "expires_at": None, "last_purged_at": None}
        with patch.object(self.mod.rc, "ler_politicas", return_value=[politica]), \
                patch.object(self.mod.rc, "rodar_sql", return_value=""), \
                redirect_stdout(io.StringIO()), \
                redirect_stderr(io.StringIO()) as erro:
            self.assertEqual(self.mod.main([]), 2)
        self.assertIn("nenhum alvo deste script esta registrado", erro.getvalue())

    def test_arquivo_como_main(self):
        codigo, _, _ = rodar_main("purge_expired.py", ["--modo-inexistente"])
        self.assertEqual(codigo, 2)


class TestRecoverMissingInputsRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_recover", "recover_missing_inputs.py")

    def test_psql_json_monta_docker_exec_e_parseia_saida_ou_null(self):
        with patch.object(self.mod.subprocess, "run") as rodar:
            rodar.return_value = SimpleNamespace(returncode=0,
                                                 stdout=' {"a": 1}\n', stderr="")
            self.assertEqual(self.mod.psql_json("pg", "u", "db", "SELECT 1\n  FROM x"),
                             {"a": 1})
        cmd = rodar.call_args.args[0]
        self.assertEqual(cmd, ["docker", "exec", "pg", "psql", "-U", "u", "-d", "db",
                               "-At", "--no-psqlrc", "-v", "ON_ERROR_STOP=1",
                               "-c", "SELECT 1\n  FROM x"])
        self.assertTrue(rodar.call_args.kwargs["capture_output"])
        self.assertTrue(rodar.call_args.kwargs["text"])

        with patch.object(self.mod.subprocess, "run",
                          return_value=SimpleNamespace(returncode=0, stdout="\n",
                                                       stderr="")):
            self.assertIsNone(self.mod.psql_json("pg", "u", "db", "SELECT 1"))

    def test_psql_json_preserva_espacos_dentro_de_literal_sql(self):
        sql = "\n  SELECT json_agg(x) FROM t WHERE nome = 'ARROZ  TIPO 1'\n"
        with patch.object(self.mod.subprocess, "run",
                          return_value=SimpleNamespace(returncode=0, stdout="[]",
                                                       stderr="")) as rodar:
            self.assertEqual(self.mod.psql_json("pg", "u", "db", sql), [])
        enviado = rodar.call_args.args[0][-1]
        self.assertIn("'ARROZ  TIPO 1'", enviado)
        self.assertEqual(enviado, sql.strip())

    def test_psql_json_erro_do_psql_levanta_runtime_error(self):
        with patch.object(self.mod.subprocess, "run",
                          return_value=SimpleNamespace(returncode=1, stdout="",
                                                       stderr=" boom \n")):
            with self.assertRaises(RuntimeError) as erro:
                self.mod.psql_json("pg", "u", "db", "SELECT 1")
        self.assertIn("psql failed: boom", str(erro.exception))

    def test_arquivo_como_main(self):
        codigo, _, erro = rodar_main("recover_missing_inputs.py", [])
        self.assertEqual(codigo, 2)
        self.assertIn("--have-dir", erro)


class TestIngestReceiptRestante(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_resto_ingest_receipt", "ingest_receipt.py")

    def test_resolve_or_create_store_recusa_se_nem_criou_nem_achou(self):
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchone.side_effect = [None, None]
        with self.assertRaises(ValueError) as erro:
            self.mod.resolve_or_create_store(conn, "99999999000199", "Loja")
        self.assertIn("Loja não pôde ser criada nem localizada", str(erro.exception))
        sqls = [str(c.args[0]) for c in cur.execute.call_args_list]
        self.assertIn("INSERT INTO stores", sqls[0])
        self.assertIn("SELECT id FROM stores WHERE cnpj", sqls[1])

    def test_insert_staging_lines_recusa_recibo_inexistente(self):
        conn = MagicMock()
        cur = conn.cursor.return_value
        cur.fetchone.return_value = None
        with self.assertRaises(ValueError) as erro:
            self.mod.insert_staging_lines(conn, "00000000-0000-0000-0000-000000000001", [])
        self.assertIn("Recibo staging inexistente", str(erro.exception))
        self.assertIn("SELECT store_id FROM staging_receipts",
                      str(cur.execute.call_args_list[0].args[0]))

    def test_main_json_invalido_avisa_e_sai_com_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            arquivo = Path(tmp) / "nota.json"
            arquivo.write_text("{isto nao e json", encoding="utf-8")
            with patch.object(self.mod, "load_dotenv"), \
                    patch.object(self.mod, "connect_database") as conectar, \
                    patch("sys.argv", ["ingest_receipt.py", str(arquivo)]), \
                    redirect_stdout(io.StringIO()) as saida:
                with self.assertRaises(SystemExit) as parada:
                    self.mod.main()
            self.assertEqual(parada.exception.code, 1)
            self.assertIn("[!] Arquivo JSON inválido.", saida.getvalue())
            conectar.assert_not_called()

    def test_arquivo_como_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            codigo, texto, _ = rodar_main(
                "ingest_receipt.py", [str(Path(tmp) / "nao-existe.json")],
                patches=[patch("dotenv.load_dotenv")])
        self.assertEqual(codigo, 1)
        self.assertIn("Arquivo de entrada não encontrado", texto)


class TestScriptsComMainDeLinhaUnica(unittest.TestCase):
    """Scripts em que faltava so a linha `__main__` no arquivo."""

    def test_ingest_pdf_arquivo_como_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            codigo, texto, _ = rodar_main(
                "ingest_pdf.py", [str(Path(tmp) / "nao-existe.pdf")],
                patches=[patch("dotenv.load_dotenv")])
        self.assertEqual(codigo, 1)
        self.assertIn("arquivo não encontrado", texto)

    def test_raise_alerts_arquivo_como_main(self):
        conn = MagicMock()
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://x/y"}, clear=False), \
                patch("psycopg2.connect", return_value=conn), \
                patch("services.alerts.raise_all", return_value=[]), \
                patch("dotenv.load_dotenv"):
            codigo, texto, _ = rodar_main("raise_alerts.py", ["--dry-run"])
        self.assertEqual(codigo, 0)
        payload = json.loads(texto)
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["totals"], {"candidates": 0, "considered": 0,
                                             "planned": 0, "deferred": 0,
                                             "inserted": 0})

    def test_recomputar_base_price_arquivo_como_main(self):
        import builtins
        real_open = builtins.open

        def abrir(file, *args, **kwargs):
            if str(file).endswith(".env"):
                return io.StringIO('DB_PASSWORD="segredo"\n')
            return real_open(file, *args, **kwargs)

        conn = MagicMock()
        cur = MagicMock()
        cur.__enter__.return_value = cur
        conn.cursor.return_value = cur
        cur.fetchone.side_effect = [(0,), (0,)]
        cur.fetchall.return_value = []
        with patch("builtins.open", side_effect=abrir), \
                patch("psycopg2.connect", return_value=conn) as conectar:
            codigo, texto, _ = rodar_main(
                "recomputar_base_price.py", ["--dry-run"])
        self.assertEqual(codigo, 0)
        self.assertEqual(conectar.call_args.kwargs["password"], "segredo")
        self.assertIn("line_items divergentes do fator/unidade atuais: 0", texto)
        self.assertIn("RESULT: PASS -- leitura feita, nada escrito", texto)


if __name__ == "__main__":
    unittest.main()

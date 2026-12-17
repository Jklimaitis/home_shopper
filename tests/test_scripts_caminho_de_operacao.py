"""Os quatro scripts do caminho de operacao que nenhum teste executava.

`ferramentas/medir_cobertura_scripts.py` (2026-12-11) mostrou 28 dos 37 scripts
com **zero** comando executado por teste. Estes quatro sao os do caminho que
roda sozinho -- expurgo da politica de retencao, avaliacao de alerta, recalculo
de `base_price` e reconstrucao de input --, a classe em que a quebra nao aparece
na tela: aparece na fila que nao anda (O-04) ou no job que passa meses em
`failed` (S-02).

Sem banco e sem docker: `rodar_sql`/`conectar`/`psycopg2.connect`/`subprocess.run`
sao substituidos. O que se pina e a decisao de cada script:

* `purge_expired` -- dry-run nao escreve; um comando por alvo **registrado**;
  `last_purged_at` so quando `purged > 0`; fila restante depois do apply = exit 1;
  identificador vindo do banco nao entra em SQL sem passar pelo CHECK;
* `recomputar_base_price` -- o UPDATE toca so as linhas divergentes, com
  `app.user_id` fixado no ator para a trilha; sem divergente, nenhuma escrita;
* `recover_missing_inputs` -- sem `--write` nao grava, a chave de 44 digitos e o
  par (cnpj, data) cobrem nota ja existente, e o SQL dos itens segue o schema da
  base de origem;
* `raise_alerts` -- a CLI e fina: repassa `as_of`/`dry_run`, soma os totais e
  fecha a conexao mesmo quando o servico levanta.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load_script(nome: str, arquivo: str):
    """Carrega `scripts/<arquivo>` como modulo proprio (sem nome colidente)."""
    spec = importlib.util.spec_from_file_location(nome, SCRIPTS / arquivo)
    assert spec is not None and spec.loader is not None
    modulo = importlib.util.module_from_spec(spec)
    sys.modules[nome] = modulo
    spec.loader.exec_module(modulo)
    return modulo


def politica(tabela: str, coluna: str, days, *, basis="art. 7", expires=None) -> dict:
    return {"table": tabela, "column": coluna, "basis": basis, "days": days,
            "expires_at": expires, "last_purged_at": None}


class TestPurgeExpiredComandos(unittest.TestCase):
    """O comando de expurgo e o registro da politica -- nao a fila."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_purge_expired", "purge_expired.py")

    def test_identificador_vindo_do_banco_nao_vira_sql(self):
        with self.assertRaises(self.mod.rc.Erro):
            self.mod.sql_audit("before_data; DROP TABLE audit_log")
        with self.assertRaises(self.mod.rc.Erro):
            self.mod.sql_audit("Before_Data")

    def test_sql_audit_anula_so_a_coluna_e_mantem_o_rastro(self):
        sql = self.mod.sql_audit("before_data")
        self.assertIn("SET before_data = NULL", sql)
        self.assertIn("rp.table_name  = 'audit_log'", sql)
        self.assertIn("rp.column_name = 'before_data'", sql)
        self.assertIn("a.before_data IS NOT NULL", sql)
        # A janela vem do registro, nunca de um numero escrito no script.
        self.assertIn("a.occurred_at <= now() - make_interval(days => rp.retention_days)", sql)
        self.assertIn("rp.retention_days IS NOT NULL", sql)
        self.assertIn("ANONYMIZE_PAYLOAD", sql)
        self.assertIn("audit_log.before_data", sql)
        # Nenhuma outra coluna do rastro e tocada.
        for coluna in ("table_name", "operation", "record_id", "occurred_at", "user_id"):
            self.assertNotIn(f"SET {coluna}", sql)

    def test_sql_email_zera_o_email_depois_da_janela_de_execucao(self):
        sql = self.mod.sql_email()
        self.assertIn("SET email = NULL", sql)
        self.assertIn("r.executed_at IS NOT NULL", sql)
        self.assertIn("r.executed_at <= now() - make_interval(days => rp.retention_days)", sql)
        self.assertIn("data_erasure_requests.email", sql)
        self.assertIn("NULL_EMAIL", sql)

    def test_comandos_seguem_o_registro_e_nao_a_ordem_do_script(self):
        politicas = [politica("audit_log", "after_data", 90),
                     politica("data_erasure_requests", "email", 365)]
        comandos = self.mod.comandos_de_expurgo(politicas)
        self.assertEqual(len(comandos), 2)
        self.assertIn("after_data = NULL", comandos[0])
        self.assertIn("SET email = NULL", comandos[1])


    def test_alvo_sem_registro_nao_e_expurgado(self):
        # `days IS NULL` e "sem prazo fixo": nao entra nos comandos.
        politicas = [politica("audit_log", "before_data", None),
                     politica("audit_log", "after_data", None)]
        self.assertEqual(self.mod.comandos_de_expurgo(politicas), [])

    def test_sem_prazo_fixo_entra_no_relatorio_e_nao_no_expurgo(self):
        politicas = [politica("purchase_notes", "cpf", None, basis="art. 15, I"),
                     politica("audit_log", "before_data", 90)]
        with patch.object(self.mod.rc, "rodar_sql", return_value="x|3|art. 15, I|2027-01-01\n") as rodar:
            linhas = self.mod.relatorio_sem_prazo(Namespace(), politicas)
        self.assertEqual(linhas, [["x", "3", "art. 15, I", "2027-01-01"]])
        sql = rodar.call_args[0][1]
        self.assertIn("FROM purchase_notes", sql)
        self.assertIn("art. 15, I", sql)
        self.assertIn("'purchase_notes.cpf' AS target", sql)
        # politica com prazo nao aparece na leitura sem prazo
        self.assertNotIn("audit_log", sql)


    def test_imprimir_fila_aponta_o_script_da_imagem(self):
        fila = [["DELETE_FILE", "purchase_notes", "coupon_image_path", "2"],
                ["ANONYMIZE_PAYLOAD", "audit_log", "before_data", "5"]]
        with patch("sys.stdout") as saida:
            self.mod.imprimir_fila(fila)
            self.mod.imprimir_fila([])
        textos = [c[0][0] for c in saida.write.call_args_list]
        texto = "".join(textos)
        self.assertIn("purge_coupon_image.py", texto)
        self.assertIn("(vazia: nada vencido)", texto)



class TestPurgeExpiredFluxo(unittest.TestCase):
    """main(): dry-run nao escreve, apply confere a fila depois de executar."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_purge_expired_fluxo", "purge_expired.py")

    def rodar(self, politicas, respostas, argv):
        SQLs = []

        def fake_rodar(args, sql, *, colunas=True):
            SQLs.append(sql)
            for marcador, saida in respostas:
                if marcador in sql:
                    return saida
            return ""

        with patch.object(self.mod.rc, "ler_politicas", return_value=politicas), \
                patch.object(self.mod.rc, "rodar_sql", side_effect=fake_rodar), \
                patch("sys.stdout"), patch("sys.stderr"):
            codigo = self.mod.main(argv)
        return codigo, SQLs

    def test_sem_registro_o_script_nao_inventa_politica(self):
        codigo, _ = self.rodar([], [], [])
        self.assertEqual(codigo, 2)

    def test_dry_run_nao_emite_um_unico_update(self):
        politicas = [politica("audit_log", "before_data", 90)]
        codigo, sqls = self.rodar(politicas, [], [])
        self.assertEqual(codigo, 0)
        self.assertTrue(sqls)
        for sql in sqls:
            self.assertNotIn("UPDATE", sql.upper())
            self.assertNotIn("BEGIN", sql.upper())

    def test_apply_envolve_os_comandos_e_prova_a_fila_vazia(self):
        politicas = [politica("audit_log", "before_data", 90),
                     politica("data_erasure_requests", "email", 365)]
        respostas = [("INSERT INTO _purge_report",
                      "ANONYMIZE_PAYLOAD|audit_log.before_data|4\n"
                      "NULL_EMAIL|data_erasure_requests.email|1\n"),
                     ("WHERE purge_action IN", "0\n")]
        codigo, sqls = self.rodar(politicas, respostas, ["--apply"])
        self.assertEqual(codigo, 0)
        bloco = [s for s in sqls if "CREATE TEMP TABLE _purge_report" in s][0]
        self.assertTrue(bloco.strip().startswith("BEGIN;"))
        self.assertTrue(bloco.strip().endswith("COMMIT;"))
        self.assertIn("SET before_data = NULL", bloco)
        self.assertIn("SET email = NULL", bloco)
        # last_purged_at so para o alvo que realmente expurgou algo.
        self.assertIn("p.purged > 0", bloco)

    def test_apply_com_fila_sobrando_reprova(self):
        politicas = [politica("audit_log", "before_data", 90)]
        respostas = [("INSERT INTO _purge_report", "ANONYMIZE_PAYLOAD|audit_log.before_data|0\n"),
                     ("WHERE purge_action IN", "3\n")]
        codigo, _ = self.rodar(politicas, respostas, ["--apply"])
        self.assertEqual(codigo, 1)

    def test_apply_sem_nada_vencido_nao_reescreve_last_purged(self):
        politicas = [politica("audit_log", "before_data", 90)]
        respostas = [("INSERT INTO _purge_report", "ANONYMIZE_PAYLOAD|audit_log.before_data|0\n"),
                     ("WHERE purge_action IN", "0\n")]
        codigo, sqls = self.rodar(politicas, respostas, ["--apply"])
        self.assertEqual(codigo, 0)
        bloco = [s for s in sqls if "CREATE TEMP TABLE _purge_report" in s][0]
        self.assertIn("AND p.purged > 0", bloco)

    def test_erro_de_ambiente_sai_como_2(self):
        with patch.object(self.mod.rc, "ler_politicas",
                          side_effect=self.mod.rc.Erro("psql falhou")), \
                patch("sys.stdout"), patch("sys.stderr"):
            self.assertEqual(self.mod.main([]), 2)


class TestRecomputarBasePrice(unittest.TestCase):
    """O recalculo toca so o que diverge, com autor na trilha."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_recomputar_base_price", "recomputar_base_price.py")

    def conexao(self, linhas=0, refs=0, unidades=()):
        cur = MagicMock()
        cur.fetchall.return_value = list(unidades)
        cur.fetchone.side_effect = [(linhas,), (refs,), (7,)]
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cur
        return conn, cur


    def test_contar_divergentes_devolve_as_duas_contagens(self):
        conn, cur = self.conexao(linhas=377, refs=12)
        self.assertEqual(self.mod.contar_divergentes(conn), (377, 12))
        sqls = [c[0][0] for c in cur.execute.call_args_list]
        self.assertIn("li.base_unit IS DISTINCT FROM p.base_unit", sqls[0])
        self.assertIn("price_refs", sqls[1])
        self.assertIn("IS DISTINCT FROM p.base_unit", sqls[1])

    def test_dry_run_le_sem_escrever_e_sai_zero(self):
        conn, cur = self.conexao(linhas=3, refs=1, unidades=[("G", 5), ("UN", 2)])
        with patch.object(self.mod, "conectar", return_value=conn) as conectar, \
                patch("sys.stdout"):
            self.assertEqual(self.mod.dry_run(), 0)
        self.assertTrue(conectar.call_args.kwargs.get("readonly"))
        escritas = [c[0][0] for c in cur.execute.call_args_list
                    if "UPDATE" in c[0][0].upper()]
        self.assertEqual(escritas, [])
        conn.close.assert_called_once()

    def test_verify_reprova_com_divergencia_e_passa_limpo(self):
        for linhas, refs, esperado in ((0, 0, 0), (0, 2, 1), (5, 0, 1)):
            conn, _ = self.conexao(linhas=linhas, refs=refs, unidades=[("G", 1)])
            with patch.object(self.mod, "conectar", return_value=conn), patch("sys.stdout"):
                self.assertEqual(self.mod.verify(), esperado)

    def test_apply_fixa_o_ator_antes_de_tocar_as_linhas(self):
        conn, cur = self.conexao(linhas=2)
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_env", return_value={"DB_PASSWORD": "***"}), \
                patch.object(self.mod.subprocess, "run") as run, \
                patch("sys.stdout"):
            run.return_value = MagicMock(returncode=0, stdout="SELECT 1;")
            self.assertEqual(self.mod.apply(), 0)
        comandos = [c[0][0] for c in cur.execute.call_args_list]
        i = comandos.index("SELECT set_config('app.user_id', %s, true)")
        self.assertEqual(cur.execute.call_args_list[i][0][1], (self.mod.ATOR,))
        self.assertIn("SET unit_price = li.unit_price", comandos[i + 1])
        self.assertIn("WHERE li.id = alvo.id", comandos[i + 1])
        # O batch de price_refs e aplicado pelo psql, com o SQL que o script imprimiu.
        assert run.call_count == 2
        self.assertEqual(run.call_args_list[1].kwargs["input"], "SELECT 1;")
        self.assertIn("-f", run.call_args_list[1][0][0])

    def test_apply_sem_divergencia_nao_escreve_nada(self):
        conn, cur = self.conexao(linhas=0)
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_env", return_value={"DB_PASSWORD": "***"}), \
                patch.object(self.mod.subprocess, "run") as run, \
                patch("sys.stdout"):
            run.return_value = MagicMock(returncode=0, stdout="")
            self.assertEqual(self.mod.apply(), 0)
        comandos = [c[0][0] for c in cur.execute.call_args_list]
        self.assertEqual([c for c in comandos if "UPDATE" in c.upper()], [])
        self.assertEqual([c for c in comandos if "set_config" in c], [])


    def test_apply_reprova_quando_o_psql_do_batch_falha(self):
        conn, _ = self.conexao(linhas=0)
        with patch.object(self.mod, "conectar", return_value=conn), \
                patch.object(self.mod, "ler_env", return_value={"DB_PASSWORD": "***"}), \
                patch.object(self.mod.subprocess, "run") as run, \
                patch("sys.stdout"):
            run.return_value = MagicMock(returncode=1, stdout="", stderr="erro")
            self.assertEqual(self.mod.apply(), 1)

    def test_conectar_le_a_senha_do_env_e_abre_so_leitura_no_dry_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, ".env").write_text('DB_PASSWORD="segredo"\noutra=1\n', encoding="utf-8")
            with patch.object(self.mod, "ROOT", tmp), \
                    patch("psycopg2.connect") as conectar:
                conn = self.mod.conectar(readonly=True)
        kwargs = conectar.call_args.kwargs
        self.assertEqual(kwargs["dbname"], "home_shopper")
        self.assertEqual(kwargs["password"], "segredo")
        conn.set_session.assert_called_once_with(readonly=True, autocommit=True)

    def test_main_despacha_os_tres_modos(self):
        for flag, alvo in (("--dry-run", "dry_run"), ("--apply", "apply"),
                           ("--verify", "verify")):
            with patch.object(self.mod, alvo, return_value=7) as funcao, \
                    patch("sys.argv", ["recomputar", flag]):
                self.assertEqual(self.mod.main(), 7)
            funcao.assert_called_once()

    def test_ler_env_fecha_o_arquivo(self):
        """O `.env` é lido com o arquivo fechado, não deixado ao coletor de lixo.

        Antes a leitura acontecia dentro de um gerador: o descritor ficava aberto
        e o `--apply`, que chama o batch em seguida, mantinha dois `.env` abertos
        pelo processo inteiro.
        """
        fechado = {}

        class ArquivoFalso:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                fechado["sim"] = True

            def readlines(self):
                return ["DB_PASSWORD=segredo\n", "# comentario\n", "sem_igual\n"]

        with patch("builtins.open", return_value=ArquivoFalso()):
            env = self.mod.ler_env()
        self.assertEqual(env, {"DB_PASSWORD": "segredo"})
        self.assertTrue(fechado.get("sim"), "o arquivo do .env não foi fechado")



class TestRecoverMissingInputs(unittest.TestCase):
    """A reconstrucao nao duplica nota que ja tem input, e nao grava sem --write."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_recover_missing", "recover_missing_inputs.py")

    def test_only_digits_limpa_mascara_e_preserva_44(self):
        chave = "35" + "1" * 42
        self.assertEqual(self.mod.only_digits(f" {chave[:4]}.{chave[4:]}-x "), chave)
        self.assertEqual(self.mod.only_digits(None), "")

    def test_slug_vira_nome_de_arquivo_ou_cai_em_note(self):
        # Contrato que importa: nome de arquivo seguro, minusculo, so [a-z0-9_],
        # nunca vazio. Acento vira separador (nao ha transliteracao) -- o label
        # e rotulo de arquivo, nao identidade da nota.
        para_salvador = self.mod.slug("Mercado São João / Centro")
        self.assertRegex(para_salvador, r"^[a-z0-9_]+$")
        self.assertNotIn("/", para_salvador)
        self.assertEqual(self.mod.slug("***"), "note")
        self.assertEqual(self.mod.slug(""), "note")
        self.assertEqual(self.mod.slug("Recovered_2026-03-03"), "recovered_2026_03_03")


    def test_covered_keys_le_lista_e_objeto_e_separa_chave_de_par(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = Path(tmp) / "sub"
            sub.mkdir()
            (sub / "a.json").write_text(json.dumps(
                [{"access_key": "35" + "2" * 42, "issuer_cnpj": "11", "purchase_date": "2026-01-01"}]
            ), encoding="utf-8")
            (Path(tmp) / "b.json").write_text(json.dumps(
                {"access_key": "", "source_ref": "", "issuer_cnpj": "11.222.333/0001-44",
                 "emission": "2026-02-02"}
            ), encoding="utf-8")
            chaves, sem_chave = self.mod.covered_keys(tmp)
        self.assertEqual(chaves, {"35" + "2" * 42})
        self.assertEqual(sem_chave, {("11222333000144", "2026-02-02")})

    def test_sem_write_nao_grava_arquivo(self):
        with tempfile.TemporaryDirectory() as tmp:
            notas = [{"note_id": "n1", "access_key": "35" + "3" * 42, "issuer_cnpj": "1",
                      "issuer_name": "Loja", "purchase_date": "2026-03-03", "amount_paid": "10"}]
            saida = Path(tmp) / "out"
            with patch.object(self.mod, "psql_json", side_effect=[notas, False, []]), \
                    patch("sys.argv", ["x", "--have-dir", tmp, "--out-dir", str(saida)]), \
                    patch("sys.stdout"), patch("sys.stderr"):
                self.assertEqual(self.mod.main(), 0)
            self.assertFalse(saida.exists())

    def test_write_grava_0600_com_label_e_itens_do_schema_certo(self):
        with tempfile.TemporaryDirectory() as tmp:
            notas = [{"note_id": "n1", "access_key": "35" + "4" * 42, "issuer_cnpj": "1",
                      "issuer_name": "Mercado Bom", "purchase_date": "2026-03-03",
                      "amount_paid": "10"}]
            itens = [{"line_no": 1, "description_raw": "ARROZ 5KG", "sale_unit": "UN",
                      "quantity": "1", "unit_price": "10", "line_total": "10"}]
            saida = Path(tmp) / "out"
            capturado = {}

            def fake_psql(container, user, db, sql):
                if "to_regclass" in sql:
                    capturado["schema"] = sql
                    return True
                if "json_agg(n ORDER BY" in sql:
                    return notas
                capturado["itens"] = sql
                return itens

            with patch.object(self.mod, "psql_json", side_effect=fake_psql), \
                    patch("sys.argv", ["x", "--have-dir", tmp, "--out-dir", str(saida), "--write"]), \
                    patch("sys.stdout"), patch("sys.stderr"):
                self.assertEqual(self.mod.main(), 0)
            arquivos = list(saida.iterdir())
            self.assertEqual(len(arquivos), 1)
            self.assertEqual(arquivos[0].name, "recovered_2026_03_03_mercado_bom.json")
            self.assertEqual(os.stat(arquivos[0]).st_mode & 0o777, 0o600)
            payload = json.loads(arquivos[0].read_text(encoding="utf-8"))
            self.assertEqual(payload["items"], itens)
            self.assertEqual(payload["receipt_label"], "recovered_2026-03-03_mercado_bom")
            # schema form/mapping: os itens saem de `presentation_sources`.
            self.assertIn("presentation_sources", capturado["itens"])

    def test_have_dir_ausente_e_source_vazio_saem_como_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("sys.argv", ["x", "--have-dir", str(Path(tmp) / "nao-existe"),
                                    "--out-dir", tmp]), \
                    patch("sys.stdout"), patch("sys.stderr"):
                self.assertEqual(self.mod.main(), 2)
            with patch.object(self.mod, "psql_json", return_value=[]), \
                    patch("sys.argv", ["x", "--have-dir", tmp, "--out-dir", tmp]), \
                    patch("sys.stdout"), patch("sys.stderr"):
                self.assertEqual(self.mod.main(), 2)

    def test_schema_legado_le_a_descricao_da_apresentacao(self):
        with tempfile.TemporaryDirectory() as tmp:
            notas = [{"note_id": "n1", "access_key": None, "issuer_cnpj": "1",
                      "issuer_name": "Loja", "purchase_date": "2026-03-03", "amount_paid": "1"}]
            capturado = {}

            def fake_psql(container, user, db, sql):
                if "to_regclass" in sql:
                    return False
                if "json_agg(n ORDER BY" in sql:
                    return notas
                capturado["itens"] = sql
                return []

            with patch.object(self.mod, "psql_json", side_effect=fake_psql), \
                    patch("sys.argv", ["x", "--have-dir", tmp, "--out-dir", tmp]), \
                    patch("sys.stdout"), patch("sys.stderr"):
                self.assertEqual(self.mod.main(), 0)
            self.assertIn("to_jsonb(pr)", capturado["itens"])
            self.assertNotIn("presentation_sources", capturado["itens"])


class TestRaiseAlertsCli(unittest.TestCase):
    """A CLI de alerta nao decide nada: repassa, soma e fecha."""

    @classmethod
    def setUpClass(cls):
        cls.mod = load_script("hs_raise_alerts", "raise_alerts.py")

    def resultado(self, **over):
        base = {"candidates": 3, "considered": 2, "planned": ["a", "b"],
                "deferred": ["c"], "inserted": ["id-1"]}
        base.update(over)
        return base

    def test_user_id_avalia_um_titular_e_imprime_totais(self):
        conn = MagicMock()
        with patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod, "raise_alerts", return_value=self.resultado()) as um, \
                patch.object(self.mod, "raise_all") as todos, \
                patch.object(self.mod, "load_dotenv"), \
                patch("sys.argv", ["x", "--user-id", "u-1", "--as-of", "2026-09-25"]), \
                patch("sys.stdout") as saida:
            self.assertEqual(self.mod.main(), 0)
        self.assertTrue(todos.called is False)
        kwargs = um.call_args.kwargs
        self.assertEqual(kwargs["as_of"], dt.date(2026, 9, 25))
        self.assertTrue(isinstance(kwargs["now"], dt.datetime))
        self.assertIsNotNone(kwargs["now"].tzinfo)
        self.assertFalse(kwargs["dry_run"])
        texto = "".join(c[0][0] for c in saida.write.call_args_list)
        payload = json.loads(texto)
        self.assertEqual(payload["totals"], {"candidates": 3, "considered": 2,
                                             "planned": 2, "deferred": 1, "inserted": 1})
        self.assertEqual(payload["as_of"], "2026-09-25")
        conn.close.assert_called_once()

    def test_sem_user_id_avalia_todos_e_dry_run_e_repassado(self):
        conn = MagicMock()
        with patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod, "raise_all",
                             return_value=[self.resultado(), self.resultado(inserted=[])]) as todos, \
                patch.object(self.mod, "load_dotenv"), \
                patch("sys.argv", ["x", "--dry-run"]), patch("sys.stdout") as saida:
            self.assertEqual(self.mod.main(), 0)
        self.assertTrue(todos.call_args.kwargs["dry_run"])
        self.assertIsNone(todos.call_args.kwargs["as_of"])
        payload = json.loads("".join(c[0][0] for c in saida.write.call_args_list))
        self.assertEqual(payload["totals"]["planned"], 4)
        self.assertEqual(payload["totals"]["inserted"], 1)

    def test_conexao_fecha_mesmo_quando_o_servico_levanta(self):
        conn = MagicMock()
        with patch.object(self.mod, "connect_database", return_value=conn), \
                patch.object(self.mod, "raise_all", side_effect=RuntimeError("boom")), \
                patch.object(self.mod, "load_dotenv"), \
                patch("sys.argv", ["x"]), patch("sys.stdout"):
            with self.assertRaises(RuntimeError):
                self.mod.main()
        conn.close.assert_called_once()

    def test_connect_database_recusa_url_vazia_e_prefere_a_url(self):
        with patch.dict(os.environ, {"DATABASE_URL": "  "}, clear=False):
            with self.assertRaises(ValueError):
                self.mod.connect_database()
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://x/y"}, clear=False), \
                patch("psycopg2.connect") as conectar:
            self.mod.connect_database()
        conectar.assert_called_once_with("postgresql://x/y")

    def test_connect_database_monta_kwargs_do_ambiente(self):
        ambiente = {"DB_HOST": "db", "DB_PORT": "5433", "DB_NAME": "hs",
                    "DB_USER": "u", "DB_PASSWORD": "p"}
        limpo = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
        with patch.dict(os.environ, {**limpo, **ambiente}, clear=True), \
                patch("psycopg2.connect") as conectar:
            self.mod.connect_database()
        conectar.assert_called_once_with(host="db", port="5433", dbname="hs",
                                        user="u", password="p")

    def test_configuracao_ilegivel_sai_com_1(self):
        with patch.object(self.mod, "load_dotenv", side_effect=OSError("sem arquivo")), \
                patch("sys.argv", ["x"]), patch("sys.stdout"), patch("sys.stderr"):
            self.assertEqual(self.mod.main(), 1)


if __name__ == "__main__":
    unittest.main()

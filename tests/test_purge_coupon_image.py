"""Guardas de contencao do expurgo da imagem de cupom (TASK-DM-017).

O defeito que estes testes fixam: o alvo de `DELETE_FILE` em producao e o
payload preservado da ingestao, em `~/.local/share/home_shopper/private/
receipt-audit/ingest` -- NAO em `./storage`. O script so conhecia `storage`,
entao recusava todo alvo real e o job semanal passou inteiro para `failed`
(3 alvos vencidos, 6 dias de atraso, cupom com CPF/endereco/cesta no disco
depois do prazo).

O que a suite pina:

* a raiz da ingestao e uma raiz de expurgo, pelo mesmo nome de variavel e
  mesmo default de `scripts/ingest_receipt.py` (`HS_INGEST_PRESERVE_DIR`);
* raizes extras entram por `--extra-root` (repetivel) e `STORAGE_EXTRA_DIRS`;
* a comparacao e por caminho resolvido: `..`, symlink para fora e prefixo
  parecido (`storage-evil`) continuam recusados;
* no `--apply`, alvo dentro da raiz preservada e apagado e o caminho e zerado
  no banco; alvo fora de toda raiz nao e tocado e o exit e 1.

Sem banco: `rodar_sql` e substituido; o resto e o caminho de producao
(`main()`, `raizes_armazenamento()`, `dentro_de_alguma()`).
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "purge_coupon_image.py"


def load_script():
    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("hs_purge_coupon_image", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hs_purge_coupon_image"] = module
    spec.loader.exec_module(module)
    return module


def args(**kwargs) -> Namespace:
    base = {"apply": False, "storage_dir": None, "extra_root": None, "user_id": None,
            "psql": "psql", "user": None, "dbname": None}
    base.update(kwargs)
    return Namespace(**base)


class RaizesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hs-purge-test-"))
        self.storage = self.tmp / "storage"
        self.preserve = self.tmp / "preserve"
        self.preserve.mkdir(parents=True)

    def test_a_raiz_da_ingestao_e_raiz_de_expurgo(self):
        """O alvo real de producao vive no preservado, nao no storage."""
        with patch.dict(os.environ, {"HS_INGEST_PRESERVE_DIR": str(self.preserve)}, clear=False):
            raizes = self.mod.raizes_armazenamento(args(storage_dir=str(self.storage)))
        self.assertEqual([self.storage, self.preserve], raizes)

    def test_raiz_preservado_vem_da_mesma_variavel_da_ingestao(self):
        with patch.dict(os.environ, {"HS_INGEST_PRESERVE_DIR": str(self.preserve)}, clear=False):
            self.assertEqual(self.preserve, self.mod.raiz_preservado())
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HS_INGEST_PRESERVE_DIR", None)
            esperado = Path.home() / ".local/share/home_shopper/private/receipt-audit/ingest"
            self.assertEqual(esperado, self.mod.raiz_preservado())

    def test_raizes_extras_por_flag_e_por_ambiente(self):
        extra_a = self.tmp / "extra-a"
        extra_b = self.tmp / "extra-b"
        extra_c = self.tmp / "extra-c"
        for caminho in (extra_a, extra_b, extra_c):
            caminho.mkdir()
        ambiente = {"HS_INGEST_PRESERVE_DIR": str(self.preserve),
                    "STORAGE_EXTRA_DIRS": os.pathsep.join([str(extra_b), str(extra_c)])}
        with patch.dict(os.environ, ambiente, clear=False):
            raizes = self.mod.raizes_armazenamento(
                args(storage_dir=str(self.storage), extra_root=[str(extra_a)])
            )
        self.assertEqual([self.storage, extra_a, extra_b, extra_c, self.preserve], raizes)

    def test_raiz_repetida_nao_entra_duas_vezes(self):
        with patch.dict(os.environ, {"HS_INGEST_PRESERVE_DIR": str(self.storage)}, clear=False):
            raizes = self.mod.raizes_armazenamento(
                args(storage_dir=str(self.storage), extra_root=[str(self.storage)])
            )
        self.assertEqual([self.storage], raizes)

    def test_caminho_relativo_extra_resolve_na_raiz_do_repo(self):
        with patch.dict(os.environ, {"HS_INGEST_PRESERVE_DIR": str(self.preserve)}, clear=False):
            raizes = self.mod.raizes_armazenamento(
                args(storage_dir=str(self.storage), extra_root=["storage/extra"])
            )
        self.assertIn(self.mod.rc.raiz_do_repo() / "storage" / "extra", raizes)


class ContencaoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hs-purge-cont-"))
        self.storage = self.tmp / "storage"
        self.preserve = self.tmp / "preserve"
        for caminho in (self.storage, self.preserve):
            caminho.mkdir()

    def test_dentro_da_raiz_preservada_passa(self):
        self.assertTrue(self.mod.dentro_de_alguma(self.preserve / "x.json", [self.storage, self.preserve]))

    def test_fora_de_toda_raiz_nao_passa(self):
        self.assertFalse(self.mod.dentro_de_alguma(self.tmp / "fora.json", [self.storage, self.preserve]))
        self.assertFalse(self.mod.dentro_de_alguma(Path("/etc/passwd"), [self.storage, self.preserve]))

    def test_prefixo_parecido_nao_passa(self):
        irmao = self.tmp / "storage-evil"
        irmao.mkdir()
        self.assertFalse(self.mod.dentro_de_alguma(irmao / "x.json", [self.storage]))

    def test_symlink_para_fora_nao_passa(self):
        alvo_fora = self.tmp / "fora-real.json"
        alvo_fora.write_text("{}")
        link = self.storage / "link.json"
        link.symlink_to(alvo_fora)
        self.assertFalse(self.mod.dentro_de_alguma(link, [self.storage]))

    def test_pai_relativo_nao_passa(self):
        self.assertFalse(self.mod.dentro_de_alguma(self.storage / ".." / "fora.json", [self.storage]))


class ApplyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_script()

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="hs-purge-apply-"))
        self.storage = self.tmp / "storage"
        self.preserve = self.tmp / "preserve"
        for caminho in (self.storage, self.preserve):
            caminho.mkdir()
        self.alvo = self.preserve / "cupom.json"
        self.alvo.write_text('{"cpf": "***"}')
        self.record_id = "ef9bea33-9ad5-4870-90d7-b9f1b9023916"

    def _rodar(self, caminho: str, apply: bool) -> tuple[int, list[str]]:
        emitidos: list[str] = []

        def falso_rodar_sql(_args, sql: str, **_kwargs) -> str:
            emitidos.append(sql)
            if "BEGIN;" in sql:
                return ""
            if "v_retention_due" in sql:
                # A fila devolve o alvo na primeira leitura e vazio na
                # verificacao depois do expurgo (que ja rodou o UPDATE).
                return "" if any("SET file_path = NULL" in s for s in emitidos) else \
                    f"{self.record_id}|{caminho}|staging_receipts|file_path"
            return ""

        argv = (["--apply"] if apply else []) + [
            "--storage-dir", str(self.storage), "--psql", "psql",
        ]
        with patch.dict(os.environ, {"HS_INGEST_PRESERVE_DIR": str(self.preserve)}, clear=False), \
                patch.object(self.mod.rc, "rodar_sql", falso_rodar_sql):
            codigo = self.mod.main(argv)
        return codigo, emitidos

    def test_alvo_no_preservado_e_expurgado_e_o_sql_zera_o_caminho(self):
        codigo, emitidos = self._rodar(str(self.alvo), apply=True)
        self.assertEqual(0, codigo)
        self.assertFalse(self.alvo.exists(), "o arquivo do cupom continua no disco")
        sql = "\n".join(emitidos)
        self.assertIn("UPDATE staging_receipts", sql)
        self.assertIn("SET file_path = NULL", sql)
        self.assertIn("'lgpd_retention_purge'", sql)
        # O caminho aparece no WHERE (e o alvo); nao pode entrar no payload de
        # auditoria, que recriaria o dado pessoal recem-apagado.
        auditoria = sql.split("INSERT INTO audit_log", 1)[1]
        self.assertNotIn(str(self.alvo), auditoria,
                         "o caminho do cupom nao pode entrar na auditoria")
        self.assertIn("'file_path', 'redacted'", auditoria)
        # last_purged_at do alvo DELETE_FILE passa a registrar a execucao.
        self.assertIn("UPDATE retention_policy SET last_purged_at = now()", sql)
        self.assertIn("table_name = 'staging_receipts'", sql)

    def test_alvo_fora_das_raizes_recusa_e_nao_apaga(self):
        fora = self.tmp / "fora.json"
        fora.write_text("{}")
        codigo, emitidos = self._rodar(str(fora), apply=True)
        self.assertEqual(1, codigo)
        self.assertTrue(fora.exists(), "arquivo fora das raizes foi apagado")
        self.assertFalse(any("UPDATE staging_receipts" in s for s in emitidos),
                         "recusa nao pode virar UPDATE")

    def test_dry_run_nao_apaga(self):
        codigo, emitidos = self._rodar(str(self.alvo), apply=False)
        self.assertEqual(0, codigo)
        self.assertTrue(self.alvo.exists())
        self.assertFalse(any("SET file_path = NULL" in s for s in emitidos))


if __name__ == "__main__":
    unittest.main()

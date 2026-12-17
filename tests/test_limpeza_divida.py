"""Limpeza da dívida técnica catalogada (noite 2026-12-16).

Prova estrutural do que saiu: as três funções órfãs não existem mais, o plano
duplicado de `criar_familias` virou um só, `kind_for` mora apenas no
`api_client` (as duas views o reexportam pelo cliente) e os oito imports sem
uso saíram.
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _funcoes(rel: str) -> set[str]:
    arvore = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    return {n.name for n in ast.walk(arvore)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _importados(rel: str) -> set[str]:
    arvore = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    nomes: set[str] = set()
    for n in ast.walk(arvore):
        if isinstance(n, ast.Import):
            nomes.update(a.asname or a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            nomes.update(a.asname or a.name for a in n.names)
    return nomes


class DividaRemovidaTests(unittest.TestCase):
    def test_orphan_functions_are_gone(self):
        self.assertNotIn("arquivos_do_repo", _funcoes("scripts/guard_dados_sensiveis.py"))
        self.assertNotIn("_month_key", _funcoes("frontend/shell/dashboard.py"))
        self.assertNotIn("_decision_result", _funcoes("frontend/shell/review_views.py"))

    def test_duplicated_plan_is_single_function(self):
        self.assertNotIn("plano_por_conexao", _funcoes("scripts/criar_familias.py"))
        self.assertIn("plano", _funcoes("scripts/criar_familias.py"))

    def test_kind_for_lives_only_in_api_client(self):
        self.assertNotIn("_kind_for", _funcoes("frontend/shell/compare_views.py"))
        self.assertNotIn("_kind_for", _funcoes("frontend/shell/store_views.py"))
        self.assertIn("kind_for", _funcoes("frontend/shell/api_client.py"))

    def test_unused_imports_are_gone(self):
        casos = [
            ("services/matcher.py", "unicodedata"),
            ("services/price_export.py", "Sequence"),
            ("services/synonyms.py", "Iterable"),
            ("scripts/carregar_brand.py", "defaultdict"),
            ("scripts/configurar_smtp.py", "ssl"),
            ("scripts/ingest_receipt.py", "Tuple"),
            ("frontend/shell/compare_views.py", "HttpResponse"),
            ("frontend/shell/urls.py", "page"),
        ]
        for rel, nome in casos:
            with self.subTest(arquivo=rel, import_=nome):
                self.assertNotIn(nome, _importados(rel), f"{rel} ainda importa {nome}")


if __name__ == "__main__":
    unittest.main()

"""Camada 1 do matching: expansão de abreviação (`synonyms`).

Nenhum PostgreSQL: o cursor é um dublê que devolve as linhas da tabela e guarda
a consulta feita. O que está em prova é o contrato da expansão — e o fato de ela
não existir quando a tabela está vazia.
"""
import importlib.util
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from services import synonyms

ROOT = Path(__file__).resolve().parents[1]


class FakeCursor:
    def __init__(self, linhas):
        self.linhas = linhas
        self.consultas = []

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, params=None):
        self.consultas.append((sql, params))

    def fetchall(self):
        return list(self.linhas)

    def fetchone(self):
        return self.linhas[0] if self.linhas else None

    def close(self):
        pass


class FakeConnection:
    def __init__(self, linhas):
        self.cur = FakeCursor(linhas)

    def cursor(self, **_kwargs):
        return self.cur


MAPA = {"maion": "maionese", "hellm": "hellmanns", "bisc": "biscoito"}


class LoadTests(unittest.TestCase):
    def test_terms_are_normalized_and_empty_pairs_are_ignored(self):
        conn = FakeConnection([
            ("MAION", "Maionese"),
            ("  hellm  ", "Hellmanns"),
            ("igual", "igual"),
            ("", "vazio"),
        ])
        mapa = synonyms.load(conn)
        self.assertEqual(mapa.get("maion"), "maionese")
        self.assertEqual(mapa.get("hellm"), "hellmanns")
        self.assertNotIn("igual", mapa, "par que não expande nada não entra")
        self.assertNotIn("", mapa)
        self.assertIn("SELECT term, expands_to FROM synonyms", conn.cur.consultas[0][0])

    def test_empty_table_means_no_expansion(self):
        self.assertEqual(synonyms.load(FakeConnection([])), {})
        self.assertEqual(synonyms.expand("maion hellmanns", {}), "maion hellmanns")
        self.assertEqual(synonyms.variants("maionese", {}), ["maionese"])

    def test_load_accepts_a_dict_cursor_from_a_caller(self):
        linhas = [{"term": "MAION", "expands_to": "Maionese"},
                  {"term": "HELLM", "expands_to": "Hellmanns"}]

        class DictCursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=None):
                pass

            def fetchall(self):
                return list(linhas)

        with patch.object(synonyms, "tuple_cursor", lambda conn: DictCursor()):
            mapa = synonyms.load(object())
        self.assertEqual(mapa, {"maion": "maionese", "hellm": "hellmanns"})


class ExpandTests(unittest.TestCase):
    def test_expand_replaces_only_known_tokens(self):
        self.assertEqual(synonyms.expand("maion hellmanns 500g", MAPA),
                         "maionese hellmanns 500g")
        self.assertEqual(synonyms.expand("bisc cream cracker", MAPA),
                         "biscoito cream cracker")

    def test_variants_carry_the_raw_expanded_and_contracted_forms(self):
        formas = synonyms.variants("maionese hellmanns", MAPA)
        self.assertIn("maionese hellmanns", formas)
        self.assertIn("maion hellmanns", formas, "a busca por palavra tem de achar a abreviação")

    def test_variants_expand_the_coupon_side_too(self):
        formas = synonyms.variants("maion hellmanns", MAPA)
        self.assertIn("maionese hellmanns", formas)

    def test_variants_respect_the_cap(self):
        mapa = {f"ab{i}": f"palavra{i}" for i in range(20)}
        texto = " ".join(f"palavra{i}" for i in range(20))
        self.assertLessEqual(len(synonyms.variants(texto, mapa)), synonyms.MAX_VARIANTS)

    def test_like_patterns_escape_wildcards(self):
        padroes = synonyms.like_patterns("100%_g", {}, lambda t: t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"))
        self.assertEqual(padroes, ["%100\\%\\_g%"])


class ApiSearchWiringTests(unittest.TestCase):
    """`_q_like_patterns` é o ponto onde a API liga a expansão na busca."""

    def setUp(self):
        import sys

        api_dir = str(ROOT / "api")
        if api_dir not in sys.path:
            sys.path.insert(0, api_dir)
        import main  # mesmo caminho de import da produção (cwd=api)

        self.main = main

    def test_patterns_expand_the_typed_word_into_the_abbreviation(self):
        conn = FakeConnection([("maion", "maionese")])
        padroes = self.main._q_like_patterns(conn, "Maionese")
        self.assertIn("%maionese%", padroes)
        self.assertIn("%maion%", padroes)

    def test_absent_query_stays_absent(self):
        self.assertIsNone(self.main._q_like_patterns(FakeConnection([]), None))


if __name__ == "__main__":
    unittest.main()

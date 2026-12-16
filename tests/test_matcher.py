#!/usr/bin/env python3
"""
Tests for `services/matcher.py` -- the automatic staging-line matcher.

Every test is a unit test: the database connection is mocked, so the suite
runs without Docker and without a live PostgreSQL. What is being pinned down:

* A valid GTIN in `presentation_identifiers` resolves to its presentation and
  product, with match_source=BARCODE and confidence=1.0.
* A normalized description in `presentation_sources` resolves with
  match_source=DESCRIPTION and confidence=0.9.
* A description that matches nothing returns match_source=NONE with NULL ids.
* A closed connection raises (the error propagates to the caller, which rolls
  back the transaction -- a matcher failure must never leave a half-matched
  receipt in staging).

Run:

    python -m unittest discover -s tests -p 'test_*.py'
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from services.matcher import match_staging_line, normalize_text  # noqa: E402


class FakeCursor:
    def close(self):
        """`tuple_cursor` fecha o cursor no fim do bloco, como o psycopg2 real."""

    """A minimal psycopg2 cursor mock.

    The matcher issues at most two queries per call: first the GTIN lookup,
    then the description lookup. The mock routes by SQL content, so each test
    controls exactly what the database would return. The GTIN lookup reads one
    row (`fetchone`); the description lookup reads the candidate set
    (`fetchall`), which the matcher only links when it resolves to a single
    presentation.
    """

    def __init__(self, gtin_row=None, desc_rows=None, name_rows=None, synonym_rows=None):
        self._gtin_row = gtin_row
        self._desc_rows = list(desc_rows or ())
        self._name_rows = list(name_rows or ())
        self._synonym_rows = list(synonym_rows or ())
        self._last_sql = ""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self._last_sql = sql

    def fetchone(self):
        if "presentation_identifiers" in self._last_sql:
            return self._gtin_row
        return None

    def fetchall(self):
        if "FROM synonyms" in self._last_sql:
            return list(self._synonym_rows)
        if "app.normalize_name(p.name)" in self._last_sql:
            return list(self._name_rows)
        return list(self._desc_rows)


class FakeConnection:
    """A minimal psycopg2 connection mock.

    `cursor()` returns a FakeCursor. When `closed` is True, cursor() raises
    ProgrammingError, simulating a connection that has been closed.
    """

    def __init__(self, gtin_row=None, desc_rows=None, closed=False,
                 name_rows=None, synonym_rows=None):
        self._gtin_row = gtin_row
        self._desc_rows = desc_rows
        self._name_rows = name_rows
        self._synonym_rows = synonym_rows
        self.closed = closed

    def cursor(self, **kwargs):
        # psycopg2 real aceita `cursor_factory`; o serviço pede tuplas.
        if self.closed:
            raise RuntimeError("connection closed")
        return FakeCursor(self._gtin_row, self._desc_rows,
                          self._name_rows, self._synonym_rows)


class TestNormalizeText(unittest.TestCase):
    def test_strips_accents(self):
        self.assertEqual(normalize_text("ÇA FÉ COM LEITE"), "ca fe com leite")

    def test_lowercases(self):
        self.assertEqual(normalize_text("ARROZ TIO JOAO"), "arroz tio joao")

    def test_collapses_whitespace(self):
        self.assertEqual(normalize_text("  CARNE   MOIDA  "), "carne moida")

    def test_empty_string(self):
        self.assertEqual(normalize_text(""), "")


class TestMatchByBarcode(unittest.TestCase):
    def test_valid_gtin_resolves_to_presentation(self):
        gtin_row = ("pres-uuid-1", "prod-uuid-1")
        conn = FakeConnection(gtin_row=gtin_row)
        result = match_staging_line(conn, raw_description="ARROZ 5KG",
                                    barcode="7891000412855")
        self.assertEqual(result.match_source, "BARCODE")
        self.assertEqual(result.presentation_id, "pres-uuid-1")
        self.assertEqual(result.product_id, "prod-uuid-1")
        self.assertEqual(result.confidence, 1.0)

    def test_no_gtin_falls_through_to_description(self):
        # No barcode provided -> the GTIN query returns None, description query
        # is the next step.
        # O cupom declara 1 kg: a apresentação do candidato tem de ser 1 kg.
        desc_row = ("pres-uuid-2", "prod-uuid-2", "FIXED", 1000, "G", None)
        conn = FakeConnection(gtin_row=None, desc_rows=[desc_row])
        result = match_staging_line(conn, raw_description="FEIJAO 1KG")
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(result.presentation_id, "pres-uuid-2")
        self.assertEqual(result.product_id, "prod-uuid-2")


class TestMatchByDescription(unittest.TestCase):
    def test_normalized_description_resolves(self):
        desc_row = ("pres-uuid-3", "prod-uuid-3", "FIXED", 500, "G", None)
        conn = FakeConnection(gtin_row=None, desc_rows=[desc_row])
        # Sem medida no cupom não há contradição: o candidato passa.
        result = match_staging_line(conn, raw_description="  CARNE   MOIDA  ")
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(result.presentation_id, "pres-uuid-3")
        self.assertEqual(result.product_id, "prod-uuid-3")
        self.assertEqual(result.confidence, 0.9)

    def test_exact_canonical_name_is_proposed_as_candidate(self):
        """Camada 3a: produto já existe com o mesmo nome e apresentação na unidade."""
        conn = FakeConnection(name_rows=[("pres-uuid-9", "prod-uuid-9", "FIXED", 500, "G", None)])
        result = match_staging_line(conn, raw_description="BROCOLIS NINJA PU UN",
                                    sale_unit="UN")
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(result.presentation_id, "pres-uuid-9")
        self.assertEqual(result.note.get("reason"), "exact_name")
        self.assertLess(result.confidence, 0.9, "nome não é tão forte quanto a frase aprendida")

    def test_exact_name_with_two_presentations_stays_undecided(self):
        conn = FakeConnection(name_rows=[("pres-1", "prod-1", "FIXED", 500, "G", None), ("pres-2", "prod-1", "FIXED", 1000, "G", None)])
        result = match_staging_line(conn, raw_description="BROCOLIS NINJA PU UN",
                                    sale_unit="UN")
        self.assertEqual(result.match_source, "NONE")
        self.assertEqual(result.note.get("reason"), "ambiguous_name")
        self.assertEqual(len(result.note.get("candidates")), 2)

    def test_candidate_whose_measure_contradicts_the_coupon_is_not_proposed(self):
        """Camada 4: cupom de 200 g não recebe proposta de apresentação de 500 g."""
        desc_row = ("pres-uuid-7", "prod-uuid-7", "FIXED", 500, "G", None)
        conn = FakeConnection(desc_rows=[desc_row])
        result = match_staging_line(conn, raw_description="BISCOITO SINTETICO 200 G",
                                    sale_unit="UN")
        self.assertEqual(result.match_source, "NONE")
        self.assertEqual(result.note.get("reason"), "measure_conflict")
        self.assertEqual(len(result.note.get("candidates")), 1)

    def test_candidate_with_the_same_measure_is_proposed(self):
        desc_row = ("pres-uuid-8", "prod-uuid-8", "FIXED", 200, "G", None)
        conn = FakeConnection(desc_rows=[desc_row])
        result = match_staging_line(conn, raw_description="BISCOITO SINTETICO 200 G",
                                    sale_unit="UN")
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(result.presentation_id, "pres-uuid-8")

    def test_barcode_wins_even_when_the_printed_measure_differs(self):
        """GTIN é identidade declarada: a medida do cupom não derruba o vínculo."""
        conn = FakeConnection(gtin_row=("pres-uuid-5", "prod-uuid-5"),
                              desc_rows=[("pres-uuid-6", "prod-uuid-6", "FIXED", 900, "G", None)])
        result = match_staging_line(conn, raw_description="PRODUTO 200 G",
                                    barcode="7891000100103")
        self.assertEqual(result.match_source, "BARCODE")
        self.assertEqual(result.presentation_id, "pres-uuid-5")

    def test_no_match_returns_none(self):
        conn = FakeConnection(gtin_row=None)
        result = match_staging_line(conn, raw_description="PRODUTO INEXISTENTE")
        self.assertEqual(result.match_source, "NONE")
        self.assertIsNone(result.product_id)
        self.assertIsNone(result.presentation_id)
        self.assertEqual(result.confidence, 0.0)

    def test_candidate_of_another_dimension_is_not_filtered_by_measure(self):
        from services.matcher import _medida_confere

        # Descrição em massa (2X500G), alvo pedido em UN: sem dimensão comum,
        # não há contradição — o filtro não descarta.
        self.assertTrue(_medida_confere("2X500G", "FIXED", 1, "UN"))

    def test_name_candidate_whose_measure_conflicts_returns_measure_conflict(self):
        conn = FakeConnection(
            name_rows=[("pres-uuid-10", "prod-uuid-10", "FIXED", 500, "G", None)]
        )
        result = match_staging_line(conn, raw_description="BISCOITO SINTETICO 200 G",
                                    sale_unit="UN")
        self.assertEqual(result.match_source, "NONE")
        self.assertEqual(result.note.get("reason"), "measure_conflict")
        self.assertEqual(
            [{"presentation_id": "pres-uuid-10", "product_id": "prod-uuid-10"}],
            result.note.get("candidates"),
        )


class TestErrorPropagation(unittest.TestCase):
    def test_closed_connection_raises(self):
        conn = FakeConnection(closed=True)
        with self.assertRaises(RuntimeError):
            match_staging_line(conn, raw_description="ARROZ", barcode="123")

    def test_connection_closed_does_not_swallow_error(self):
        # The matcher must NOT catch the error silently: the caller (ingest)
        # needs to know so it can roll back the transaction.
        conn = FakeConnection(closed=True)
        raised = False
        try:
            match_staging_line(conn, raw_description="FEIJAO")
        except RuntimeError:
            raised = True
        self.assertTrue(raised)


class TestMatchNoteVocabulary(unittest.TestCase):
    """O motivo do match mora em `note`, numa forma só: {"reason": ...}."""

    def test_barcode_declared_records_reason(self):
        conn = FakeConnection(gtin_row=("pres-uuid-1", "prod-uuid-1"))
        result = match_staging_line(conn, raw_description="ARROZ 5KG",
                                    barcode="7891000412855")
        self.assertEqual(result.match_source, "BARCODE")
        self.assertEqual(result.note, {"reason": "barcode_declared",
                                       "confidence": 1.0,
                                       "source_field": "gtin"})

    def test_description_records_confidence_in_note(self):
        conn = FakeConnection(gtin_row=None, desc_rows=[("pres-uuid-3", "prod-uuid-3", "FIXED", 500, "G", None)])
        result = match_staging_line(conn, raw_description="  CARNE   MOIDA  ")
        self.assertEqual(result.match_source, "DESCRIPTION")
        self.assertEqual(result.note, {"reason": "description", "confidence": 0.9})

    def test_no_match_records_reason(self):
        conn = FakeConnection(gtin_row=None)
        result = match_staging_line(conn, raw_description="PRODUTO INEXISTENTE")
        self.assertEqual(result.match_source, "NONE")
        self.assertEqual(result.note, {"reason": "no_match"})

    def test_barcode_candidate_from_store_code_has_no_confidence(self):
        # O declarado afirma identidade; o candidato não quantifica a incerteza.
        # Publicar 1.0 aqui faria uma tela ordenada por confiança ler o candidato
        # como certeza.
        conn = FakeConnection(gtin_row=("pres-uuid-9", "prod-uuid-9"))
        result = match_staging_line(conn, raw_description="ARROZ 5KG",
                                    barcode="7891000412855", barcode_source="store_code")
        self.assertEqual(result.match_source, "BARCODE")
        self.assertEqual(result.note, {"reason": "gtin_candidate_from_store_code",
                                       "source_field": "store_code",
                                       "validation": "gs1_mod10"})


if __name__ == "__main__":
    unittest.main()

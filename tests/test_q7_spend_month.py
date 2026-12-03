"""Q7: mês inválido é 422, não 500.

O regex de `end_month` aceita quatro dígitos quaisquer, então `0000-12` passava
e `date(0, 12, 1)` estourava `ValueError` fora de qualquer tratamento: a rota
`/spending/monthly` respondia 500 para um erro de entrada.
"""
import unittest

from fastapi import HTTPException

from test_api_catalog_options import load_app, Recorder


def parser():
    return load_app(Recorder())._parse_spend_month


class SpendMonthParsingTests(unittest.TestCase):
    def test_year_zero_is_a_client_error_not_a_crash(self):
        with self.assertRaises(HTTPException) as capturado:
            parser()("0000-12")
        self.assertEqual(capturado.exception.status_code, 422)

    def test_month_out_of_range_is_a_client_error(self):
        with self.assertRaises(HTTPException) as capturado:
            parser()("2026-13")
        self.assertEqual(capturado.exception.status_code, 422)

    def test_day_precision_is_still_refused(self):
        with self.assertRaises(HTTPException) as capturado:
            parser()("2026-10-01")
        self.assertEqual(capturado.exception.status_code, 422)

    def test_valid_month_returns_the_first_day(self):
        valor = parser()("2026-10")
        self.assertEqual((valor.year, valor.month, valor.day), (2026, 10, 1))

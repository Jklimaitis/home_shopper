#!/usr/bin/env python3
"""Leitura do PDF da NFC-e (services/nfce_pdf.py) — testes de unidade.

Os PDFs são sintéticos, gerados aqui com `pymupdf`, no mesmo formato que a
consulta resumida da SEFAZ imprime: um bloco de três linhas por item e um
rodapé de totais em colunas. Nenhuma nota real entra no repositório — tanto por
privacidade quanto porque o teste precisa controlar o valor impresso para poder
provar que a conferência morde.

O que se prova:

* nota que fecha é lida inteira (itens, chave, emissão, totais);
* soma das linhas diferente do total impresso **recusa** (não "conserta");
* desconto é lido e o a-pagar tem de fechar com ele;
* chave com dígito verificador errado recusa;
* arquivo que não é PDF e PDF sem camada de texto recusam com motivo;
* CPF/CNPJ do consumidor não é capturado pelo parser.
"""
from __future__ import annotations

import unittest
from decimal import Decimal
from pathlib import Path

import pymupdf

from services.nfce_pdf import NfcePdfError, parse_nfce_pdf

ROOT = Path(__file__).resolve().parent.parent


def _access_key(body: str = "3526011294884300010165004000060023109357029") -> str:
    """Completa a chave com o dígito verificador mod-11 calculado."""
    weights = [2, 3, 4, 5, 6, 7, 8, 9]
    total = sum(int(char) * weights[index % 8] for index, char in enumerate(reversed(body)))
    remainder = total % 11
    check = 0 if remainder in (0, 1) else 11 - remainder
    return body + str(check)


def _spaced(key: str) -> str:
    return " ".join(key[i:i + 4] for i in range(0, len(key), 4))


def _build_pdf(
    *,
    key: str,
    items: list[tuple[str, str, str, str, str]],
    qty_itens: int,
    valor_total: str,
    valor_a_pagar: str,
    desconto: str | None = None,
    valor_pago: str | None = None,
    consumer: str | None = None,
    only_image: bool = False,
    unit: str = "UN",
    inline_unit: bool = False,
) -> bytes:
    """Monta o PDF com o layout do impresso (rótulo à esquerda, valor à direita)."""
    document = pymupdf.open()
    page = document.new_page()
    if only_image:
        # Página com imagem e zero texto: o parser tem de recusar, não inventar.
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50))
        pixmap.set_rect(pixmap.irect, (200, 200, 200))
        page.insert_image(pymupdf.Rect(50, 50, 200, 200), pixmap=pixmap)
        return document.tobytes()

    y = 60

    def write(text: str, *, x: float = 50, dy: float = 11) -> None:
        nonlocal y
        page.insert_text((x, y), text, fontsize=8)
        y += dy

    write("LOJA DE TESTE LTDA", dy=13)
    write("CNPJ: 99.999.999/9999-99")

    for name, code, quantity, unit_price, line_total in items:
        write(f"{name} (Código: {code} )")
        write(f"Qtde.:{quantity}")
        if inline_unit:
            # Atacadão imprime unidade e valor unitário na mesma linha.
            write(f" UN: {unit} Vl. Unit.:   {unit_price}")
        else:
            write(f" UN: {unit}")
            write(f" Vl. Unit.:   {unit_price}")
        write("Vl. Total")
        write(line_total, dy=13)

    def write_row(label: str, value: str) -> None:
        nonlocal y
        page.insert_text((50, y), label, fontsize=8)
        page.insert_text((430, y), value, fontsize=8)
        y += 12

    write_row("Qtd. total de itens:", str(qty_itens))
    write_row("Valor total R$:", valor_total)
    if desconto is not None:
        write_row("Descontos R$:", desconto)
    write_row("Valor a pagar R$:", valor_a_pagar)
    if valor_pago is not None:
        write_row("Valor pago R$:", valor_pago)

    y += 8
    write("Emissão: 05/11/2026 10:32:00 - Via Consumidor")
    write("Chave de acesso:")
    write(_spaced(key))
    if consumer:
        write(consumer)
    return document.tobytes()


KEY = _access_key()


def _simple_pdf(**overrides) -> bytes:
    params = dict(
        key=KEY,
        items=[("ITEM UM", "123", "1", "10,00", "10,00"), ("ITEM DOIS", "456", "2", "5,50", "11,00")],
        qty_itens=2,
        valor_total="21,00",
        valor_a_pagar="21,00",
    )
    params.update(overrides)
    return _build_pdf(**params)


class NfcePdfParserTests(unittest.TestCase):
    def test_reads_items_key_and_totals(self):
        parsed = parse_nfce_pdf(_simple_pdf())

        self.assertEqual(parsed.access_key, KEY)
        payload = parsed.payload
        self.assertEqual(payload["store_cnpj"], "99999999999999")
        self.assertEqual(payload["store_name"], "LOJA DE TESTE LTDA")
        self.assertEqual(payload["issued_at"], "2026-11-05")
        self.assertEqual(payload["total_gross"], "21.00")
        self.assertEqual(payload["amount_paid"], "21.00")
        self.assertEqual(len(payload["items"]), 2)

        first = payload["items"][0]
        self.assertEqual(first["description_raw"], "ITEM UM")
        self.assertEqual(first["store_code"], "123")
        self.assertEqual(first["sale_unit"], "UN")
        self.assertEqual(Decimal(first["quantity"]), Decimal("1"))
        self.assertEqual(Decimal(first["unit_price"]), Decimal("10.00"))
        self.assertEqual(Decimal(first["line_total"]), Decimal("10.00"))
        self.assertTrue(any("chave de acesso" in check for check in parsed.checks))
        self.assertTrue(any("soma das linhas" in check for check in parsed.checks))

    def test_discount_is_read_and_must_reconcile(self):
        parsed = parse_nfce_pdf(
            _simple_pdf(
                items=[("ITEM UM", "123", "1", "30,00", "30,00")],
                qty_itens=1,
                valor_total="30,00",
                desconto="2,50",
                valor_a_pagar="27,50",
                valor_pago="27,50",
            )
        )
        payload = parsed.payload
        self.assertEqual(payload["discount_total"], "2.50")
        self.assertEqual(payload["amount_paid"], "27.50")
        self.assertTrue(any("desconto" in check for check in parsed.checks))

    def test_line_sum_that_does_not_match_the_printed_total_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            parse_nfce_pdf(
                _simple_pdf(
                    items=[("ITEM UM", "123", "1", "10,00", "10,00")],
                    qty_itens=1,
                    valor_total="99,00",
                    valor_a_pagar="99,00",
                )
            )
        self.assertIn("difere", str(ctx.exception))

    def test_item_count_divergent_from_footer_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            parse_nfce_pdf(_simple_pdf(qty_itens=5))
        self.assertIn("itens", str(ctx.exception))

    def test_access_key_with_wrong_check_digit_is_refused(self):
        bad = KEY[:-1] + str((int(KEY[-1]) + 1) % 10)
        with self.assertRaises(NfcePdfError) as ctx:
            parse_nfce_pdf(_simple_pdf(key=bad))
        self.assertIn("chave", str(ctx.exception).lower())

    def test_bytes_that_are_not_a_pdf_are_refused(self):
        with self.assertRaises(NfcePdfError):
            parse_nfce_pdf(b"isto nao e um pdf")

    def test_pdf_without_text_layer_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            parse_nfce_pdf(_simple_pdf(only_image=True))
        self.assertIn("camada de texto", str(ctx.exception))

    def test_reads_emitter_opaque_unit_label_verbatim(self):
        # Carrefour imprime `UN: un9` / `UN: kg9`: rótulo opaco do emissor,
        # não unidade de medida (ADR-0003 §4). O parser aceita e preserva.
        parsed = parse_nfce_pdf(_simple_pdf(unit="un9"))
        payload = parsed.payload
        self.assertEqual(len(payload["items"]), 2)
        self.assertEqual({item["sale_unit"] for item in payload["items"]}, {"UN9"})

        parsed_kg = parse_nfce_pdf(_simple_pdf(unit="kg9"))
        self.assertEqual(
            {item["sale_unit"] for item in parsed_kg.payload["items"]}, {"KG9"}
        )

    def test_reads_unit_and_price_on_the_same_printed_line(self):
        # Atacadão imprime `UN: UND8 Vl. Unit.: 0,3` numa linha só; o regex
        # antigo exigia quebra de linha entre unidade e valor unitário.
        parsed = parse_nfce_pdf(_simple_pdf(unit="UND8", inline_unit=True))
        payload = parsed.payload
        self.assertEqual(len(payload["items"]), 2)
        self.assertEqual({item["sale_unit"] for item in payload["items"]}, {"UND8"})
        self.assertEqual(payload["total_gross"], "21.00")
        self.assertEqual(payload["items"][0]["unit_price"], "10.00")

    def test_consumer_cpf_is_not_captured(self):
        parsed = parse_nfce_pdf(
            _simple_pdf(consumer="CPF: 000.000.000-00\nNome: CONSUMIDOR DE TESTE")
        )
        payload = parsed.payload
        serialized = repr(payload)
        self.assertNotIn("000.000.000-00", serialized)
        self.assertNotIn("00000000000", serialized)
        self.assertNotIn("CONSUMIDOR DE TESTE", serialized)
        # Nenhuma chave do payload fala de consumidor.
        self.assertFalse(any("consum" in key for key in payload))


if __name__ == "__main__":
    unittest.main()

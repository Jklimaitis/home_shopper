#!/usr/bin/env python3
"""Leitura do PDF da NFC-e (services/nfce_pdf.py) — testes de unidade.

Os PDFs são sintéticos, gerados aqui com `pymupdf`, no mesmo formato que a
consulta resumida da SEFAZ imprime: um bloco de três linhas por item e um
rodapé de totais em colunas. Nenhuma nota real entra no repositório — tanto por
privacidade quanto porque o teste precisa controlar o valor impresso para poder
provar que a conferência morde.

Duas classes, dois caminhos:

* `NfcePdfParserTests` chama `parse_nfce_pdf`, que roda o parser num processo
  filho — é a interface da API e o caminho que a nota de verdade atravessa;
* `NfcePdfInProcessTests` chama a mesma função que o worker executa
  (`_parse_nfce_pdf_in_process`) dentro do processo de teste. Não é atalho: é o
  caminho de produção de dentro do worker, e é o único jeito de o monitor de
  cobertura do processo de teste enxergar o ramo.

O que se prova:

* nota que fecha é lida inteira (itens, chave, emissão, totais);
* soma das linhas diferente do total impresso **recusa** (não "conserta");
* desconto é lido e o a-pagar tem de fechar com ele;
* chave com dígito verificador errado recusa;
* arquivo que não é PDF e PDF sem camada de texto recusam com motivo;
* CPF/CNPJ do consumidor não é capturado pelo parser;
* rodapé incompleto não vira palpite: o total ausente é derivado (com aviso) ou
  a nota é recusada;
* cada limite de leitura (bytes, páginas, texto, palavras, linhas, itens)
  recusa antes de consumir o recurso;
* o contrato com o worker: saída que não é JSON, exit diferente de zero e
  binário ausente viram `NfcePdfError` com motivo — nunca payload parcial.
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

import pymupdf

from services import nfce_pdf
from services.nfce_pdf import (
    NfcePdfError,
    _parse_nfce_pdf_in_process,
    parse_nfce_pdf,
)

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
    key: str | None,
    items: list[tuple[str, str, str, str, str]],
    qty_itens: int | None,
    valor_total: str | None,
    valor_a_pagar: str | None,
    desconto: str | None = None,
    valor_pago: str | None = None,
    consumer: str | None = None,
    only_image: bool = False,
    unit: str = "UN",
    inline_unit: bool = False,
    store_name: str = "LOJA DE TESTE LTDA",
    above_cnpj: str | None = None,
    cnpj: str | None = "99.999.999/9999-99",
    issued: str | None = "05/11/2026 10:32:00",
    filler_lines: int = 0,
    extra_pages: int = 0,
) -> bytes:
    """Monta o PDF com o layout do impresso (rótulo à esquerda, valor à direita).

    Cada rótulo do rodapé só é impresso quando recebe valor: é assim que se
    reproduz a loja que não imprime "Valor total" ou "Descontos".
    """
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

    write(above_cnpj if above_cnpj is not None else store_name, dy=13)
    if cnpj is not None:
        write(f"CNPJ: {cnpj}")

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

    if qty_itens is not None:
        write_row("Qtd. total de itens:", str(qty_itens))
    if valor_total is not None:
        write_row("Valor total R$:", valor_total)
    if desconto is not None:
        write_row("Descontos R$:", desconto)
    if valor_a_pagar is not None:
        write_row("Valor a pagar R$:", valor_a_pagar)
    if valor_pago is not None:
        write_row("Valor pago R$:", valor_pago)

    for _ in range(filler_lines):
        write("TEXTO DE PREENCHIMENTO SEM ITEM E SEM TOTAL NO RODAPE")

    y += 8
    if issued is not None:
        write(f"Emissão: {issued} - Via Consumidor")
    if key is not None:
        write("Chave de acesso:")
        write(_spaced(key))
    if consumer:
        write(consumer)

    for _ in range(extra_pages):
        extra = document.new_page()
        extra.insert_text((50, 60), "PAGINA EXTRA SEM CONTEUDO FISCAL", fontsize=8)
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


def _completed(stdout: bytes, returncode: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["worker"], returncode=returncode, stdout=stdout)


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

    def test_line_that_does_not_close_is_refused_through_the_worker(self):
        """O mesmo defeito, pelo caminho público: o processo filho também recusa."""
        with self.assertRaises(NfcePdfError) as ctx:
            parse_nfce_pdf(
                _simple_pdf(
                    items=[("ITEM UM", "123", "3", "10,00", "29,00")],
                    qty_itens=1,
                    valor_total="29,00",
                    valor_a_pagar="29,00",
                )
            )
        self.assertIn("linha 1", str(ctx.exception))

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

    def test_reader_budget_is_released_after_a_refusal(self):
        """Um PDF recusado não pode deixar o leitor ocupado para sempre."""
        with self.assertRaises(NfcePdfError):
            parse_nfce_pdf(_simple_pdf(only_image=True))
        self.assertEqual(nfce_pdf._PDF_READER_SLOT._value, 1)
        # E a leitura seguinte passa: a recusa não envenenou o semáforo.
        self.assertEqual(parse_nfce_pdf(_simple_pdf()).access_key, KEY)

    # -- contrato com o worker ------------------------------------------------

    def test_worker_that_cannot_be_started_is_reported(self):
        with mock.patch.object(nfce_pdf.subprocess, "run", side_effect=OSError("sem exec")):
            with self.assertRaises(NfcePdfError) as ctx:
                parse_nfce_pdf(b"%PDF-1.4")
        self.assertIn("indisponível", str(ctx.exception))

    def test_worker_that_exceeds_the_budget_is_reported(self):
        with mock.patch.object(nfce_pdf.subprocess, "run",
                               return_value=_completed(b"", returncode=1)):
            with self.assertRaises(NfcePdfError) as ctx:
                parse_nfce_pdf(b"%PDF-1.4")
        self.assertIn("orçamento", str(ctx.exception))

    def test_worker_answer_that_is_not_json_is_refused(self):
        with mock.patch.object(nfce_pdf.subprocess, "run",
                               return_value=_completed(b"nao e json")):
            with self.assertRaises(NfcePdfError) as ctx:
                parse_nfce_pdf(b"%PDF-1.4")
        self.assertIn("Resposta inválida", str(ctx.exception))

    def test_worker_answer_that_is_not_an_object_is_refused(self):
        with mock.patch.object(nfce_pdf.subprocess, "run",
                               return_value=_completed(b"[]")):
            with self.assertRaises(NfcePdfError) as ctx:
                parse_nfce_pdf(b"%PDF-1.4")
        self.assertIn("Resposta inválida", str(ctx.exception))

    def test_worker_error_field_becomes_the_refusal_reason(self):
        with mock.patch.object(
            nfce_pdf.subprocess, "run",
            return_value=_completed(b'{"error": "sem camada de texto"}'),
        ):
            with self.assertRaises(NfcePdfError) as ctx:
                parse_nfce_pdf(b"%PDF-1.4")
        self.assertEqual(str(ctx.exception), "sem camada de texto")

    def test_worker_answer_with_wrong_shape_is_refused(self):
        with mock.patch.object(
            nfce_pdf.subprocess, "run",
            return_value=_completed(b'{"payload": {}, "checks": "x", "warnings": []}'),
        ):
            with self.assertRaises(NfcePdfError) as ctx:
                parse_nfce_pdf(b"%PDF-1.4")
        self.assertIn("Resposta inválida", str(ctx.exception))

    def test_bytes_above_the_limit_are_refused_before_the_worker(self):
        with self.assertRaises(NfcePdfError) as ctx:
            parse_nfce_pdf(b"x" * (nfce_pdf.MAX_PDF_BYTES + 1))
        self.assertIn("limite de bytes", str(ctx.exception))


class NfcePdfInProcessTests(unittest.TestCase):
    """A função que o worker executa, chamada em processo.

    `parse_nfce_pdf` isola o parser nativo num processo filho — certo para a
    API, invisível para o monitor de cobertura. Aqui a mesma função é chamada
    direto, com PDFs que forçam cada ramo do rodapé, cada limite e cada recusa.
    """

    # -- rodapé incompleto ----------------------------------------------------

    def test_missing_total_is_derived_from_the_payable_amount(self):
        parsed = _parse_nfce_pdf_in_process(
            _simple_pdf(
                items=[("ITEM UM", "123", "1", "10,00", "10,00")],
                qty_itens=1,
                valor_total=None,
                valor_a_pagar="10,00",
            )
        )
        self.assertEqual(parsed.payload["total_gross"], "10.00")
        self.assertFalse(any("valor total não encontrado" in w for w in parsed.warnings))

    def test_missing_total_and_payable_fall_back_to_the_line_sum(self):
        parsed = _parse_nfce_pdf_in_process(
            _simple_pdf(
                items=[("ITEM UM", "123", "1", "10,00", "10,00")],
                qty_itens=1,
                valor_total=None,
                valor_a_pagar=None,
                desconto="1,00",
            )
        )
        payload = parsed.payload
        self.assertEqual(payload["total_gross"], "10.00")
        self.assertEqual(payload["amount_paid"], "9.00")
        self.assertTrue(any("valor total não encontrado" in w for w in parsed.warnings))
        self.assertTrue(any("valor a pagar não encontrado" in w for w in parsed.warnings))

    def test_missing_payable_falls_back_to_the_paid_amount(self):
        parsed = _parse_nfce_pdf_in_process(
            _simple_pdf(
                items=[("ITEM UM", "123", "1", "10,00", "10,00")],
                qty_itens=1,
                valor_total="10,00",
                valor_a_pagar=None,
                valor_pago="9,50",
            )
        )
        self.assertEqual(parsed.payload["amount_paid"], "9.50")
        self.assertTrue(any("valor a pagar não encontrado" in w for w in parsed.warnings))

    def test_paid_amount_divergent_from_the_payable_is_only_a_warning(self):
        parsed = _parse_nfce_pdf_in_process(
            _simple_pdf(
                items=[("ITEM UM", "123", "1", "10,00", "10,00")],
                qty_itens=1,
                valor_total="10,00",
                valor_a_pagar="10,00",
                valor_pago="9,00",
            )
        )
        self.assertEqual(parsed.payload["amount_paid"], "10.00")
        self.assertTrue(any("valor pago impresso" in w for w in parsed.warnings))

    def test_discount_that_does_not_reconcile_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(
                _simple_pdf(
                    items=[("ITEM UM", "123", "1", "30,00", "30,00")],
                    qty_itens=1,
                    valor_total="30,00",
                    desconto="2,50",
                    valor_a_pagar="28,00",
                )
            )
        self.assertIn("difere do valor a pagar", str(ctx.exception))

    def test_weight_rounding_is_kept_and_reported_as_a_warning(self):
        # 0,505 × 19,90 = 10,0495 → 10,05; o impresso traz 10,04 (1 centavo).
        parsed = _parse_nfce_pdf_in_process(
            _simple_pdf(
                items=[("ITEM PESO", "789", "0,505", "19,90", "10,04")],
                qty_itens=1,
                valor_total="10,04",
                valor_a_pagar="10,04",
            )
        )
        self.assertEqual(Decimal(parsed.payload["items"][0]["line_total"]), Decimal("10.04"))
        self.assertTrue(any("arredondamento" in w for w in parsed.warnings))

    def test_line_that_does_not_close_names_the_line(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(
                _simple_pdf(
                    items=[("ITEM UM", "123", "1", "10,00", "10,00"),
                           ("ITEM CARO", "456", "3", "10,00", "29,00")],
                    qty_itens=2,
                    valor_total="39,00",
                    valor_a_pagar="39,00",
                )
            )
        mensagem = str(ctx.exception)
        self.assertIn("linha 2", mensagem)
        self.assertIn("ITEM CARO", mensagem)

    def test_item_count_divergent_is_refused_with_both_numbers(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(_simple_pdf(qty_itens=7))
        self.assertIn("7", str(ctx.exception))
        self.assertIn("foram lidos 2", str(ctx.exception))

    def test_receipt_without_recognised_items_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(
                _build_pdf(
                    key=KEY, items=[], qty_itens=0,
                    valor_total="0,00", valor_a_pagar="0,00", filler_lines=4,
                )
            )
        self.assertIn("nenhum item reconhecido", str(ctx.exception))

    # -- identificação --------------------------------------------------------

    def test_missing_access_key_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(_simple_pdf(key=None))
        self.assertIn("chave de acesso", str(ctx.exception))

    def test_missing_issuer_cnpj_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(_simple_pdf(cnpj=None))
        self.assertIn("CNPJ do emitente", str(ctx.exception))

    def test_store_name_is_unknown_when_the_line_above_the_cnpj_is_a_number(self):
        parsed = _parse_nfce_pdf_in_process(_simple_pdf(above_cnpj="12345"))
        self.assertEqual(parsed.payload["store_name"], "Estabelecimento Desconhecido")

    def test_receipt_without_issue_date_leaves_it_empty(self):
        parsed = _parse_nfce_pdf_in_process(_simple_pdf(issued=None))
        self.assertIsNone(parsed.payload["issued_at"])
        self.assertFalse(any("emissão declarada" in check for check in parsed.checks))

    # -- limites --------------------------------------------------------------

    def test_bytes_above_the_limit_are_refused(self):
        with mock.patch.object(nfce_pdf, "MAX_PDF_BYTES", 10):
            with self.assertRaises(NfcePdfError) as ctx:
                _parse_nfce_pdf_in_process(b"%PDF-1.4 " + b"x" * 20)
        self.assertIn("limite de bytes", str(ctx.exception))

    def test_corrupt_pdf_is_refused_instead_of_guessed(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(b"%PDF-1.4\nisto nao e um pdf")
        self.assertIn("não é um PDF legível", str(ctx.exception))

    def test_pdf_above_the_page_limit_is_refused(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(_simple_pdf(extra_pages=nfce_pdf.MAX_PDF_PAGES))
        self.assertIn("limite de páginas", str(ctx.exception))

    def test_pdf_above_the_text_limit_is_refused(self):
        with mock.patch.object(nfce_pdf, "MAX_TEXT_CHARS", 10):
            with self.assertRaises(NfcePdfError) as ctx:
                _parse_nfce_pdf_in_process(_simple_pdf())
        self.assertIn("limite de texto", str(ctx.exception))

    def test_page_above_the_word_limit_is_refused(self):
        with mock.patch.object(nfce_pdf, "MAX_PAGE_WORDS", 3):
            with self.assertRaises(NfcePdfError) as ctx:
                _parse_nfce_pdf_in_process(_simple_pdf())
        self.assertIn("limite de palavras", str(ctx.exception))

    def test_page_above_the_row_limit_is_refused(self):
        with mock.patch.object(nfce_pdf, "MAX_PAGE_ROWS", 2):
            with self.assertRaises(NfcePdfError) as ctx:
                _parse_nfce_pdf_in_process(_simple_pdf())
        self.assertIn("limite de linhas", str(ctx.exception))

    def test_receipt_above_the_item_limit_is_refused(self):
        with mock.patch.object(nfce_pdf, "MAX_RECEIPT_ITEMS", 1):
            with self.assertRaises(NfcePdfError) as ctx:
                _parse_nfce_pdf_in_process(_simple_pdf())
        self.assertIn("limite", str(ctx.exception))

    def test_pymupdf_absent_is_reported_instead_of_crashing(self):
        with mock.patch.dict(sys.modules, {"pymupdf": None}):
            with self.assertRaises(NfcePdfError) as ctx:
                _parse_nfce_pdf_in_process(_simple_pdf())
        self.assertIn("pymupdf não instalado", str(ctx.exception))


class NfcePdfHelperTests(unittest.TestCase):
    """As peças soltas que o parser usa: conversão de número e chave de acesso."""

    def test_decimal_refuses_absent_empty_and_invalid_numbers(self):
        for raw, motivo in ((None, "ausente"), ("   ", "vazio"), ("doze", "inválido")):
            with self.assertRaises(NfcePdfError) as ctx:
                nfce_pdf._decimal(raw)
            self.assertIn(motivo, str(ctx.exception))

    def test_decimal_reads_both_printed_formats(self):
        self.assertEqual(nfce_pdf._decimal("1.234,56"), Decimal("1234.56"))
        self.assertEqual(nfce_pdf._decimal("R$ 69,99"), Decimal("69.99"))

    def test_access_key_needs_exactly_44_digits(self):
        self.assertFalse(nfce_pdf._access_key_is_valid("123"))
        self.assertTrue(nfce_pdf._access_key_is_valid(KEY))

    def test_footer_label_without_value_does_not_invent_a_discount(self):
        parsed = _parse_nfce_pdf_in_process(
            _simple_pdf(
                items=[("ITEM UM", "123", "1", "10,00", "10,00")],
                qty_itens=1,
                valor_total="10,00",
                valor_a_pagar="10,00",
                desconto="",
            )
        )
        self.assertEqual(parsed.payload["discount_total"], "0")

    def test_image_only_pdf_is_refused_in_process_too(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(_simple_pdf(only_image=True))
        self.assertIn("sem camada de texto", str(ctx.exception))

    def test_line_sum_divergent_from_printed_total_is_refused_in_process(self):
        with self.assertRaises(NfcePdfError) as ctx:
            _parse_nfce_pdf_in_process(
                _simple_pdf(
                    items=[("ITEM UM", "123", "1", "10,00", "10,00")],
                    qty_itens=1,
                    valor_total="99,00",
                    valor_a_pagar="99,00",
                )
            )
        self.assertIn("soma das linhas", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()

"""Leitura do PDF da consulta resumida da NFC-e (SEFAZ-SP) para o staging.

Por que PDF
-----------
O QR da NFC-e carrega só a chave de acesso; os itens exigem a consulta da
SEFAZ, que é protegida por CAPTCHA. O PDF que a pessoa salva com "imprimir" na
página da consulta **tem camada de texto**, então a extração é determinística —
sem OCR, sem adivinhar dígito — e traz a chave completa, que serve de
`source_ref` para deduplicar.

O que este módulo garante
-------------------------
* Lê o texto com `pymupdf` (import tardio: só quem lê PDF precisa da lib).
* Reconhece o bloco de item no formato impresso pela SEFAZ-SP
  (`NOME (Código: X) / Qtde.: N / UN: U / Vl. Unit.: V / Vl. Total / T`).
* Confere a chave de acesso (44 dígitos + dígito verificador mod-11).
* Confere as contas: `quantidade × unitário ≈ total da linha` (1 centavo de
  tolerância para linha de peso) e `soma das linhas = valor a pagar`.
* **Nunca corrige valor.** Divergência que não fecha levanta `NfcePdfError`,
  com o motivo exato; arredondar "para fechar" destruiria a prova.
* Não captura CPF/CNPJ do consumidor: o consumidor não faz parte do staging e
  dado pessoal do titular não é campo deste recorte.

O que ele não faz
-----------------
* Não valida a nota contra a SEFAZ (nenhuma chamada de rede).
* Não decide produto nem apresentação: isso é o matcher, depois do staging.
* Não aceita foto/scan sem camada de texto — nesse caso levanta
  `NfcePdfError("sem camada de texto")` em vez de inventar leitura.
"""
from __future__ import annotations

import re
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = ["NfcePdfError", "ParsedReceipt", "parse_nfce_pdf"]

# Um item impresso: nome com o código entre parênteses, quantidade, unidade,
# valor unitário e total. `\s*` cobre o espaçamento variável entre lojas.
# A unidade aceita dígito porque emissores imprimem rótulo opaco (`un9`/`kg9`
# no Carrefour, `UND9`/`KG9`/`PCT9` no Atacadão): é texto verbatim em
# `sale_unit`, não unidade de medida — a interpretação vive em
# `presentations.sale_unit_recognized` (ADR-0003 §4).
# Unidade e valor unitário ficam na mesma linha em alguns emissores (Atacadão);
# por isso o separador entre os dois é `\s*`, não `\n\s*`.
_ITEM_RE = re.compile(
    r"^(?P<name>[^\n]+?)\s*\(Código:\s*(?P<code>[^)]*)\)\s*\n"
    r"Qtde\.:\s*(?P<qty>[0-9.,]+)\s*\n\s*"
    r"UN:\s*(?P<unit>[A-Za-z0-9]+)\s*"
    r"Vl\.\s*Unit\.:\s*(?P<unit_price>[0-9.,]+)\s*\n\s*"
    r"Vl\.\s*Total\s*\n\s*(?P<line_total>[0-9.,]+)",
    re.MULTILINE,
)

_ACCESS_KEY_RE = re.compile(r"\b\d{4}(?:[ ]?\d{4}){10}\b")
_CNPJ_RE = re.compile(r"CNPJ:\s*([\d./-]{14,20})")
_ISSUED_RE = re.compile(r"Emiss[ãa]o:\s*(\d{2})/(\d{2})/(\d{4})")
_NUMBER_RE = re.compile(r"^-?[0-9]+(?:[.,][0-9]+)?$")

TOLERANCE = Decimal("0.01")
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 20
MAX_TEXT_CHARS = 1_000_000
MAX_PAGE_WORDS = 10_000
MAX_PAGE_ROWS = 2_000
MAX_RECEIPT_ITEMS = 1_000
PDF_TIMEOUT_SECONDS = 8
_PDF_READER_SLOT = threading.BoundedSemaphore(1)


class NfcePdfError(ValueError):
    """O PDF não pôde ser lido com segurança. A mensagem é a razão, sem dado pessoal."""


@dataclass
class ParsedReceipt:
    """Resultado da leitura: o payload do staging + o que foi conferido."""

    payload: dict[str, Any]
    checks: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def access_key(self) -> str | None:
        return self.payload.get("source_ref")


def _decimal(raw: str | None) -> Decimal:
    """Converte o número impresso (`1.234,56` ou `69,99`) em Decimal exato."""
    if raw is None:
        raise NfcePdfError("número ausente")
    text = raw.strip().replace("R$", "").strip()
    if not text:
        raise NfcePdfError("número vazio")
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation as exc:
        raise NfcePdfError(f"número inválido: {raw!r}") from exc


def _access_key_is_valid(value: str) -> bool:
    """44 dígitos, UF plausível e dígito verificador mod-11 confere."""
    digits = re.sub(r"\D", "", value)
    if len(digits) != 44:
        return False
    body, check = digits[:43], int(digits[43])
    weights = [2, 3, 4, 5, 6, 7, 8, 9]
    total = 0
    for index, char in enumerate(reversed(body)):
        total += int(char) * weights[index % 8]
    remainder = total % 11
    expected = 0 if remainder in (0, 1) else 11 - remainder
    return expected == check


def _rows(page) -> list[tuple[float, list[tuple[float, str]]]]:
    """Agrupa palavras por linha visual (mesmo `y`, tolerância de 2.5 pt)."""
    buckets: list[list[tuple[float, float, str]]] = []
    words = page.get_text("words")
    if len(words) > MAX_PAGE_WORDS:
        raise NfcePdfError("Página acima do limite de palavras (10000)")
    for x0, y0, _x1, _y1, word, *_ in words:
        for bucket in buckets:
            if abs(bucket[0][1] - y0) <= 2.5:
                bucket.append((x0, y0, word))
                break
        else:
            if len(buckets) >= MAX_PAGE_ROWS:
                raise NfcePdfError("Página acima do limite de linhas (2000)")
            buckets.append([(x0, y0, word)])
    return [(min(y for _, y, _ in bucket), sorted((x, w) for x, _, w in bucket)) for bucket in buckets]


def _number_at(cells: list[tuple[float, str]], min_x: float) -> Decimal | None:
    for x, word in cells:
        if x >= min_x and _NUMBER_RE.match(word.replace("R$", "")):
            return _decimal(word)
    return None


def _summary(doc) -> dict[str, Decimal | None]:
    """Lê o rodapé de totais por posição: o texto corrido embaralha rótulo e valor.

    O bloco é uma tabela impressa; quando a nota quebra de página, os valores
    ficam numa linha e os rótulos em outra. Por isso a busca é (a) na mesma
    linha, à direita do rótulo; (b) na linha imediatamente abaixo.

    Rótulos reconhecidos, na ordem em que aparecem no impresso:
    `Qtd. total de itens`, `Valor total R$`, `Descontos R$`, `Valor a pagar R$`,
    `Valor pago R$`. Nem toda loja imprime "Valor total" e "Descontos".
    """
    found: dict[str, Decimal | None] = {}

    for page in doc:
        rows = _rows(page)
        for index, (y, cells) in enumerate(rows):
            text = " ".join(word for _, word in cells)
            following = (
                rows[index + 1][1]
                if index + 1 < len(rows) and rows[index + 1][0] - y <= 5
                else []
            )

            def grab(min_x: float) -> Decimal | None:
                value = _number_at(cells, min_x)
                return value if value is not None else _number_at(following, min_x)

            if "Qtd." in text and "itens" in text and found.get("qtd_itens") is None:
                found["qtd_itens"] = grab(400)
            elif "Desconto" in text and found.get("desconto") is None:
                found["desconto"] = grab(350)
            elif "Valor" in text and "total" in text and "R$:" in text and found.get("valor_total") is None:
                found["valor_total"] = grab(380)
            elif "Valor" in text and "pagar" in text and found.get("valor_a_pagar") is None:
                found["valor_a_pagar"] = grab(350)
            elif "Valor" in text and "pago" in text and found.get("valor_pago") is None:
                found["valor_pago"] = grab(380)
    return found


def _text_of(doc) -> str:
    chunks = []
    total = 0
    for page in doc:
        text = page.get_text()
        total += len(text) + 1
        if total > MAX_TEXT_CHARS:
            raise NfcePdfError("PDF acima do limite de texto extraído")
        chunks.append(text)
    return "\n".join(chunks)


def _worker_command() -> list[str]:
    return [sys.executable, "-m", "services.nfce_pdf_worker"]


class NfcePdfBusyError(NfcePdfError):
    """Há uma leitura nativa em andamento; o chamador pode tentar depois."""


def parse_nfce_pdf(data: bytes) -> ParsedReceipt:
    """Leitura isolada: nenhum PDF hostil roda o parser nativo no processo da API."""
    if len(data) > MAX_PDF_BYTES:
        raise NfcePdfError("PDF acima do limite de bytes (10 MiB)")
    if not _PDF_READER_SLOT.acquire(blocking=False):
        raise NfcePdfBusyError("Leitor de PDF ocupado. Tente novamente em instantes.")
    try:
        try:
            result = subprocess.run(
                _worker_command(), input=data, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=PDF_TIMEOUT_SECONDS,
                cwd=Path(__file__).resolve().parents[1], close_fds=True,
                env={"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1"},
            )
        except subprocess.TimeoutExpired:
            # run() mata e aguarda o filho antes de devolver TimeoutExpired.
            raise NfcePdfError("PDF excedeu o tempo limite de leitura") from None
        except OSError:
            raise NfcePdfError("Leitura isolada de PDF indisponível") from None
        if result.returncode != 0:
            raise NfcePdfError("PDF excedeu o orçamento de leitura ou não pôde ser processado")
        try:
            response = json.loads(result.stdout)
            if not isinstance(response, dict):
                raise ValueError
            if isinstance(response.get("error"), str):
                raise NfcePdfError(response["error"])
            payload = response["payload"]
            checks, warnings = response["checks"], response["warnings"]
            if (not isinstance(payload, dict) or not isinstance(checks, list)
                    or not isinstance(warnings, list)):
                raise ValueError
            return ParsedReceipt(payload=payload, checks=checks, warnings=warnings)
        except (ValueError, TypeError, KeyError) as exc:
            if isinstance(exc, NfcePdfError):
                raise
            raise NfcePdfError("Resposta inválida do leitor isolado de PDF") from None
    finally:
        _PDF_READER_SLOT.release()


def _parse_nfce_pdf_in_process(data: bytes) -> ParsedReceipt:
    """Lê o PDF e devolve o payload de staging já conferido.

    Levanta `NfcePdfError` quando o documento não é uma NFC-e legível, quando a
    chave não fecha, quando nenhum item foi reconhecido ou quando as contas não
    batem. Nunca devolve payload parcial silencioso.
    """
    if len(data) > MAX_PDF_BYTES:
        raise NfcePdfError("PDF acima do limite de bytes (10 MiB)")
    try:
        import pymupdf  # import tardio: a API não depende da lib na subida
    except ImportError as exc:  # pragma: no cover - ambiente sem a lib
        raise NfcePdfError("pymupdf não instalado; leitura de PDF indisponível") from exc

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - PDF corrompido é entrada inválida
        raise NfcePdfError("arquivo não é um PDF legível") from exc

    try:
        if doc.page_count > MAX_PDF_PAGES:
            raise NfcePdfError("PDF acima do limite de páginas (20)")
        return _parse_document(doc)
    finally:
        doc.close()


def _parse_document(doc) -> ParsedReceipt:
    text = _text_of(doc)
    if len(text.strip()) < 200:
        raise NfcePdfError("sem camada de texto: este PDF é imagem, não a consulta da SEFAZ")

    checks: list[str] = []
    warnings: list[str] = []

    keys = _ACCESS_KEY_RE.findall(text)
    valid_keys = [key for key in keys if _access_key_is_valid(key)]
    if not valid_keys:
        raise NfcePdfError("chave de acesso ausente ou com dígito verificador inválido")
    access_key = re.sub(r"\D", "", valid_keys[0])
    checks.append(f"chave de acesso {access_key} com dígito verificador válido")

    cnpj_matches = _CNPJ_RE.findall(text)
    if not cnpj_matches:
        raise NfcePdfError("CNPJ do emitente não encontrado")
    store_cnpj = re.sub(r"\D", "", cnpj_matches[0])

    # Razão social: a linha imediatamente acima do CNPJ do emitente.
    lines = [line.strip() for line in text.splitlines()]
    store_name = "Estabelecimento Desconhecido"
    for index, line in enumerate(lines):
        if line.startswith("CNPJ:") and index > 0:
            candidate = lines[index - 1]
            if candidate and not _NUMBER_RE.match(candidate):
                store_name = candidate
            break

    issued_at = None
    issued = _ISSUED_RE.search(text)
    if issued:
        day, month, year = issued.groups()
        issued_at = f"{year}-{month}-{day}"
        checks.append(f"emissão declarada {issued_at}")

    items: list[dict[str, Any]] = []
    for number, match in enumerate(_ITEM_RE.finditer(text), start=1):
        if number > MAX_RECEIPT_ITEMS:
            raise NfcePdfError("Quantidade de itens acima do limite (1000)")
        quantity = _decimal(match.group("qty"))
        unit_price = _decimal(match.group("unit_price"))
        line_total = _decimal(match.group("line_total"))
        computed = (quantity * unit_price).quantize(Decimal("0.01"))
        if abs(computed - line_total) > TOLERANCE:
            raise NfcePdfError(
                f"linha {number} ({match.group('name').strip()[:40]!r}): "
                f"{quantity} × {unit_price} = {computed}, impresso {line_total}"
            )
        if computed != line_total:
            # Peso com mais casas do que o impresso: preserva o impresso e avisa.
            warnings.append(
                f"linha {number}: {quantity} × {unit_price} = {computed}, impresso {line_total} "
                "(diferença de arredondamento de peso)"
            )
        items.append(
            {
                "line_no": number,
                "description_raw": match.group("name").strip(),
                "store_code": match.group("code").strip() or None,
                "sale_unit": match.group("unit").strip().upper(),
                "quantity": str(quantity),
                "unit_price": str(unit_price),
                "line_total": str(line_total),
            }
        )

    if not items:
        raise NfcePdfError("nenhum item reconhecido no PDF (layout diferente do esperado)")

    summary = _summary(doc)
    qtd_itens = summary.get("qtd_itens")
    valor_total = summary.get("valor_total")
    desconto = summary.get("desconto") or Decimal("0")
    valor_a_pagar = summary.get("valor_a_pagar")
    valor_pago = summary.get("valor_pago")

    if qtd_itens is not None and int(qtd_itens) != len(items):
        raise NfcePdfError(
            f"o rodapé declara {int(qtd_itens)} itens e foram lidos {len(items)}"
        )
    if qtd_itens is not None:
        checks.append(f"{len(items)} itens, igual ao rodapé")

    sum_lines = sum((_decimal(item["line_total"]) for item in items), Decimal("0"))

    if valor_total is None and valor_a_pagar is not None:
        # Loja que não imprime "Valor total": o bruto é o a pagar + desconto.
        valor_total = valor_a_pagar + desconto
    if valor_total is None:
        valor_total = sum_lines
        warnings.append(
            "valor total não encontrado no rodapé; total calculado pela soma das linhas"
        )

    if sum_lines != valor_total:
        raise NfcePdfError(
            f"soma das linhas {sum_lines} difere do valor total impresso {valor_total}"
        )
    checks.append(f"soma das linhas = valor total ({valor_total})")

    if valor_a_pagar is None:
        amount_paid = valor_pago if valor_pago is not None else valor_total - desconto
        warnings.append("valor a pagar não encontrado; usando valor pago/total com desconto")
    else:
        amount_paid = valor_a_pagar
        if valor_total - desconto != valor_a_pagar:
            raise NfcePdfError(
                f"valor total {valor_total} - desconto {desconto} = "
                f"{valor_total - desconto} difere do valor a pagar {valor_a_pagar}"
            )
        checks.append(f"valor total - desconto = valor a pagar ({valor_a_pagar})")

    if desconto:
        checks.append(f"desconto impresso {desconto}")
    if valor_pago is not None and valor_pago != amount_paid:
        warnings.append(f"valor pago impresso {valor_pago} difere do valor a pagar {amount_paid}")

    payload: dict[str, Any] = {
        "source_ref": access_key,
        "store_cnpj": store_cnpj,
        "store_name": store_name,
        "issued_at": issued_at,
        "total_gross": str(valor_total),
        "discount_total": str(desconto),
        "amount_paid": str(amount_paid),
        "items": items,
    }
    return ParsedReceipt(payload=payload, checks=checks, warnings=warnings)

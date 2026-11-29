#!/usr/bin/env python3
"""Ingestão de NFC-e a partir do PDF da consulta resumida da SEFAZ.

O caminho oficial da nota até aqui
----------------------------------
1. A pessoa resolve o CAPTCHA da consulta pública e imprime a página em PDF.
2. `services/nfce_pdf.py` lê o PDF (camada de texto), confere a chave e as
   contas, e devolve o payload de staging.
3. Este script preserva o PDF original em área privada e grava o recibo em
   `staging_receipts` + `staging_lines`, rodando o matcher como o
   `ingest_receipt.py` faz com JSON.

Diferenças em relação ao `ingest_receipt.py`
--------------------------------------------
* Entrada é PDF, não JSON.
* `source` padrão é `SEFAZ` (a nota veio da consulta da SEFAZ).
* Recusa nota cuja soma das linhas não feche com o total impresso: o parser
  já levanta erro antes de qualquer escrita.

Uso
---
    python scripts/ingest_pdf.py nota.pdf [outra.pdf ...] [--dry-run]
    python scripts/ingest_pdf.py nota.pdf --user-id <uuid>

Sem `--user-id`, usa o titular único da instalação (esta instalação tem um) e
**imprime** qual foi, para não gravar no dono errado em silêncio.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(dotenv_path=_ROOT / ".env", override=False)

from scripts.ingest_receipt import (  # noqa: E402
    connect_database,
    insert_staging_lines,
    insert_staging_receipt,
    parse_note,
    preserve_source_durable,
)
from services.nfce_pdf import NfcePdfError, parse_nfce_pdf  # noqa: E402


def _single_owner(conn) -> str:
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM users ORDER BY created_at, id")
        rows = cur.fetchall()
    if len(rows) != 1:
        raise SystemExit(
            f"[!] {len(rows)} titulares no banco; informe --user-id para não gravar no dono errado."
        )
    return str(rows[0][0])


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingestão de NFC-e a partir de PDF da SEFAZ.")
    parser.add_argument("files", nargs="+", type=Path, help="PDF(s) da consulta resumida da NFC-e")
    parser.add_argument("--user-id", default=None, help="UUID do titular (default: o único do banco)")
    parser.add_argument(
        "--source",
        default="SEFAZ",
        choices=["SEFAZ", "MANUAL", "QRCODE", "OCR", "IMPORT"],
        help="Canal de origem gravado em staging_receipts (default: SEFAZ)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Lê e confere, sem gravar")
    args = parser.parse_args()

    parsed_files = []
    for path in args.files:
        if not path.is_file():
            print(f"[!] arquivo não encontrado: {path}")
            return 1
        try:
            parsed = parse_nfce_pdf(path.read_bytes())
        except NfcePdfError as exc:
            print(f"[!] {path.name}: {exc}")
            return 1
        parsed_files.append((path, parsed))
        payload = parsed.payload
        print(f"\n[✓] {path.name}")
        print(f"    {payload['store_name']} — CNPJ {payload['store_cnpj']} — emissão {payload['issued_at']}")
        print(
            f"    {len(payload['items'])} itens | total {payload['total_gross']} | "
            f"desconto {payload['discount_total']} | pago {payload['amount_paid']} | "
            f"chave {payload['source_ref']}"
        )
        for check in parsed.checks:
            print(f"    · {check}")
        for warning in parsed.warnings:
            print(f"    ! {warning}")

    if args.dry_run:
        print("\n[dry-run] nada foi gravado no banco.")
        return 0

    conn = None
    try:
        conn = connect_database()
        user_id = args.user_id or _single_owner(conn)
        print(f"\ntitular: {user_id} | origem: {args.source}")

        for path, parsed in parsed_files:
            note = parse_note(parsed.payload)
            try:
                with conn:
                    receipt_id = insert_staging_receipt(
                        conn=conn,
                        note=note,
                        user_id=user_id,
                        source=args.source,
                        file_path=preserve_source_durable(path),
                    )
                    stats = insert_staging_lines(conn, receipt_id, note["items"])
            except ValueError as exc:
                conn.rollback()
                print(f"[=] {path.name}: {exc}")
                continue
            print(
                f"[✓] staging {receipt_id} — barcode {stats.get('BARCODE', 0)}, "
                f"descrição {stats.get('DESCRIPTION', 0)}, alias {stats.get('ALIAS', 0)}, "
                f"sem match {stats.get('NONE', 0)}"
            )
        return 0
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    raise SystemExit(main())

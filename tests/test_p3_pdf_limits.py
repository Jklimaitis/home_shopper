"""P3: orçamentos do parser, com PDFs sintéticos e sem rede."""
import unittest
from unittest.mock import patch

import pymupdf
from services import nfce_pdf as parser
from test_nfce_pdf import _simple_pdf


class PdfUploadBoundaryTests(unittest.TestCase):
    def setUp(self):
        from test_api_catalog_options import load_app, Recorder
        self.api = load_app(Recorder())

    def file(self, data):
        from io import BytesIO
        from starlette.datastructures import UploadFile
        return UploadFile(BytesIO(data), filename="synthetic.pdf")

    def test_rejected_pdf_never_reaches_storage_or_database(self):
        from fastapi import HTTPException
        with pymupdf.open() as doc:
            for _ in range(21):
                doc.new_page()
            data = doc.tobytes()
        with patch.object(self.api, "_store_receipt_pdf") as store:
            with patch.object(self.api, "get_connection") as database:
                with self.assertRaises(HTTPException) as caught:
                    self.api.upload_receipt(self.file(data), user_id="00000000-0000-4000-8000-000000000001")
        self.assertEqual(caught.exception.status_code, 422)
        store.assert_not_called()
        database.assert_not_called()

    def test_busy_reader_returns_retryable_429_before_any_write(self):
        from fastapi import HTTPException
        parser._PDF_READER_SLOT.acquire()
        try:
            with patch.object(self.api, "_store_receipt_pdf") as store:
                with patch.object(self.api, "get_connection") as database:
                    with self.assertRaises(HTTPException) as caught:
                        self.api.upload_receipt(self.file(_simple_pdf()),
                                                user_id="00000000-0000-4000-8000-000000000001")
        finally:
            parser._PDF_READER_SLOT.release()
        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(caught.exception.headers["Retry-After"], "2")
        store.assert_not_called()
        database.assert_not_called()


class PdfBudgetTests(unittest.TestCase):
    def test_oversized_input_is_refused_before_opening(self):
        with patch.object(pymupdf, "open", side_effect=AssertionError("abriu entrada acima do limite")):
            with self.assertRaisesRegex(parser.NfcePdfError, "limite.*bytes"):
                parser.parse_nfce_pdf(b"%PDF" + b"0" * (10 * 1024 * 1024))

    def test_page_budget_is_checked_before_text_extraction(self):
        with pymupdf.open() as doc:
            for _ in range(21):
                doc.new_page()
            data = doc.tobytes()
        with self.assertRaisesRegex(parser.NfcePdfError, "páginas"):
            parser.parse_nfce_pdf(data)

    def test_cumulative_text_budget(self):
        from unittest.mock import Mock
        pages = [Mock(), Mock()]
        for page in pages:
            page.get_text.return_value = "ABCD"
        with patch.object(parser, "MAX_TEXT_CHARS", 6):
            with self.assertRaisesRegex(parser.NfcePdfError, "texto"):
                parser._text_of(pages)

    def test_word_budget_precedes_quadratic_grouping(self):
        from unittest.mock import Mock
        page = Mock()
        page.get_text.return_value = [(0, 0, 1, 1, "a"), (1, 0, 2, 1, "b"), (2, 0, 3, 1, "c")]
        with patch.object(parser, "MAX_PAGE_WORDS", 2):
            with self.assertRaisesRegex(parser.NfcePdfError, "palavras"):
                parser._rows(page)

    def test_row_budget(self):
        from unittest.mock import Mock
        page = Mock()
        page.get_text.return_value = [(0, y, 1, y + 1, "a") for y in (0, 10, 20)]
        with patch.object(parser, "MAX_PAGE_ROWS", 2):
            with self.assertRaisesRegex(parser.NfcePdfError, "linhas"):
                parser._rows(page)

    def test_item_budget(self):
        with pymupdf.open(stream=_simple_pdf(), filetype="pdf") as doc:
            with patch.object(parser, "MAX_RECEIPT_ITEMS", 1):
                with self.assertRaisesRegex(parser.NfcePdfError, "itens.*limite"):
                    parser._parse_document(doc)

    def test_document_is_closed_when_page_budget_rejects(self):
        from unittest.mock import Mock
        doc = Mock(page_count=21)
        with patch.object(pymupdf, "open", return_value=doc):
            with self.assertRaisesRegex(parser.NfcePdfError, "páginas"):
                parser._parse_nfce_pdf_in_process(b"%PDF")
        doc.close.assert_called_once_with()
        doc.get_text.assert_not_called()

    def test_hung_native_reader_is_killed_at_deadline(self):
        import sys
        command = [sys.executable, "-c", "import time; time.sleep(2)"]
        with patch.object(parser, "_worker_command", return_value=command, create=True):
            with patch.object(parser, "PDF_TIMEOUT_SECONDS", 0.05, create=True):
                with self.assertRaisesRegex(parser.NfcePdfError, "tempo limite"):
                    parser.parse_nfce_pdf(_simple_pdf())

    def test_worker_does_not_inherit_parent_environment(self):
        import os
        import sys
        command = [sys.executable, "-c",
                   "import os,json;print(json.dumps({'payload':{'leaked':'P3_SENTINEL' in os.environ},"
                   "'checks':[],'warnings':[]}))"]
        with patch.dict(os.environ, {"P3_SENTINEL": "synthetic"}):
            with patch.object(parser, "_worker_command", return_value=command, create=True):
                result = parser.parse_nfce_pdf(_simple_pdf())
        self.assertFalse(result.payload["leaked"])

    def test_worker_installs_hard_resource_budgets(self):
        import json
        import os
        import subprocess
        import sys
        command = [sys.executable, "-c",
                   "import resource,json;from services.nfce_pdf_worker import _resource_limits;"
                   "_resource_limits();print(json.dumps({'cpu':resource.getrlimit(resource.RLIMIT_CPU),"
                   "'memory':resource.getrlimit(resource.RLIMIT_AS)}))"]
        result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=5,
                                env={"PATH": os.defpath, "PYTHONNOUSERSITE": "1"})
        limits = json.loads(result.stdout)
        self.assertEqual(limits["cpu"], [4, 4])
        self.assertEqual(limits["memory"], [256 * 1024 * 1024, 256 * 1024 * 1024])

    def test_legitimate_pdf_remains_accepted(self):
        parsed = parser.parse_nfce_pdf(_simple_pdf())
        self.assertEqual(len(parsed.payload["items"]), 2)


class UploadLimitAlignmentTests(unittest.TestCase):
    """O teto do upload nao pode ser mais frouxo que o do parser.

    `MAX_UPLOAD_MB` e configuravel; o parser tem orcamento fixo. Sem alinhar,
    um arquivo entre os dois limites passa do 413 e vira 422 com uma mensagem
    que contradiz a configuracao do servidor.
    """

    def test_upload_limit_never_exceeds_parser_budget(self):
        import os
        from test_api_catalog_options import load_app, Recorder
        with patch.dict(os.environ, {"MAX_UPLOAD_MB": "50"}):
            api = load_app(Recorder())
        self.assertLessEqual(api.MAX_RECEIPT_BYTES, parser.MAX_PDF_BYTES)

"""Testes da tela de envio de nota em PDF (BFF), sem banco e sem rede.

O que se prova:

* o formulário é SSR, multipart, com CSRF e `no-store`;
* arquivo ausente, extensão errada e tamanho acima do teto são barrados **na
  tela**, sem chamada à API;
* sucesso leva para o detalhe da nota (303), com o id que a API devolveu;
* recusa de conteúdo (422) mostra o motivo **do servidor** — é ele que diz qual
  conta não fechou;
* nota repetida (409) e API fora (503) têm estados distintos;
* o arquivo viaja no corpo multipart e nada do conteúdo aparece no HTML.
"""
import io
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from . import api_client

PDF_BYTES = b"%PDF-1.4\n%conteudo sintetico de teste\n"
RECEIPT_ID = "7c9f4c1e-4a1d-4a54-9b0b-2f0a1d6e3b21"


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"], RECEIPT_MAX_MB=1)
class UploadReceiptViewTests(SimpleTestCase):
    def setUp(self):
        self.client = Client()

    def _file(self, name="consulta.pdf", content=PDF_BYTES):
        return SimpleUploadedFile(name, content, content_type="application/pdf")

    def test_get_renders_multipart_form_with_csrf(self):
        response = self.client.get(reverse("shell:upload"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "no-store")
        body = response.content.decode()
        self.assertIn('enctype="multipart/form-data"', body)
        self.assertIn("csrfmiddlewaretoken", body)
        self.assertIn('type="file"', body)

    def test_missing_file_is_rejected_without_calling_the_api(self):
        with mock.patch.object(api_client, "upload_receipt") as upload:
            response = self.client.post(reverse("shell:upload"), {})
        self.assertEqual(response.status_code, 422)
        self.assertIn("Escolha o arquivo", response.content.decode())
        upload.assert_not_called()

    def test_non_pdf_extension_is_rejected_without_calling_the_api(self):
        with mock.patch.object(api_client, "upload_receipt") as upload:
            response = self.client.post(
                reverse("shell:upload"), {"pdf": self._file(name="nota.txt")}
            )
        self.assertEqual(response.status_code, 415)
        upload.assert_not_called()

    def test_oversized_file_is_rejected_without_calling_the_api(self):
        big = b"%PDF-1.4" + b"0" * (1024 * 1024 + 10)
        with mock.patch.object(api_client, "upload_receipt") as upload:
            response = self.client.post(
                reverse("shell:upload"), {"pdf": self._file(content=big)}
            )
        self.assertEqual(response.status_code, 413)
        upload.assert_not_called()

    def test_success_redirects_to_the_receipt_detail(self):
        result = {"receipt_id": RECEIPT_ID, "store_name": "LOJA", "line_count": 3}
        with mock.patch.object(api_client, "upload_receipt", return_value=result) as upload:
            response = self.client.post(
                reverse("shell:upload"), {"pdf": self._file()}
            )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response["Location"], reverse("shell:review_detail", args=[RECEIPT_ID]))
        sent = upload.call_args.kwargs
        self.assertEqual(sent["filename"], "consulta.pdf")
        self.assertEqual(sent["content"], PDF_BYTES)

    def test_refusal_shows_the_server_reason(self):
        error = api_client.ApiInvalidRequest(
            "422", detail="soma das linhas 21.00 difere do valor total impresso 99.00"
        )
        with mock.patch.object(api_client, "upload_receipt", side_effect=error):
            response = self.client.post(reverse("shell:upload"), {"pdf": self._file()})
        self.assertEqual(response.status_code, 422)
        self.assertIn("difere do valor total", response.content.decode())

    def test_duplicate_receipt_is_409_with_a_pointer_to_the_queue(self):
        with mock.patch.object(
            api_client, "upload_receipt", side_effect=api_client.ApiConflict("409")
        ):
            response = self.client.post(reverse("shell:upload"), {"pdf": self._file()})
        self.assertEqual(response.status_code, 409)
        body = response.content.decode()
        self.assertIn("já está na fila", body)
        self.assertIn(reverse("shell:review"), body)

    def test_busy_reader_is_retryable_429_not_service_failure(self):
        error = api_client.ApiThrottled("429", detail="Leitor de PDF ocupado.", retry_after=2)
        with mock.patch.object(api_client, "upload_receipt", side_effect=error):
            response = self.client.post(reverse("shell:upload"), {"pdf": self._file()})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "2")
        self.assertIn("Leitor de PDF ocupado", response.content.decode())

    def test_api_down_is_503(self):
        with mock.patch.object(
            api_client, "upload_receipt", side_effect=api_client.ApiUnavailable("fora")
        ):
            response = self.client.post(reverse("shell:upload"), {"pdf": self._file()})
        self.assertEqual(response.status_code, 503)

    def test_upload_rejects_without_csrf_when_enforced(self):
        enforcing = Client(enforce_csrf_checks=True)
        with mock.patch.object(api_client, "upload_receipt") as upload:
            response = enforcing.post(
                reverse("shell:upload"), {"pdf": self._file()}
            )
        self.assertEqual(response.status_code, 403)
        upload.assert_not_called()

    def test_multipart_body_uses_a_random_boundary_and_the_file_field(self):
        """O corpo montado pelo cliente tem o campo `file` e boundary próprio."""
        import uuid as uuid_module

        with mock.patch.object(api_client, "_request", return_value={"receipt_id": RECEIPT_ID}) as request:
            api_client.upload_receipt(filename='no"ta\n.pdf', content=b"%PDF-1.4 teste")
        raw = request.call_args.kwargs["raw_body"]
        content_type = request.call_args.kwargs["content_type"]
        self.assertTrue(content_type.startswith("multipart/form-data; boundary="))
        boundary = content_type.split("boundary=", 1)[1]
        uuid_module.UUID(boundary)  # boundary aleatório, não fixo
        self.assertIn(b'name="file"; filename="nota.pdf"', raw)
        self.assertTrue(raw.startswith(f"--{boundary}".encode()))


@override_settings(SESSION_ENABLED=False, ALLOWED_HOSTS=["testserver"], PROGRESSIVE_LOADING=False)
class UploadEntryPointTests(SimpleTestCase):
    """O envio é alcançável pela fila de revisão (o menu segue com quatro telas)."""

    def test_review_queue_offers_the_upload_button(self):
        from unittest.mock import patch

        with patch("shell.review_views._queue_payload", return_value=[]):
            response = Client().get(reverse("shell:review"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn(reverse("shell:upload"), body)
        self.assertEqual(body.count('class="pill-tab'), 4, "a navegação mantém quatro pills")

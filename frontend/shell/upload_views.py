"""Tela 5 — envio da nota em PDF (consulta resumida da SEFAZ).

Fluxo da pessoa
---------------
1. abre o QR da nota, resolve o CAPTCHA e imprime a página em PDF;
2. escolhe o arquivo aqui;
3. o BFF envia para a API, que confere a chave e as contas e grava o staging;
4. a nota aparece na fila de revisão para conferir item por item.

Fronteira (P3 = A)
------------------
* o navegador nunca fala com a API: o arquivo vai do formulário para o
  processo do BFF e daí para a API, com o bearer da sessão;
* o arquivo não é gravado pelo BFF — a API o preserva em área privada, por
  hash, antes de gravar o staging;
* recusa com motivo (422) mostra o texto do servidor: é a razão exata (soma das
  linhas que não fecha, chave inválida, PDF sem camada de texto), não uma
  paráfrase.
"""
from __future__ import annotations

from django.conf import settings
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from . import api_client
from .views import SCREENS

__all__ = ["upload"]


def _no_store(response):
    response["Cache-Control"] = "no-store"
    return response


def _context(*, error: str = "", status_hint: str = "") -> dict:
    return {
        "page": {"label": "Enviar nota"},
        # A navegação continua com as quatro telas do desenho aprovado: enviar
        # é uma ação dentro de "revisar", alcançada pelo botão da fila.
        "screens": SCREENS,
        "current_screen": "review",
        "error": error,
        "status_hint": status_hint,
        "max_mb": settings.RECEIPT_MAX_MB,
    }


@require_http_methods(["GET", "POST"])
def upload(request):
    if request.method == "GET":
        return _no_store(render(request, "pages/upload_receipt.html", _context()))

    received = request.FILES.get("pdf")
    if received is None:
        return _no_store(
            render(request, "pages/upload_receipt.html",
                   _context(error="Escolha o arquivo PDF da consulta."), status=422)
        )
    if received.size > settings.RECEIPT_MAX_MB * 1024 * 1024:
        return _no_store(
            render(request, "pages/upload_receipt.html",
                   _context(error=f"O arquivo passa de {settings.RECEIPT_MAX_MB} MB."), status=413)
        )
    if not received.name.lower().endswith(".pdf"):
        return _no_store(
            render(request, "pages/upload_receipt.html",
                   _context(error="O arquivo precisa ser PDF (a consulta da SEFAZ salva em PDF)."), status=415)
        )

    try:
        result = api_client.upload_receipt(filename=received.name, content=received.read())
    except api_client.ApiInvalidRequest as exc:
        reason = exc.detail if isinstance(exc.detail, str) else "A nota não pôde ser lida."
        return _no_store(
            render(request, "pages/upload_receipt.html", _context(error=reason), status=422)
        )
    except api_client.ApiConflict:
        return _no_store(
            render(
                request,
                "pages/upload_receipt.html",
                _context(
                    error="Esta nota já está na fila de revisão (mesma chave de acesso).",
                    status_hint="Veja a fila para revisá-la.",
                ),
                status=409,
            )
        )
    except api_client.ApiThrottled as exc:
        reason = exc.detail if isinstance(exc.detail, str) else "Leitor ocupado. Tente novamente."
        response = _no_store(render(request, "pages/upload_receipt.html", _context(error=reason), status=429))
        if exc.retry_after:
            response["Retry-After"] = str(exc.retry_after)
        return response
    except api_client.ApiError:
        return _no_store(
            render(
                request,
                "pages/upload_receipt.html",
                _context(error="Serviço indisponível agora. Tente de novo em instantes."),
                status=503,
            )
        )

    receipt_id = result.get("receipt_id")
    if not isinstance(receipt_id, str) or not receipt_id:
        return _no_store(
            render(request, "pages/upload_receipt.html",
                   _context(error="A nota foi lida, mas a resposta veio sem identificador."), status=502)
        )

    response = HttpResponseRedirect(reverse("shell:review_detail", args=[receipt_id]))
    response.status_code = 303
    return _no_store(response)

#!/usr/bin/env python3
"""O worker isolado do PDF (`services/nfce_pdf_worker.py`) — o processo filho.

`ferramentas/medir_cobertura_servicos.py` (2026-12-12) mediu o miolo da API em
banco descartável: 87% dos comandos, e **0/22** em `nfce_pdf_worker.py` — o
único módulo em zero nos dois cenários. Nenhum teste tocava o processo que roda
o parser nativo de PDF, justamente o que recebe entrada hostil.

O contrato do worker é estreito, e é isso que se pina aqui:

* lê no máximo `MAX_PDF_BYTES + 1` do pipe e nunca escreve;
* imprime **uma linha** de JSON (`ensure_ascii`), nada de traceback;
* erro do parser vira `{"error": "..."}` com rc 0 (o pai traduz em exceção);
* estouro de orçamento (`MemoryError`/`RuntimeError`) vira mensagem fixa;
* qualquer outra falha é rc 1 com stdout vazio — falha fechado;
* os limites POSIX são 256 MiB de AS, 4 s de CPU, core e arquivo zerados; sem
  eles o worker não lê o PDF.

O PDF válido é sintético, no mesmo layout do impresso da SEFAZ (o teste de
`nfce_pdf` já usa esse formato). Nenhuma nota real entra no repositório.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import nfce_pdf  # noqa: E402
from services import nfce_pdf_worker as worker  # noqa: E402


def _access_key(body: str = "3526011294884300010165004000060023109357029") -> str:
    weights = [2, 3, 4, 5, 6, 7, 8, 9]
    total = sum(int(char) * weights[index % 8] for index, char in enumerate(reversed(body)))
    remainder = total % 11
    return body + str(0 if remainder in (0, 1) else 11 - remainder)


def _spaced(key: str) -> str:
    return " ".join(key[i:i + 4] for i in range(0, len(key), 4))


def _pdf() -> bytes:
    """Uma NFC-e mínima que fecha as contas, no layout do impresso."""
    document = pymupdf.open()
    page = document.new_page()
    y = 60

    def write(text: str, *, x: float = 50, dy: float = 11) -> None:
        nonlocal y
        page.insert_text((x, y), text, fontsize=8)
        y += dy

    write("LOJA DE TESTE LTDA", dy=13)
    write("CNPJ: 99.999.999/9999-99")
    for name, code, quantity, unit_price, line_total in [
        ("ITEM UM", "123", "1", "10,00", "10,00"),
        ("ITEM DOIS", "456", "2", "5,50", "11,00"),
    ]:
        write(f"{name} (Código: {code} )")
        write(f"Qtde.:{quantity}")
        write(" UN: UN")
        write(f" Vl. Unit.:   {unit_price}")
        write("Vl. Total")
        write(line_total, dy=13)

    def write_row(label: str, value: str) -> None:
        nonlocal y
        page.insert_text((50, y), label, fontsize=8)
        page.insert_text((430, y), value, fontsize=8)
        y += 12

    write_row("Qtd. total de itens:", "2")
    write_row("Valor total R$:", "21,00")
    write_row("Valor a pagar R$:", "21,00")
    y += 8
    write("Emissão: 05/11/2026 10:32:00 - Via Consumidor")
    write("Chave de acesso:")
    write(_spaced(_access_key()))
    return document.tobytes()


def _run_worker(data: bytes) -> subprocess.CompletedProcess:
    """Roda o worker como o pai roda: processo novo, ambiente mínimo, cwd na raiz."""
    return subprocess.run(
        [sys.executable, "-m", "services.nfce_pdf_worker"],
        input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=str(ROOT), timeout=60, close_fds=True,
        env={"PATH": os.defpath, "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1"},
    )


def _stdin(data: bytes):
    return types.SimpleNamespace(buffer=io.BytesIO(data))


class WorkerComoProcesso(unittest.TestCase):
    """O caminho de verdade: pipe de entrada, pipe de saída, rc."""

    def test_pdf_valido_volta_em_uma_linha_de_json_ascii(self):
        result = _run_worker(_pdf())
        self.assertEqual(result.returncode, 0, result.stderr.decode()[:400])
        # Uma linha só, ASCII: nada de acento cru, nada de log antes do JSON.
        self.assertEqual(result.stdout.count(b"\n"), 1)
        texto = result.stdout.decode("ascii").strip()
        resposta = json.loads(texto)
        self.assertEqual(set(resposta), {"payload", "checks", "warnings"})
        self.assertEqual(resposta["payload"]["store_cnpj"], "99999999999999")
        self.assertEqual(resposta["payload"]["total_gross"], "21.00")
        self.assertEqual(len(resposta["payload"]["items"]), 2)

    def test_arquivo_que_nao_e_pdf_volta_como_erro_legivel(self):
        result = _run_worker(b"isto nao e um pdf")
        self.assertEqual(result.returncode, 0)
        resposta = json.loads(result.stdout)
        self.assertEqual(set(resposta), {"error"})
        self.assertIn("PDF legível", resposta["error"])
        # O erro do parser é uma frase, não um traceback com caminho do servidor.
        self.assertNotIn(str(ROOT), result.stdout.decode("ascii"))

    def test_entrada_vazia_nao_inventa_payload(self):
        resposta = json.loads(_run_worker(b"").stdout)
        self.assertIn("error", resposta)
        self.assertNotIn("payload", resposta)

    def test_leitura_para_no_limite_de_bytes(self):
        # MAX+1 bytes: o worker para de ler no limite e recusa, em vez de
        # bufferizar o que o cliente mandou.
        gordo = b"\x00" * (nfce_pdf.MAX_PDF_BYTES + 1)
        result = _run_worker(gordo)
        self.assertEqual(result.returncode, 0)
        resposta = json.loads(result.stdout)
        self.assertEqual(resposta.get("error"), "PDF acima do limite de bytes (10 MiB)")


class WorkerEmProcesso(unittest.TestCase):
    """Os ramos que dependem de exceção: aqui o stdin/stdout é substituído."""

    def _chamar(self, data: bytes = b"qualquer", *, sem_limites: bool = False):
        """Chama `main()` com limites de recurso neutralizados.

        Aplicar RLIMIT_AS/RLIMIT_FSIZE no processo de teste quebraria a suíte:
        o mock registra e não aplica. Com `sem_limites`, o mock levanta — é o
        cenário "não há POSIX aqui".
        """
        saida = io.StringIO()
        registrado = []

        def setrlimit(limite, valor):
            if sem_limites:
                raise OSError("sem POSIX")
            registrado.append((limite, valor))

        with patch("resource.setrlimit", side_effect=setrlimit), \
                patch.object(sys, "stdin", _stdin(data)), \
                patch.object(sys, "stdout", saida):
            rc = worker.main()
        return rc, saida.getvalue(), registrado

    def test_erro_do_parser_vira_uma_frase(self):
        with patch.object(nfce_pdf, "_parse_nfce_pdf_in_process",
                          side_effect=nfce_pdf.NfcePdfError("soma das linhas nao fecha")):
            rc, saida, _ = self._chamar()
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(saida), {"error": "soma das linhas nao fecha"})

    def test_estouro_de_orcamento_tem_mensagem_fixa(self):
        for erro in (MemoryError(), RuntimeError("boom")):
            with self.subTest(erro=type(erro).__name__):
                with patch.object(nfce_pdf, "_parse_nfce_pdf_in_process", side_effect=erro):
                    rc, saida, _ = self._chamar()
                self.assertEqual(rc, 0)
                self.assertEqual(json.loads(saida), {"error": "PDF excedeu o orçamento de leitura"})

    def test_falha_inesperada_sai_1_sem_stdout(self):
        # Qualquer coisa que não seja erro do parser nem orçamento é rc 1 e
        # stdout vazio: o pai lê "não pôde ser processado", sem payload parcial.
        with patch.object(nfce_pdf, "_parse_nfce_pdf_in_process", side_effect=TypeError("bug")):
            rc, saida, _ = self._chamar()
        self.assertEqual(rc, 1)
        self.assertEqual(saida, "")

    def test_sem_limites_posix_falha_fechado(self):
        # O contrato é "não lê o PDF sem orçamento": se setrlimit falhar, rc 1.
        rc, saida, registrado = self._chamar(sem_limites=True)
        self.assertEqual((rc, saida, registrado), (1, "", []))

    def test_limites_de_recurso_sao_os_declarados(self):
        import resource as r

        _, _, registrado = self._chamar()
        self.assertEqual(registrado, [
            (r.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024)),
            (r.RLIMIT_CPU, (4, 4)),
            (r.RLIMIT_CORE, (0, 0)),
            (r.RLIMIT_FSIZE, (0, 0)),
        ])


class ContratoComOPai(unittest.TestCase):
    def test_pai_invoca_o_worker_pelo_modulo(self):
        # `parse_nfce_pdf` chama exatamente este processo; mudar o módulo sem
        # mudar o teste deixaria o parser nativo rodando no processo da API.
        self.assertEqual(nfce_pdf._worker_command(),
                         [sys.executable, "-m", "services.nfce_pdf_worker"])

    def test_pai_nao_herda_o_ambiente_do_servico(self):
        # O worker recebe PATH/LANG e nada mais: sem DB_PASSWORD, sem JWT_SECRET.
        capturado = {}

        def run(cmd, **kwargs):
            capturado.update(kwargs)
            return subprocess.CompletedProcess(cmd, 0, stdout=b'{"payload":{},"checks":[],"warnings":[]}',
                                               stderr=b"")

        with patch.object(nfce_pdf.subprocess, "run", side_effect=run):
            nfce_pdf.parse_nfce_pdf(_pdf())
        self.assertEqual(set(capturado["env"]), {"PATH", "LANG", "PYTHONNOUSERSITE"})
        self.assertTrue(capturado["close_fds"])
        self.assertEqual(Path(capturado["cwd"]), ROOT)


if __name__ == "__main__":
    unittest.main()

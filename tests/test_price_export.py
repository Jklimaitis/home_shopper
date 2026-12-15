"""Exportação do titular: formato, guarda de fórmula, cabeçalho e recorte.

Camada 1 (ASGI, banco stubado) para a rota; camada 2 pura para os serializadores.
O que está em prova: o arquivo é o do contrato, o recorte é o do token e o nome
de produto de terceiro não vira fórmula na planilha.
"""
import asyncio
import importlib.util
import json
import os
import sys
import types
import unittest
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"JWT_SECRET_KEY": os.urandom(32).hex(), "AUTH_PEPPER": os.urandom(8).hex()}
USER_ID = "1a1a1a1a-0000-4000-8000-000000000001"

sys.path.insert(0, str(ROOT))

from services import price_export  # noqa: E402


class FakeCursor:
    def __init__(self, owner):
        self.owner = owner

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, params=None):
        self.owner.consultas.append((sql, params))

    def fetchone(self):
        return {"total": self.owner.total}

    def __iter__(self):
        return iter(self.owner.linhas)

    def close(self):
        pass


class FakeConnection:
    def __init__(self, linhas=(), total=0):
        self.linhas = list(linhas)
        self.total = total
        self.consultas = []
        self.commits = 0
        self.closed = False

    def cursor(self, **_kwargs):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        pass

    def close(self):
        self.closed = True


class CountingConnection(FakeConnection):
    """Conta `rollback` para provar que a auditoria quebrada não deixa transação aberta."""

    def __init__(self, linhas=(), total=0):
        super().__init__(linhas, total)
        self.rollbacks = 0

    def rollback(self):
        self.rollbacks += 1


def linha_exemplo():
    return {
        "ref_date": date(2026, 10, 23),
        "produto": "manga tommy kg",
        "marca": None,
        "loja": "Sacolão Vila Carrão",
        "base_price": Decimal("0.00799000"),
        "base_unit": "G",
        "price_change_pct": Decimal("-11.12"),
        "observado_em": datetime(2026, 12, 2, 4, 17, tzinfo=timezone.utc),
    }


class SerializadorTests(unittest.TestCase):
    def test_csv_header_is_the_contract_order(self):
        self.assertEqual(
            price_export.csv_header(),
            "ref_date,produto,marca,loja,base_price,base_unit,price_change_pct,observado_em\n",
        )

    def test_csv_line_keeps_decimal_as_string_and_empty_brand(self):
        texto = price_export.csv_line(linha_exemplo())
        self.assertEqual(
            texto,
            "2026-10-23,manga tommy kg,,Sacolão Vila Carrão,0.00799000,G,-11.12,"
            "2026-12-02T04:17:00+00:00\n",
        )

    def test_formula_in_text_column_gets_the_apostrophe_guard(self):
        for perigoso in ("=1+1", "+SOMA(A1)", "-3", "@import"):
            with self.subTest(valor=perigoso):
                celula = price_export.csv_line({**linha_exemplo(), "produto": perigoso})
                self.assertIn("'" + perigoso, celula)

    def test_number_is_not_a_formula_and_keeps_the_minus(self):
        celula = price_export.csv_line({**linha_exemplo(), "price_change_pct": Decimal("-11.12")})
        self.assertIn(",-11.12,", celula)

    def test_comma_and_quotes_are_quoted_rfc4180(self):
        celula = price_export.csv_line({**linha_exemplo(), "loja": 'Mercado "Bom", Preço'})
        self.assertIn('"Mercado ""Bom"", Preço"', celula)

    def test_json_envelope_carries_total_and_string_decimals(self):
        corpo = json.loads(price_export.json_envelope(
            USER_ID, 1, None, None, [linha_exemplo()]))
        self.assertEqual(corpo["total"], 1)
        self.assertEqual(corpo["dados"][0]["base_price"], "0.00799000")
        self.assertIsNone(corpo["dados"][0]["marca"])
        self.assertEqual(corpo["unidade"]["preco"], "por unidade-base")

    def test_filename_carries_date_and_owner(self):
        nome = price_export.filename(USER_ID, "csv", date(2026, 12, 4))
        self.assertEqual(nome, "home-shopper-precos-2026-12-04-1a1a1a1a.csv")


class RotaTests(unittest.TestCase):
    def setUp(self):
        self.auth = self._auth()
        self.main = self._app(self.auth)

    def _auth(self):
        spec = importlib.util.spec_from_file_location("exp_auth", ROOT / "api/auth.py")
        modulo = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, SETTINGS, clear=True):
            spec.loader.exec_module(modulo)
        return modulo

    def _app(self, auth):
        database = types.ModuleType("database")
        setattr(database, "get_connection", lambda *a, **k: FakeConnection())
        setattr(database, "get_admin_connection", lambda *a, **k: FakeConnection())
        api_dir = str(ROOT / "api")
        if api_dir not in sys.path:
            sys.path.insert(0, api_dir)
        spec = importlib.util.spec_from_file_location("exp_main", ROOT / "api/main.py")
        modulo = importlib.util.module_from_spec(spec)
        with patch.dict("sys.modules", {"database": database, "auth": auth, "exp_main": modulo}):
            spec.loader.exec_module(modulo)
        return modulo

    def _get(self, caminho, token=None):
        headers = [(b"host", b"testserver")]
        if token:
            headers.append((b"authorization", ("Bearer " + token).encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET", "scheme": "http",
            "path": caminho.split("?")[0], "raw_path": caminho.split("?")[0].encode(),
            "query_string": (caminho.split("?", 1)[1].encode() if "?" in caminho else b""),
            "root_path": "", "headers": headers, "client": ("127.0.0.1", 1),
            "server": ("testserver", 80),
        }
        mensagens = []

        async def invoke():
            enviado = False

            async def receive():
                nonlocal enviado
                if not enviado:
                    enviado = True
                    return {"type": "http.request", "body": b"", "more_body": False}
                # Nunca desconecta: `StreamingResponse` cancela o corpo se receber
                # `http.disconnect`, e o teste leria resposta vazia.
                await asyncio.Event().wait()

            async def send(mensagem):
                mensagens.append(mensagem)

            await self.main.app(scope, receive, send)

        asyncio.run(invoke())
        inicio = next(m for m in mensagens if m["type"] == "http.response.start")
        corpo = b"".join(m.get("body", b"") for m in mensagens
                         if m["type"] == "http.response.body")
        return inicio["status"], dict(inicio["headers"]), corpo

    def test_without_token_is_401(self):
        status, _, _ = self._get("/export/price-refs")
        self.assertEqual(status, 401)

    def test_window_inverted_is_422_before_the_database(self):
        token = self.auth.create_access_token(USER_ID)
        status, _, corpo = self._get("/export/price-refs?de=2026-12-01&ate=2026-11-01", token)
        self.assertEqual(status, 422)
        self.assertIn(b"de nao pode ser depois de ate", corpo)

    def test_csv_answer_is_an_attachment_with_no_store(self):
        token = self.auth.create_access_token(USER_ID)
        with patch.object(self.main, "get_connection",
                          return_value=FakeConnection([linha_exemplo()], total=1)):
            status, headers, corpo = self._get("/export/price-refs?formato=csv", token)
        self.assertEqual(status, 200)
        self.assertIn(b"text/csv", headers[b"content-type"])
        self.assertTrue(headers[b"content-disposition"].startswith(b"attachment"))
        self.assertEqual(headers[b"cache-control"], b"no-store")
        self.assertTrue(corpo.startswith(price_export.csv_header().encode()))
        self.assertIn(b"manga tommy kg", corpo)

    def test_json_answer_has_the_envelope(self):
        token = self.auth.create_access_token(USER_ID)
        with patch.object(self.main, "get_connection",
                          return_value=FakeConnection([linha_exemplo()], total=1)):
            status, headers, corpo = self._get("/export/price-refs?formato=json", token)
        self.assertEqual(status, 200)
        self.assertIn(b"application/json", headers[b"content-type"])
        corpo = json.loads(corpo)
        self.assertEqual(corpo["total"], 1)
        self.assertEqual(corpo["dados"][0]["base_price"], "0.00799000")

    # ── Limites do formato e falhas de infraestrutura (comandos que o T-03
    #    deixou de fora: 11/15 em 2026-12-10) ────────────────────────────────

    def test_ndjson_e_um_json_por_linha_com_cabecalho(self):
        token = self.auth.create_access_token(USER_ID)
        with patch.object(self.main, "get_connection",
                          return_value=FakeConnection([linha_exemplo(), linha_exemplo()],
                                                      total=2)):
            status, headers, corpo = self._get("/export/price-refs?formato=ndjson", token)
        self.assertEqual(status, 200)
        self.assertIn(b"application/x-ndjson", headers[b"content-type"])
        self.assertTrue(headers[b"content-disposition"].endswith(b'.ndjson"'))
        linhas = corpo.decode("utf-8").splitlines()
        self.assertEqual(len(linhas), 3)  # cabeçalho + 2 registros
        cabecalho = json.loads(linhas[0])
        self.assertEqual(cabecalho["total"], 2)
        self.assertEqual(json.loads(linhas[1])["produto"], "manga tommy kg")

    def test_json_acima_de_cinco_mil_linhas_vira_ndjson(self):
        token = self.auth.create_access_token(USER_ID)
        with patch.object(self.main, "get_connection",
                          return_value=FakeConnection([linha_exemplo()], total=5001)):
            status, headers, corpo = self._get("/export/price-refs?formato=json", token)
        self.assertEqual(status, 200)
        self.assertIn(b"application/x-ndjson", headers[b"content-type"])
        self.assertTrue(headers[b"content-disposition"].endswith(b'.ndjson"'))
        self.assertEqual(len(corpo.decode("utf-8").splitlines()), 2)

    def test_janela_valida_e_repassada_ao_recorte(self):
        token = self.auth.create_access_token(USER_ID)
        conn = FakeConnection([linha_exemplo()], total=1)
        with patch.object(self.main, "get_connection", return_value=conn):
            status, _, corpo = self._get(
                "/export/price-refs?de=2026-11-01&ate=2026-12-01", token)
        self.assertEqual(status, 200)
        self.assertNotIn("de nao pode", corpo.decode("utf-8"))
        consultas = [(sql, params) for sql, params in conn.consultas]
        contagem = [params for sql, params in consultas if "count(*)" in sql]
        self.assertEqual(len(contagem), 1)
        self.assertEqual(contagem[0][1:], (date(2026, 11, 1), date(2026, 11, 1),
                                           date(2026, 12, 1), date(2026, 12, 1)))
        auditoria = [params for sql, params in consultas if "INSERT INTO audit_log" in sql]
        self.assertEqual(len(auditoria), 1)

    def test_falha_da_auditoria_nao_derruba_o_arquivo(self):
        token = self.auth.create_access_token(USER_ID)
        conn = CountingConnection([linha_exemplo()], total=1)
        with patch.object(self.main, "get_connection", return_value=conn), \
                patch("services.price_export.audit_export",
                      side_effect=psycopg2.Error("auditoria fora")):
            with self.assertLogs("home_shopper.api", level="WARNING") as logs:
                status, headers, corpo = self._get("/export/price-refs", token)
        self.assertEqual(status, 200)
        self.assertEqual(conn.rollbacks, 1)
        self.assertIn(b"manga tommy kg", corpo)
        self.assertTrue(any("sem linha de auditoria" in linha for linha in logs.output))

    def test_erro_inesperado_fecha_a_conexao_e_propaga(self):
        token = self.auth.create_access_token(USER_ID)
        conn = FakeConnection()
        with patch.object(self.main, "get_connection", return_value=conn), \
                patch("services.price_export.count_rows", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self._get("/export/price-refs", token)
        self.assertTrue(conn.closed)


class ContagemETiposTests(unittest.TestCase):
    """`count_rows` com cursor de tupla e os conversores fora do tipo esperado."""

    class _Cursor:
        def __init__(self, row):
            self.row = row

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def execute(self, sql, params=None):
            self.sql = sql

        def fetchone(self):
            return self.row

    class _Conn:
        def __init__(self, row):
            self.row = row

        def cursor(self, **_kwargs):
            return ContagemETiposTests._Cursor(self.row)

    def test_count_rows_accepts_a_plain_tuple_row(self):
        conn = self._Conn((7,))
        self.assertEqual(
            price_export.count_rows(conn, USER_ID, date(2026, 10, 1), date(2026, 10, 31)),
            7,
        )

    def test_non_decimal_and_non_date_values_become_text(self):
        self.assertEqual(price_export._decimal(7), "7")
        self.assertEqual(price_export._decimal("0,5"), "0,5")
        self.assertEqual(price_export._iso("2026-10-23"), "2026-10-23")

    def test_ndjson_header_carries_window_and_newline(self):
        cabecalho = price_export.ndjson_cabecalho(
            USER_ID, 2, date(2026, 10, 1), date(2026, 10, 31))
        self.assertTrue(cabecalho.endswith("\n"))
        corpo = json.loads(cabecalho)
        self.assertEqual(corpo["janela"], {"de": "2026-10-01", "ate": "2026-10-31"})
        self.assertEqual(corpo["total"], 2)
        self.assertEqual(corpo["titular"], {"id": USER_ID})

    def test_ndjson_stream_yields_header_then_one_json_per_row(self):
        conn = FakeConnection([linha_exemplo()], total=1)
        texto = "".join(price_export.stream(conn, USER_ID, None, None, 1, "ndjson"))
        linhas = texto.splitlines()
        self.assertEqual(len(linhas), 2)
        self.assertEqual(json.loads(linhas[0])["total"], 1)
        self.assertEqual(json.loads(linhas[1])["base_price"], "0.00799000")
        self.assertEqual(json.loads(linhas[1])["produto"], "manga tommy kg")
        self.assertTrue(conn.closed)


if __name__ == "__main__":
    unittest.main()

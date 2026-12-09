#!/usr/bin/env python3
"""Prova de integração da exportação LGPD contra banco com RLS ativa.

Por que este arquivo existe
---------------------------
`tests/test_price_export.py` prova o formato (camada pura) e a rota com banco
stubado. O defeito de 2026-12-04 só apareceu na medição de ponta a ponta: a
auditoria comita a própria transação e o `set_config('app.user_id', ..., true)`
é LOCAL à transação, então depois do commit a RLS devolvia zero linha e o CSV
saía só com cabeçalho — com a API respondendo 200 e o `total` da auditoria
dizendo N. Um dublê de banco não tem policy e não pega essa classe de defeito.

O que este arquivo prova, com dois titulares de verdade e a RLS ligada:

* o CSV de A não contém linha de B (recorte por titular, não por parâmetro);
* `audit_log` ganha exatamente 1 linha por exportação, com `total` igual ao
  número de linhas que o arquivo entregou — e sem o conteúdo;
* o stream reaplica o contexto do titular depois do commit da auditoria
  (a correção de `df5c2cf`), e o teste mostra o contexto perdido antes disso;
* pedir `user_id` de B com sessão de A devolve zero linha: o parâmetro não
  escala o recorte, a policy é que decide;
* janela `de`/`ate` corta igual nos dois lados (contagem e stream).

Requer `HS_EXPORT_TEST_DSN` apontando para um banco `hs_export_test_*` com a
cadeia `db/*.sql` aplicada. Banco próprio de propósito: `audit_log` é contado
por diferença e não pode dividir espaço com as outras classes de integração.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
import unittest
import uuid
from datetime import date
from pathlib import Path
from unittest.mock import patch

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
API_DIR = ROOT / "api"
sys.path.insert(0, str(ROOT))

DSN_ENV = "HS_EXPORT_TEST_DSN"
DB_PREFIX = "hs_export_test_"
APP_ROLE_PASSWORD = "ci_export_test"

USUARIO_A = uuid.UUID("0e0e0e0e-0000-4000-8000-0000000000a1")
USUARIO_B = uuid.UUID("0e0e0e0e-0000-4000-8000-0000000000b2")

LOJA_A = uuid.UUID("0e1e1e1e-0000-4000-8000-0000000000a1")
LOJA_B = uuid.UUID("0e1e1e1e-0000-4000-8000-0000000000b2")

PRODUTO_A_ANTIGO = uuid.UUID("0e2e2e2e-0000-4000-8000-0000000000a1")
PRODUTO_A_RECENTE = uuid.UUID("0e2e2e2e-0000-4000-8000-0000000000a2")
PRODUTO_B = uuid.UUID("0e2e2e2e-0000-4000-8000-0000000000b2")

NOME_A_ANTIGO = "CAFE SINTETICO EXPORTACAO A"
NOME_A_RECENTE = "ARROZ SINTETICO EXPORTACAO A"
NOME_B = "FEIJAO SINTETICO DO OUTRO TITULAR B"
NOME_LOJA_B = "Mercado Sintetico Export B"


def _import_like_production(name: str):
    """Importa `api/<name>.py` do mesmo jeito que o uvicorn faz."""
    if str(API_DIR) not in sys.path:
        sys.path.insert(0, str(API_DIR))
    return importlib.import_module(name)


class ExportacaoContraRlsTests(unittest.TestCase):
    """Dois titulares, RLS ligada, o caminho real da rota de exportação."""

    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")

        admin = psycopg2.connect(cls.dsn)
        with admin.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            admin.close()
            raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")

        parsed = psycopg2.extensions.parse_dsn(cls.dsn)
        admin_user = parsed.get("user", "home_shopper")
        admin_password = parsed.get("password", "")

        cls.settings = {
            "JWT_SECRET_KEY": os.urandom(32).hex(),
            "AUTH_PEPPER": os.urandom(12).hex(),
            "DB_APP_USER": "hs_app",
            "DB_APP_PASSWORD": APP_ROLE_PASSWORD,
            "DB_USER": admin_user,
            "DB_PASSWORD": admin_password,
            "DB_NAME": db,
            "DB_HOST": parsed.get("host", "127.0.0.1"),
            "DB_PORT": str(parsed.get("port", 5432)),
        }

        with admin:
            with admin.cursor() as cur:
                # Senha do papel da aplicação: concessão do banco descartável,
                # a mesma que a CI faz para as provas de RLS.
                cur.execute(f"ALTER ROLE hs_app PASSWORD '{APP_ROLE_PASSWORD}'")

                cur.execute(
                    """
                    INSERT INTO users (id, email, name, email_verified_at)
                    VALUES (%s, %s, 'Titular A da exportacao', now()),
                           (%s, %s, 'Titular B da exportacao', now())
                    ON CONFLICT (id) DO UPDATE SET email_verified_at = now()
                    """,
                    (str(USUARIO_A), f"export-a-{USUARIO_A.hex}@example.invalid",
                     str(USUARIO_B), f"export-b-{USUARIO_B.hex}@example.invalid"),
                )
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES (%s, 'Mercado Sintetico Export A', '99333333000193', '3550308'),
                           (%s, %s, '99444444000194', '3550308')
                    ON CONFLICT (cnpj) DO NOTHING
                    """,
                    (str(LOJA_A), str(LOJA_B), NOME_LOJA_B),
                )
                cur.execute(
                    """
                    INSERT INTO products (id, name, base_unit, category_id)
                    VALUES (%s, %s, 'G', NULL),
                           (%s, %s, 'G', NULL),
                           (%s, %s, 'G', NULL)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (str(PRODUTO_A_ANTIGO), NOME_A_ANTIGO,
                     str(PRODUTO_A_RECENTE), NOME_A_RECENTE,
                     str(PRODUTO_B), NOME_B),
                )
                cur.execute(
                    """
                    INSERT INTO price_refs
                        (user_id, product_id, store_id, ref_date, base_price, base_unit)
                    VALUES (%s, %s, %s, '2026-10-01', 0.03590000, 'G'),
                           (%s, %s, %s, '2026-10-20', 0.02890000, 'G'),
                           (%s, %s, %s, '2026-10-10', 0.01230000, 'G')
                    ON CONFLICT (user_id, product_id, store_id, ref_date) DO NOTHING
                    """,
                    (str(USUARIO_A), str(PRODUTO_A_ANTIGO), str(LOJA_A),
                     str(USUARIO_A), str(PRODUTO_A_RECENTE), str(LOJA_A),
                     str(USUARIO_B), str(PRODUTO_B), str(LOJA_B)),
                )
                # O banco é só desta classe, mas a limpeza de uma execução
                # anterior interrompida não pode virar auditoria duplicada.
                cur.execute(
                    "DELETE FROM audit_log WHERE user_id IN (%s, %s)",
                    (str(USUARIO_A), str(USUARIO_B)),
                )
        admin.close()

        with patch.dict(os.environ, cls.settings, clear=False):
            cls.database = _import_like_production("database")
            cls.main = _import_like_production("main")
            from services import price_export  # noqa: F401  (import a frio, como a rota)

        cls.admin = psycopg2.connect(cls.dsn)
        cls.admin.autocommit = True
        cls.price_export = price_export

    @classmethod
    def tearDownClass(cls):
        # Devolve as conexões do pool antes do container descartável sumir.
        cls.database.close_pool()
        if getattr(cls, "admin", None) is not None:
            cls.admin.close()

    # ─── utilidades ──────────────────────────────────────────────────────

    def _exportar(self, user_id, **kwargs):
        """Chama a rota real e consome o corpo do streaming."""
        with patch.dict(os.environ, self.settings, clear=False):
            resposta = self.main.export_price_refs(user_id=str(user_id), **kwargs)

        async def coletar():
            partes = []
            async for pedaco in resposta.body_iterator:
                partes.append(pedaco.encode("utf-8") if isinstance(pedaco, str) else pedaco)
            return b"".join(partes)

        return asyncio.run(coletar()), resposta

    def _linhas_de_dados(self, corpo: bytes) -> list[str]:
        texto = corpo.decode("utf-8")
        return [linha for linha in texto.splitlines()[1:] if linha.strip()]

    def _auditoria(self, user_id):
        with self.admin.cursor() as cur:
            cur.execute(
                "SELECT operation, table_name, record_id, after_data, occurred_at"
                "  FROM audit_log WHERE user_id = %s ORDER BY id",
                (str(user_id),),
            )
            return cur.fetchall()

    def _auditoria_antes(self):
        return {str(u): len(self._auditoria(u)) for u in (USUARIO_A, USUARIO_B)}

    # ─── provas ──────────────────────────────────────────────────────────

    def test_csv_do_titular_nao_carrega_linha_do_outro(self):
        """O recorte é do token: nome de produto e loja de B não aparecem."""
        corpo, _ = self._exportar(USUARIO_A, formato="csv")

        texto = corpo.decode("utf-8")
        self.assertTrue(texto.startswith(",".join(self.price_export.CSV_COLUMNS)))
        self.assertIn(NOME_A_ANTIGO, texto)
        self.assertIn(NOME_A_RECENTE, texto)
        self.assertNotIn(NOME_B, texto)
        self.assertNotIn(NOME_LOJA_B, texto)
        self.assertEqual(len(self._linhas_de_dados(corpo)), 2)

    def test_auditoria_tem_uma_linha_por_exportacao_com_o_total_do_arquivo(self):
        """Uma exportação = uma linha de auditoria; total é o contado, sem conteúdo."""
        antes = self._auditoria_antes()
        corpo, _ = self._exportar(USUARIO_A, formato="csv")
        depois = self._auditoria_antes()

        self.assertEqual(depois[str(USUARIO_A)] - antes[str(USUARIO_A)], 1)
        self.assertEqual(depois[str(USUARIO_B)], antes[str(USUARIO_B)],
                         "exportação de A não pode gravar auditoria em nome de B")

        linhas = self._linhas_de_dados(corpo)
        registro = self._auditoria(USUARIO_A)[-1]
        self.assertEqual(registro[0], "INSERT")
        self.assertEqual(registro[1], "price_export")
        self.assertIsNone(registro[2], "auditoria de exportação não tem record_id")
        self.assertEqual(set(registro[3]), {"de", "ate", "total", "formato"})
        self.assertEqual(registro[3]["total"], len(linhas))
        self.assertEqual(registro[3]["formato"], "csv")
        # O conteúdo do arquivo nunca vai para a auditoria.
        self.assertNotIn(NOME_A_ANTIGO, json.dumps(registro[3]))

    def test_stream_reaplica_o_contexto_depois_do_commit_da_auditoria(self):
        """A correção de `df5c2cf`: sem o set_config no stream, o CSV vem vazio."""
        with patch.dict(os.environ, self.settings, clear=False):
            conn = self.database.get_connection(str(USUARIO_A))
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT set_config('app.user_id', %s, true)", (str(USUARIO_A),))
                self.price_export.audit_export(conn, str(USUARIO_A), None, None, 2, "csv")

                # O commit da auditoria encerra a transação e o set LOCAL morre
                # junto: é exatamente o estado que zerava o arquivo.
                with conn.cursor() as cur:
                    cur.execute("SELECT current_setting('app.user_id', true) AS ctx")
                    contexto = cur.fetchone()["ctx"]
                self.assertIn(contexto, (None, ""),
                              "o contexto local devia ter morrido no commit da auditoria")

                corpo = "".join(self.price_export.stream(
                    conn, str(USUARIO_A), None, None, 2, "csv"))
            finally:
                conn.close()

        self.assertEqual(len(self._linhas_de_dados(corpo.encode("utf-8"))), 2,
                         "o stream não reaplicou o app.user_id: arquivo sairia só com cabeçalho")

    def test_parametro_de_outro_titular_nao_escala_o_recorte(self):
        """Sessão de A pedindo o recorte de B recebe zero linha — a policy decide."""
        with patch.dict(os.environ, self.settings, clear=False):
            conn = self.database.get_connection(str(USUARIO_A))
            try:
                total_a = self.price_export.count_rows(conn, str(USUARIO_A), None, None)
                total_b = self.price_export.count_rows(conn, str(USUARIO_B), None, None)
                linhas_b = list(self.price_export.iter_rows(conn, str(USUARIO_B), None, None))
            finally:
                conn.close()

        self.assertEqual(total_a, 2)
        self.assertEqual(total_b, 0)
        self.assertEqual(linhas_b, [])

    def test_janela_corta_contagem_e_arquivo_do_mesmo_jeito(self):
        """`de`/`ate` é inclusivo e vale nos dois lados; a auditoria segue o total."""
        corpo, _ = self._exportar(USUARIO_A, formato="csv", de=date(2026, 10, 15))

        texto = corpo.decode("utf-8")
        linhas = self._linhas_de_dados(corpo)
        self.assertEqual(len(linhas), 1)
        self.assertIn(NOME_A_RECENTE, texto)
        self.assertNotIn(NOME_A_ANTIGO, texto)
        self.assertEqual(self._auditoria(USUARIO_A)[-1][3]["total"], 1)
        registro = self._auditoria(USUARIO_A)[-1]
        self.assertEqual(registro[3]["de"], "2026-10-15")

    def test_json_entrega_o_mesmo_recorte_e_o_mesmo_total(self):
        corpo, resposta = self._exportar(USUARIO_A, formato="json")

        pacote = json.loads(corpo)
        self.assertEqual(resposta.media_type, "application/json")
        self.assertEqual(pacote["total"], 2)
        self.assertEqual(len(pacote["dados"]), 2)
        self.assertEqual(pacote["titular"]["id"], str(USUARIO_A))
        nomes = {linha["produto"] for linha in pacote["dados"]}
        self.assertEqual(nomes, {NOME_A_ANTIGO, NOME_A_RECENTE})


if __name__ == "__main__":
    unittest.main()

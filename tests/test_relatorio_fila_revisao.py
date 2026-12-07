#!/usr/bin/env python3
"""Provas de `scripts/relatorio_fila_revisao.py` — diagnóstico da fila de revisão.

O que cada bloco prova, e por que importa:

* **Partição total.** Toda linha sem decisão cai em exatamente um balde conhecido.
  Um balde a menos faz o relatório parecer menor do que a fila, e a manhã começa
  com uma decisão que o relatório não contou.
* **Precedência.** `NO_MATCH` é decisão tomada, não falta de vínculo: se o balde
  de `NO_MATCH` perder para `sem_produto`, o relatório pede de novo o que a
  revisão já respondeu.
* **Conta da linha.** Divergência de total impede a consolidação da nota; o
  relatório tem de dizer que ela existe, e `None` quando falta dado para julgar.
* **Leitura apenas.** O script não escreve: a conexão abre read-only e nenhuma
  instrução do arquivo é DML/DDL. A prova é a varredura do próprio código,
  porque o risco real é alguém acrescentar um `UPDATE` meses depois.
* **Integração (banco descartável).** O relatório roda contra um banco de verdade,
  encontra os baldes certos e agrupa duas linhas de mesma descrição em **uma**
  decisão, sem mexer em nenhuma linha do banco.

Sem `HS_CONSOLIDATION_TEST_DSN` os testes de integração pulam (o gate da CI
exporta o DSN do banco descartável).
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import tempfile
import unittest
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import relatorio_fila_revisao as rel  # noqa: E402  (precisa do sys.path acima)

DSN_ENV = "HS_CONSOLIDATION_TEST_DSN"
DB_PREFIX = "hs_consolidation_test_"

STORE_ID = "88888888-8888-8888-8888-888888888888"
CATEGORY_ID = "22222222-2222-2222-2222-222222222222"  # a mesma do fixture da consolidação
PRODUTO_ID = "99999999-9999-9999-9999-999999999999"
APRESENTACAO_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"


# ---------------------------------------------------------------------------
# Unitários — sem banco
# ---------------------------------------------------------------------------

class TestClassificacao(unittest.TestCase):
    def test_no_match_vence_falta_de_vinculo(self):
        # Decisão tomada, não pendência: o caminho é pedido de catálogo.
        self.assertEqual(
            rel.classificar_linha(review_state="NO_MATCH", product_id=None),
            "marcada_sem_correspondencia",
        )

    def test_sem_produto(self):
        self.assertEqual(
            rel.classificar_linha(review_state="PENDING", product_id=None),
            "sem_produto",
        )

    def test_sem_apresentacao(self):
        self.assertEqual(
            rel.classificar_linha(
                review_state="PENDING", product_id="p", presentation_id=None
            ),
            "sem_apresentacao",
        )

    def test_apresentacao_sem_unidade_reconhecida(self):
        self.assertEqual(
            rel.classificar_linha(
                review_state="PENDING", product_id="p", presentation_id="a",
                presentation_unit=None, factor_base=Decimal("1000"),
                sale_unit="UN",
            ),
            "apresentacao_incompleta",
        )

    def test_apresentacao_com_fator_invalido(self):
        self.assertEqual(
            rel.classificar_linha(
                review_state="PENDING", product_id="p", presentation_id="a",
                presentation_unit="UN", factor_base=0, sale_unit="UN",
            ),
            "apresentacao_incompleta",
        )

    def test_unidade_divergente(self):
        self.assertEqual(
            rel.classificar_linha(
                review_state="PENDING", product_id="p", presentation_id="a",
                presentation_unit="PC", factor_base=5000, sale_unit="UN",
            ),
            "unidade_divergente",
        )

    def test_pronta_para_confirmar(self):
        self.assertEqual(
            rel.classificar_linha(
                review_state="PENDING", product_id="p", presentation_id="a",
                presentation_unit="un", factor_base=1000, sale_unit="UN",
            ),
            "pronta_para_confirmar",
        )

    def test_particao_total(self):
        # Toda combinação de vínculo cai num balde declarado; nenhuma some.
        combos = [
            dict(review_state="PENDING", product_id=None),
            dict(review_state="SKIPPED", product_id=None),
            dict(review_state="PENDING", product_id="p", presentation_id=None),
            dict(review_state="PENDING", product_id="p", presentation_id="a"),
            dict(
                review_state="PENDING", product_id="p", presentation_id="a",
                presentation_unit="PC", factor_base=5000, sale_unit="UN",
            ),
            dict(
                review_state="PENDING", product_id="p", presentation_id="a",
                presentation_unit="UN", factor_base=1000, sale_unit="UN",
            ),
            dict(review_state="NO_MATCH"),
        ]
        for combo in combos:
            self.assertIn(rel.classificar_linha(**combo), rel.BUCKETS)


class TestContaDaLinha(unittest.TestCase):
    def test_fecha(self):
        self.assertTrue(
            rel.totais_conferem(
                quantity=Decimal("0.665"), unit_price=Decimal("8.9900"),
                discount_line=Decimal("0"), line_total=Decimal("5.98"),
            )
        )

    def test_nao_fecha(self):
        self.assertFalse(
            rel.totais_conferem(
                quantity=Decimal("1"), unit_price=Decimal("2.89"),
                discount_line=Decimal("0"), line_total=Decimal("2.90"),
            )
        )

    def test_desconto_da_linha_entra_na_conta(self):
        self.assertTrue(
            rel.totais_conferem(
                quantity=Decimal("2"), unit_price=Decimal("5.00"),
                discount_line=Decimal("1.00"), line_total=Decimal("9.00"),
            )
        )

    def test_sem_dado_nao_julga(self):
        self.assertIsNone(
            rel.totais_conferem(
                quantity=None, unit_price=Decimal("5"), discount_line=Decimal("0"),
                line_total=Decimal("5"),
            )
        )


class TestChaveDeDecisao(unittest.TestCase):
    def test_caixa_e_espaco_nao_criam_decisao_nova(self):
        self.assertEqual(
            rel.chave_descricao("  HAMB PERDIG N 150G   C "),
            rel.chave_descricao("hamb perdig n 150g c"),
        )

    def test_descricao_diferente_continua_duas_decisoes(self):
        self.assertNotEqual(
            rel.chave_descricao("LEITE MUAI A2 1L INT"),
            rel.chave_descricao("LEITE COMEVAP T 1L I"),
        )


class TestNaoEscreve(unittest.TestCase):
    """A garantia está no código: nenhuma instrução de escrita, sessão read-only."""

    def setUp(self):
        self.fonte = (ROOT / "scripts" / "relatorio_fila_revisao.py").read_text(
            encoding="utf-8"
        )

    def test_sessao_abre_readonly(self):
        self.assertIn("set_session(readonly=True)", self.fonte)

    def test_nenhuma_instrucao_de_escrita(self):
        for sql in (rel.LINHAS_SQL, rel.CANDIDATOS_SQL):
            limpo = "\n".join(
                linha.split("--")[0] for linha in sql.splitlines()
            )
            instrucoes = {
                m.group(1).upper()
                for m in re.finditer(r"\b(select|insert|update|delete|truncate|drop|alter|create)\b", limpo, re.I)
            }
            self.assertEqual(instrucoes, {"SELECT"}, f"instrução de escrita em: {sql}")


class TestPlanilha(unittest.TestCase):
    def _relatorio(self):
        return {
            "gerado_em": "2026-12-07T04:00:00+00:00",
            "totais": {},
            "linhas": [
                {
                    "nota": "n1", "status_nota": "PENDING", "loja": "Loja A",
                    "data": "2026-10-29T00:00:00+00:00", "linha": 1,
                    "descricao": "BOMBOM NESTLE E 220G", "estado": "PENDING",
                    "match_source": "NONE", "bucket": "sem_produto",
                    "produto": None, "apresentacao_unidade": None,
                    "unidade_venda": "UN", "quantidade": "1.000",
                    "preco_unitario": "10.9900", "total_linha": "10.99",
                    "conta_confere": True,
                }
            ],
            "decisoes": [
                {
                    "bucket": "sem_produto", "descricao": "BOMBOM NESTLE E 220G",
                    "ocorrencias": 1, "lojas": ["Loja A"],
                    "linhas": [{"nota": "n1", "loja": "Loja A", "linha": 1}],
                    "candidatos": [
                        {"product_id": "p", "nome": "BOMBOM NESTLE 220G",
                         "marca": "Nestlé", "unidade_base": "G", "score": 0.81,
                         "apresentacoes": 2, "conteudo": "220g",
                         "tem_unidade_da_linha": True}
                    ],
                }
            ],
        }

    def test_cabecalho_e_uma_linha_por_linha_do_banco(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = os.path.join(tmp, "fila.csv")
            escritas = rel.escrever_csv(caminho, self._relatorio())
            self.assertEqual(escritas, 1)
            with open(caminho, encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh, delimiter=";"))
        self.assertEqual(rows[0]["descricao"], "BOMBOM NESTLE E 220G")
        self.assertEqual(rows[0]["bucket"], "sem_produto")
        self.assertIn("Nestlé", rows[0]["candidato_1"])
        self.assertEqual(rows[0]["decisao_jonas"], "")

    def test_candidato_nao_e_veredito(self):
        # A planilha deixa a decisão vazia e nomeia o candidato como candidato.
        with tempfile.TemporaryDirectory() as tmp:
            caminho = os.path.join(tmp, "fila.csv")
            rel.escrever_csv(caminho, self._relatorio())
            with open(caminho, encoding="utf-8") as fh:
                conteudo = fh.read()
        self.assertNotIn("confirmar", conteudo.lower())
        self.assertIn("decisao_jonas", conteudo)


# ---------------------------------------------------------------------------
# Integração — banco descartável
# ---------------------------------------------------------------------------

class RelatorioIntegracaoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        cls.conn = psycopg2.connect(cls.dsn)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            cls.conn.close()
            raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")
        cls.conn.rollback()
        cls._seed()

    @classmethod
    def _seed(cls):
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES (%s, 'Synthetic Review Store', '98765432000188', '3550308')
                    ON CONFLICT (cnpj) DO NOTHING
                    """,
                    (STORE_ID,),
                )
                cur.execute(
                    """
                    INSERT INTO categories (id, name)
                    VALUES (%s, 'Synthetic')
                    ON CONFLICT (lower(btrim(name))) DO NOTHING
                    """,
                    (CATEGORY_ID,),
                )
                cur.execute(
                    """
                    INSERT INTO products (id, name, category_id, base_unit)
                    VALUES (%s, 'ARROZ FILA REVISAO 5KG', %s, 'G')
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (PRODUTO_ID, CATEGORY_ID),
                )
                cur.execute(
                    """
                    INSERT INTO presentations
                        (id, product_id, factor_base, sale_unit_recognized,
                         content_kind, content_quantity, content_unit,
                         container_type, multipack_quantity)
                    VALUES (%s, %s, 5000, 'PC', 'FIXED', 5000, 'G', 'pc', NULL)
                    ON CONFLICT (product_id, sale_unit_recognized, content_kind,
                                 content_quantity, content_unit, container_type,
                                 multipack_quantity) DO NOTHING
                    """,
                    (APRESENTACAO_ID, PRODUTO_ID),
                )

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.user = str(uuid.uuid4())
        self.receipt = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users (id, name, email) VALUES (%s, 'Fila', %s)",
                    (self.user, f"fila-{uuid.UUID(self.user).hex}@example.invalid"),
                )
                cur.execute(
                    """
                    INSERT INTO staging_receipts
                        (id, user_id, source, source_ref, store_id, status,
                         issued_at, total_gross, discount_total, amount_paid)
                    VALUES (%s, %s, 'IMPORT', %s, %s, 'PENDING',
                            '2026-10-29', 100.00, 0, 100.00)
                    """,
                    (self.receipt, self.user, f"fila-{uuid.uuid4().hex}", STORE_ID),
                )
                linhas = [
                    # 1. sem produto
                    (1, "BOMBOM NESTLE E 220G", "UN", "1", "10.99", None, None, "PENDING"),
                    # 2. produto, sem apresentação
                    (2, "ARROZ BRANCO TIPO 1 5KG", "PC", "1", "20.00", PRODUTO_ID, None, "PENDING"),
                    # 3. pronto: produto + apresentação na unidade da linha
                    (3, "ARROZ BRANCO TIPO 1 5KG", "PC", "1", "20.00", PRODUTO_ID,
                     APRESENTACAO_ID, "PENDING"),
                    # 4. mesma descrição da 3 -> mesma decisão
                    (4, "arroz branco tipo 1 5kg", "PC", "2", "20.00", PRODUTO_ID,
                     APRESENTACAO_ID, "PENDING"),
                    # 5. decisão já tomada: não é nenhum produto existente
                    (5, "BOLINHO QUEIJO KG", "KG", "0.5", "69.99", None, None, "NO_MATCH"),
                    # 6. sem produto, mas com candidato real no catálogo sintético
                    (6, "ARROZ FILA REVISAO 5KG", "PC", "1", "20.00", None, None, "PENDING"),
                ]
                for (no, descr, unidade, qtd, preco, prod, pres, estado) in linhas:
                    cur.execute(
                        """
                        INSERT INTO staging_lines
                            (receipt_id, line_no, description_raw, sale_unit,
                             quantity, unit_price, discount_line, line_total,
                             product_id, presentation_id, match_source, match_note,
                             reviewed, review_state)
                        VALUES (%s, %s, %s, %s, %s, %s, 0, %s, %s, %s, 'NONE', %s, %s, %s)
                        """,
                        (
                            self.receipt, no, descr, unidade, qtd, preco,
                            (Decimal(qtd) * Decimal(preco)).quantize(Decimal("0.01")),
                            prod, pres,
                            "synthetic" if estado != "NO_MATCH" else "sem produto equivalente",
                            estado != "PENDING", estado,
                        ),
                    )

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))

    def _relatorio(self):
        # Conexão própria do script (read-only), como no uso real.
        conn = rel.connect_readonly(self.dsn)
        try:
            return rel.montar_relatorio(conn)
        finally:
            conn.close()

    def test_baldes_da_nota_sintetica(self):
        relatorio = self._relatorio()
        linhas = [l for l in relatorio["linhas"] if l["nota"] == self.receipt]
        self.assertEqual(len(linhas), 6)
        por_linha = {l["linha"]: l["bucket"] for l in linhas}
        self.assertEqual(por_linha[1], "sem_produto")
        self.assertEqual(por_linha[2], "sem_apresentacao")
        self.assertEqual(por_linha[3], "pronta_para_confirmar")
        self.assertEqual(por_linha[4], "pronta_para_confirmar")
        self.assertEqual(por_linha[5], "marcada_sem_correspondencia")
        self.assertEqual(por_linha[6], "sem_produto")

    def test_candidato_traz_o_conteudo_da_apresentacao(self):
        # Sem o tamanho, "200 g" e "400 g" leem iguais e o candidato vira armadilha.
        relatorio = self._relatorio()
        decisao = [
            d for d in relatorio["decisoes"]
            if d["bucket"] == "sem_produto"
            and any(ref["nota"] == self.receipt and ref["linha"] == 6
                    for ref in d["linhas"])
        ]
        self.assertEqual(len(decisao), 1)
        candidatos = decisao[0]["candidatos"]
        self.assertTrue(candidatos, "o produto sintético deveria aparecer como candidato")
        self.assertTrue(candidatos[0]["tem_unidade_da_linha"])
        self.assertIn("5000g", candidatos[0]["conteudo"])

    def test_mesma_descricao_e_uma_decisao(self):
        relatorio = self._relatorio()
        decisoes = [
            d for d in relatorio["decisoes"]
            if any(ref["nota"] == self.receipt for ref in d["linhas"])
        ]
        arroz = [
            d for d in decisoes
            if d["bucket"] == "pronta_para_confirmar"
            and rel.chave_descricao(d["descricao"]) == "arroz branco tipo 1 5kg"
        ]
        self.assertEqual(len(arroz), 1)
        self.assertEqual(arroz[0]["ocorrencias"], 2)
        self.assertEqual(len(arroz[0]["linhas"]), 2)

    def test_candidato_respeita_a_unidade_de_venda(self):
        relatorio = self._relatorio()
        sem_produto = [
            d for d in relatorio["decisoes"]
            if d["bucket"] == "sem_produto"
            and any(ref["nota"] == self.receipt for ref in d["linhas"])
        ]
        self.assertTrue(sem_produto)
        # Nenhum candidato pode existir sem apresentação na unidade da linha.
        for d in sem_produto:
            for c in d["candidatos"]:
                self.assertTrue(c["tem_unidade_da_linha"])

    def test_relatorio_nao_escreve(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM staging_lines")
            antes = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM price_refs")
            refs_antes = cur.fetchone()[0]
        self.conn.rollback()
        self._relatorio()
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM staging_lines")
            depois = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM price_refs")
            refs_depois = cur.fetchone()[0]
        self.conn.rollback()
        self.assertEqual(antes, depois)
        self.assertEqual(refs_antes, refs_depois)


if __name__ == "__main__":
    unittest.main()

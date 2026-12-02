"""Nome fantasia na tela: a razão social continua no banco, mas não é o que se lê.

Duas provas, e as duas contra o banco descartável (SQL de verdade, não cópia):
  1. `v_review_queue.store_name` mostra a fantasia quando existe e a razão
     social quando não — e `store_legal_name` continua trazendo a razão social;
  2. `scripts/nome_fantasia.py` grava a fantasia, recusa nome em branco e deixa
     rastro em `audit_log`.

Dados sintéticos apenas.
"""
import os
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parents[1]
DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"
PYTHON = os.environ.get("PYTHON", sys.executable)


class StoreTradeNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        conn = psycopg2.connect(cls.dsn)
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            db = cur.fetchone()[0]
        if not db.startswith(DB_PREFIX):
            conn.close()
            raise RuntimeError(f"Refusing writes outside {DB_PREFIX}*")
        conn.close()

    def setUp(self):
        self.conn = psycopg2.connect(self.dsn)
        self.user = str(uuid.uuid4())
        self.loja = str(uuid.uuid4())
        self.receipt = str(uuid.uuid4())
        cnpj = str(uuid.uuid4().int)[:14]
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO users (id, name, email) VALUES (%s, 'Fantasia', %s)",
                            (self.user, self.user + "@example.invalid"))
                cur.execute(
                    "INSERT INTO stores (id, name, cnpj, trade_name) "
                    "VALUES (%s, 'ARMAZEM BRASIL COM ALIMENTOS LTDA', %s, NULL)",
                    (self.loja, cnpj),
                )
                self.cnpj = cnpj
                cur.execute(
                    "INSERT INTO staging_receipts (id, user_id, source, source_ref, "
                    "  store_id, status, issued_at, total_gross, discount_total, amount_paid) "
                    "VALUES (%s, %s, 'IMPORT', %s, %s, 'PENDING', '2026-10-01', 10, 0, 10)",
                    (self.receipt, self.user, f"synthetic-{uuid.uuid4().hex}", self.loja),
                )
                cur.execute(
                    "INSERT INTO staging_lines (id, receipt_id, line_no, description_raw, "
                    "  sale_unit, quantity, unit_price, discount_line, line_total, "
                    "  match_source, reviewed, review_state, discarded) "
                    "VALUES (%s, %s, 1, 'LEITE 1L', 'UN', 1, 10, 0, 10, 'NONE', FALSE, 'PENDING', FALSE)",
                    (str(uuid.uuid4()), self.receipt),
                )

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM staging_lines WHERE receipt_id = %s", (self.receipt,))
                cur.execute("DELETE FROM staging_receipts WHERE id = %s", (self.receipt,))
                cur.execute("DELETE FROM stores WHERE id = %s", (self.loja,))
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))
        self.conn.close()

    def _store_name(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT store_name, store_legal_name FROM v_review_queue "
                        " WHERE staging_receipt_id = %s", (self.receipt,))
            return cur.fetchone()

    def test_without_trade_name_the_queue_falls_back_to_the_legal_name(self):
        nome, razao = self._store_name()
        self.assertEqual(nome, "ARMAZEM BRASIL COM ALIMENTOS LTDA")
        self.assertEqual(razao, nome)

    def test_trade_name_is_what_the_queue_shows(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("UPDATE stores SET trade_name = 'Sacolão' WHERE id = %s", (self.loja,))
        nome, razao = self._store_name()
        self.assertEqual(nome, "Sacolão")
        self.assertEqual(razao, "ARMAZEM BRASIL COM ALIMENTOS LTDA",
                         "a razão social tem de continuar disponível")

    def test_blank_trade_name_is_refused_by_the_constraint(self):
        with self.assertRaises(psycopg2.errors.CheckViolation):
            with self.conn:
                with self.conn.cursor() as cur:
                    cur.execute("UPDATE stores SET trade_name = '   ' WHERE id = %s", (self.loja,))

    def test_the_script_sets_the_name_and_leaves_an_audit_trail(self):
        env = {**os.environ, "HS_DB_DSN": self.dsn}
        resultado = subprocess.run(
            [PYTHON, str(ROOT / "scripts" / "nome_fantasia.py"), "--set", self.cnpj, "Atacadão"],
            capture_output=True, text=True, env=env, cwd=ROOT,
        )
        self.assertEqual(resultado.returncode, 0, resultado.stderr)
        with self.conn.cursor() as cur:
            cur.execute("SELECT trade_name FROM stores WHERE id = %s", (self.loja,))
            self.assertEqual(cur.fetchone()[0], "Atacadão")
            cur.execute("SELECT after_data FROM audit_log WHERE table_name = 'stores' "
                        " AND record_id = %s", (self.loja,))
            registro = cur.fetchone()
            self.assertIsNotNone(registro, "rename de loja tem de deixar rastro")
            self.assertEqual(registro[0]["trade_name"], "Atacadão")

    def test_the_script_refuses_a_blank_name(self):
        env = {**os.environ, "HS_DB_DSN": self.dsn}
        resultado = subprocess.run(
            [PYTHON, str(ROOT / "scripts" / "nome_fantasia.py"), "--set", self.cnpj, "   "],
            capture_output=True, text=True, env=env, cwd=ROOT,
        )
        self.assertEqual(resultado.returncode, 2)
        self.assertIn("recusado", resultado.stdout)


if __name__ == "__main__":
    unittest.main()

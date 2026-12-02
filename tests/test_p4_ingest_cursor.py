"""P4: a ingestão precisa funcionar com a conexão que a API usa.

`api/database.py` entrega conexão com `RealDictCursor`, e os helpers de
ingestão leem o retorno por posição (`row[0]`). Com a fábrica padrão o
`fetchone()` devolve dicionário e a leitura levanta `KeyError: 0`, derrubando o
upload de nota pela API — o caminho que a CLI nunca exercita.
"""
import os
import unittest
import uuid
from decimal import Decimal

import psycopg2
import psycopg2.extras

from scripts.ingest_receipt import insert_staging_receipt, insert_staging_lines

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test"


class IngestionCursorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ.get(DSN_ENV)
        if not cls.dsn:
            raise unittest.SkipTest(f"Integration requires disposable {DSN_ENV}")
        # Mesma fábrica da API: é o ponto do defeito.
        cls.conn = psycopg2.connect(cls.dsn, cursor_factory=psycopg2.extras.RealDictCursor)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT current_database() AS db")
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("banco descartavel sem current_database()")
            db = row["db"]
        if not db.startswith(DB_PREFIX):
            cls.conn.close()
            raise RuntimeError(f"Refusing integration writes outside {DB_PREFIX}*")
        cls.conn.rollback()
        cls.user = str(uuid.uuid4())
        cls.cnpj = f"{uuid.uuid4().int % 10**14:014d}"
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO users (id, email, name) VALUES (%s, %s, 'Titular Sintetico')",
                    (cls.user, f"p4-{uuid.uuid4().hex}@example.invalid"),
                )

    @classmethod
    def tearDownClass(cls):
        cls.conn.rollback()
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute("DELETE FROM staging_lines WHERE receipt_id IN "
                            "(SELECT id FROM staging_receipts WHERE user_id = %s)", (cls.user,))
                cur.execute("DELETE FROM staging_receipts WHERE user_id = %s", (cls.user,))
                cur.execute("DELETE FROM stores WHERE cnpj = %s", (cls.cnpj,))
                cur.execute("DELETE FROM users WHERE id = %s", (cls.user,))
        cls.conn.close()

    def test_receipt_and_lines_insert_with_real_dict_cursor(self):
        ref = f"p4-{uuid.uuid4().hex}"
        note = {
            "store_name": "LOJA SINTETICA P4",
            "store_cnpj": self.cnpj,
            "source_ref": ref,
            "issued_at": "2026-12-02",
            "total_gross": Decimal("10.00"),
            "discount_total": Decimal("0"),
            "amount_paid": Decimal("10.00"),
            "items": [
                {
                    "line_no": 1,
                    "description_raw": "PRODUTO SINTETICO P4",
                    "store_code": "0001",
                    "sale_unit": "UN",
                    "quantity": Decimal("1"),
                    "unit_price": Decimal("10.00"),
                    "line_total": Decimal("10.00"),
                    "gtin": None,
                    "gtin_from_store_code": None,
                }
            ],
        }
        receipt_id = insert_staging_receipt(
            conn=self.conn, note=note, user_id=self.user, source="SEFAZ", file_path=None,
        )
        # psycopg2 devolve a coluna uuid como texto; o contrato é o valor, não o tipo.
        self.assertEqual(str(uuid.UUID(str(receipt_id))), str(receipt_id))
        stats = insert_staging_lines(self.conn, receipt_id, note["items"])
        self.assertEqual(sum(stats.values()), 1)

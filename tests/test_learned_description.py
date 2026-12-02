"""O que a revisão confirma vira memória: a mesma frase não pede validação de novo.

O caso que originou isto: "PÃO FRANCÊS" aparece como `PAD/PAO FRANCES kg
FAB.PROPRIA` numa nota e `PAO FRANCES KG` em outra. O matcher casa descrição por
IGUALDADE contra `presentation_sources`; sem gravar a confirmação humana ali, a
mesma frase voltava a pedir decisão em toda nota seguinte.

Provas, contra o banco descartável:
  1. confirmar grava o mapeamento e o matcher passa a casar aquela frase;
  2. reabrir desfaz o mapeamento que a revisão criou;
  3. o mapeamento que já existia (carregador legado) NÃO é apagado pelo reabrir;
  4. frase que já aponta para outra apresentação não é sobrescrita.

Dados sintéticos apenas.
"""
import os
import unittest
import uuid
from unittest.mock import patch

import psycopg2

from services.consolidation import apply_review_decision, reopen_review_line
from services.matcher import match_staging_line

DSN_ENV = "HS_INGEST_TEST_DSN"
DB_PREFIX = "hs_ingest_test_"

STORE_ID = "00000000-0000-4000-8000-0000000000a1"
CATEGORY_ID = "00000000-0000-4000-8000-0000000000a2"
PRODUCT_ID = "00000000-0000-4000-8000-0000000000a3"
PRESENTATION_ID = "00000000-0000-4000-8000-0000000000a4"
OUTRO_PRODUTO = "00000000-0000-4000-8000-0000000000a5"
OUTRA_APRESENTACAO = "00000000-0000-4000-8000-0000000000a6"


class LearnedDescriptionTests(unittest.TestCase):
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
        with conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO stores (id, name, cnpj) VALUES (%s, 'Synthetic Padaria', %s) "
                    "ON CONFLICT (id) DO NOTHING", (STORE_ID, "12345678000177"))
                cur.execute(
                    "INSERT INTO categories (id, name) VALUES (%s, 'Synthetic Padaria') "
                    "ON CONFLICT (id) DO NOTHING", (CATEGORY_ID,))
                cur.execute(
                    "INSERT INTO products (id, name, category_id, base_unit) "
                    "VALUES (%s, 'pao frances kg', %s, 'G') ON CONFLICT (id) DO NOTHING",
                    (PRODUCT_ID, CATEGORY_ID))
                cur.execute(
                    "INSERT INTO products (id, name, category_id, base_unit) "
                    "VALUES (%s, 'pao de queijo kg', %s, 'G') ON CONFLICT (id) DO NOTHING",
                    (OUTRO_PRODUTO, CATEGORY_ID))
                for apresentacao in (PRESENTATION_ID, OUTRA_APRESENTACAO):
                    produto = PRODUCT_ID if apresentacao == PRESENTATION_ID else OUTRO_PRODUTO
                    cur.execute(
                        "INSERT INTO presentations (id, product_id, factor_base, content_kind, "
                        "  sale_unit_recognized) VALUES (%s, %s, 1000, 'VARIABLE', 'KG') "
                        "ON CONFLICT (id) DO NOTHING", (apresentacao, produto))
        conn.close()

    def setUp(self):
        self.conn = psycopg2.connect(self.dsn)
        self.user = str(uuid.uuid4())
        admin = patch.dict(os.environ, {"CATALOG_ADMIN_USER_IDS": self.user})
        admin.start()
        self.addCleanup(admin.stop)
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO users (id, name, email) VALUES (%s, 'Aprende', %s)",
                            (self.user, self.user + "@example.invalid"))
        self.receipt = self._receipt()
        self.line = self._line(self.receipt, "PAD/PAO FRANCES kg FAB.PROPRIA")

    def tearDown(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM presentation_sources WHERE store_id = %s "
                            " AND description_search = 'pad/pao frances kg fab.propria'", (STORE_ID,))
                cur.execute("DELETE FROM staging_lines WHERE receipt_id = %s", (self.receipt,))
                cur.execute("DELETE FROM staging_receipts WHERE id = %s", (self.receipt,))
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))
        self.conn.close()

    def _receipt(self):
        rid = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_receipts (id, user_id, source, source_ref, store_id, "
                    "  status, issued_at, total_gross, discount_total, amount_paid) "
                    "VALUES (%s, %s, 'IMPORT', %s, %s, 'IN_REVIEW', '2026-10-01', 10, 0, 10)",
                    (rid, self.user, f"synthetic-{uuid.uuid4().hex}", STORE_ID))
        return rid

    def _line(self, receipt, descricao):
        lid = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO staging_lines (id, receipt_id, line_no, description_raw, "
                    "  sale_unit, quantity, unit_price, discount_line, line_total, "
                    "  match_source, reviewed, review_state, discarded) "
                    "VALUES (%s, %s, 1, %s, 'KG', 0.5, 10, 0, 5, 'NONE', FALSE, 'PENDING', FALSE)",
                    (lid, receipt, descricao))
        return lid

    def _mapping(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT presentation_id, match_source, reviewed FROM presentation_sources "
                " WHERE store_id = %s AND description_search = %s",
                (STORE_ID, "pad/pao frances kg fab.propria"))
            return cur.fetchall()

    def test_confirming_teaches_the_matcher_the_receipt_wording(self):
        with self.conn:
            apply_review_decision(self.conn, self.line, "CONFIRMED",
                                  product_id=PRODUCT_ID, presentation_id=PRESENTATION_ID,
                                  actor_user_id=self.user)
        gravado = self._mapping()
        self.assertEqual(len(gravado), 1, "a frase confirmada tinha de virar mapeamento")
        self.assertEqual(str(gravado[0][0]), PRESENTATION_ID)
        self.assertEqual(gravado[0][1], "MANUAL")
        self.assertTrue(gravado[0][2])

        # A prova que importa: a MESMA frase, numa nota futura, casa sozinha.
        resultado = match_staging_line(self.conn, "PAD/PAO FRANCES kg FAB.PROPRIA",
                                       store_id=STORE_ID, sale_unit="KG")
        self.assertEqual(resultado.product_id, PRODUCT_ID)
        self.assertEqual(resultado.match_source, "DESCRIPTION")

    def test_reopening_forgets_only_what_the_review_learned(self):
        with self.conn:
            apply_review_decision(self.conn, self.line, "CONFIRMED",
                                  product_id=PRODUCT_ID, presentation_id=PRESENTATION_ID,
                                  actor_user_id=self.user)
        self.assertEqual(len(self._mapping()), 1)
        with self.conn:
            reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.assertEqual(self._mapping(), [],
                         "reabrir tem de apagar o mapeamento que a própria revisão criou")
        resultado = match_staging_line(self.conn, "PAD/PAO FRANCES kg FAB.PROPRIA",
                                       store_id=STORE_ID, sale_unit="KG")
        self.assertIsNone(resultado.product_id)

    def test_a_legacy_mapping_is_not_deleted_by_reopening(self):
        # Mapeamento do carregador legado: mesmo sem `match_source = MANUAL`,
        # reabrir NÃO pode apagá-lo -- não foi a revisão que o criou.
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO presentation_sources (presentation_id, store_id, sale_unit, "
                    "  description_raw, description_search) "
                    "VALUES (%s, %s, 'KG', 'PAD/PAO FRANCES kg FAB.PROPRIA', "
                    "        'pad/pao frances kg fab.propria')",
                    (PRESENTATION_ID, STORE_ID))
        with self.conn:
            apply_review_decision(self.conn, self.line, "CONFIRMED",
                                  product_id=PRODUCT_ID, presentation_id=PRESENTATION_ID,
                                  actor_user_id=self.user)
        with self.conn:
            reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.assertEqual(len(self._mapping()), 1, "mapeamento legado não é apagado pela revisão")

    def test_a_mapping_pointing_elsewhere_is_not_overwritten(self):
        # A mesma frase já aponta para o pão de queijo nesta loja. Confirmar no
        # pão francês não pode reescrever o mapeamento escondido: frase com dois
        # destinos é o caso ambíguo, e quem decide é a pessoa, linha a linha.
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO presentation_sources (presentation_id, store_id, sale_unit, "
                    "  description_raw, description_search, match_source, reviewed) "
                    "VALUES (%s, %s, 'KG', 'PAD/PAO FRANCES kg FAB.PROPRIA', "
                    "        'pad/pao frances kg fab.propria', 'MANUAL', TRUE)",
                    (OUTRA_APRESENTACAO, STORE_ID))
        with self.conn:
            apply_review_decision(self.conn, self.line, "CONFIRMED",
                                  product_id=PRODUCT_ID, presentation_id=PRESENTATION_ID,
                                  actor_user_id=self.user)
        gravado = self._mapping()
        self.assertEqual(len(gravado), 1)
        self.assertEqual(str(gravado[0][0]), OUTRA_APRESENTACAO,
                         "o mapeamento existente não pode ser trocado pela revisão")


if __name__ == "__main__":
    unittest.main()

"""P3: confirmação pessoal não publica vínculos globais de catálogo."""
import os
import uuid
from unittest.mock import patch

from test_consolidation import ConsolidationTestBase
from services.consolidation import apply_review_decision, reopen_review_line
from services.matcher import normalize_text


class CatalogLearningAuthorizationTests(ConsolidationTestBase):
    PRODUCT = "33333333-3333-3333-3333-333333333333"
    PRESENTATION = "55555555-5555-5555-5555-555555555555"
    STORE = "11111111-1111-1111-1111-111111111111"

    def setUp(self):
        super().setUp()
        self.phrase = f"ARROZ P3 {uuid.uuid4().hex} 5KG"
        self.receipt = self.make_receipt()
        self.line = self.make_line(self.receipt, 1, description=self.phrase)

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM presentation_sources WHERE store_id=%s AND description_raw=%s",
                            (self.STORE, self.phrase))
        super().tearDown()

    def mapping(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT presentation_id FROM presentation_sources "
                        "WHERE store_id=%s AND description_raw=%s", (self.STORE, self.phrase))
            return cur.fetchall()

    def confirm(self, actor):
        return apply_review_decision(self.conn, self.line, "CONFIRMED",
                                     product_id=self.PRODUCT, presentation_id=self.PRESENTATION,
                                     actor_user_id=actor)

    def test_consumer_confirms_without_learning_global_description(self):
        with patch.dict(os.environ, {"CATALOG_ADMIN_USER_IDS": self.other_user}):
            with self.conn:
                result = self.confirm(self.user)
        self.assertEqual(result["review_state"], "CONFIRMED")
        self.assertNotIn("description_learned", result)
        self.assertEqual(self.mapping(), [])

    def test_consumer_reopening_does_not_delete_an_existing_admin_mapping(self):
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute("INSERT INTO presentation_sources (presentation_id, store_id, sale_unit, "
                            "description_raw, description_search, match_source, reviewed) "
                            "VALUES (%s,%s,'PC',%s,%s,'MANUAL',TRUE)",
                            (self.PRESENTATION, self.STORE, self.phrase, normalize_text(self.phrase)))
        with patch.dict(os.environ, {"CATALOG_ADMIN_USER_IDS": self.other_user}):
            with self.conn:
                self.confirm(self.user)
            with self.conn:
                result = reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.assertEqual(result["review_state"], "PENDING")
        self.assertEqual(len(self.mapping()), 1)

    def test_admin_still_learns_and_reopens(self):
        with patch.dict(os.environ, {"CATALOG_ADMIN_USER_IDS": self.user}):
            with self.conn:
                result = self.confirm(self.user)
            self.assertTrue(result["description_learned"])
            self.assertEqual(len(self.mapping()), 1)
            with self.conn:
                reopen_review_line(self.conn, self.line, actor_user_id=self.user)
        self.assertEqual(self.mapping(), [])

    def test_missing_actor_does_not_acquire_admin_authority(self):
        with patch.dict(os.environ, {"CATALOG_ADMIN_USER_IDS": self.user}):
            with self.conn:
                self.confirm(None)
        self.assertEqual(self.mapping(), [])

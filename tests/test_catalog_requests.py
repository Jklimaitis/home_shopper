#!/usr/bin/env python3
"""ITEM 4 proofs -- a NO_MATCH review line opens ONE catalogue write request.

HS_CATALOG_REQUESTS_TEST_DSN must point to a database named
hs_catalog_requests_test_*. The database must have had `db/*.sql` applied in
order (same chain as CI, now including db/022). Without the DSN the
integration tests skip; the guard refuses writes outside the prefix.

Run:

    HS_CATALOG_REQUESTS_TEST_DSN=postgresql://user:***@host:5432/hs_catalog_requests_test_x \
        python -m unittest discover -s tests -p 'test_catalog_requests.py'

What is proven here (card t_8bdd240c):

  1. apply_review_decision(NO_MATCH) leaves EXACTLY ONE row in
     catalog_write_requests (kind='PRODUCT') -- a NO_MATCH line opens a
     request, it does not open two.
  2. The request carries the provenance: who asked (requested_by +
     requested_by_email), which line/receipt/store it came from (payload),
     the raw description preserved (payload.name) and the reason
     (justification).
  3. A replay of the same decision creates no second request -- the unique
     partial index uq_catalog_write_requests_staging_line (db/022) is the
     arbiter, proved both sequentially and under concurrency.
  4. The request asserts NO identity: products, presentations and synonyms
     are untouched. Publishing is the approval act (decision D3, form 1).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DSN_ENV = "HS_CATALOG_REQUESTS_TEST_DSN"
DB_PREFIX = "hs_catalog_requests_test_"

STORE_ID = "11111111-1111-1111-1111-111111111111"
STORE_NAME = "Synthetic Market"

# A real product + presentation pair, so CONFIRMED has a valid link to point
# at (the consolidation seed builds its own; this base is independent).
PRODUCT_ID = "33333333-3333-3333-3333-333333333333"
PRESENTATION_ID = "55555555-5555-5555-5555-555555555555"


def _norm_email(user_uuid) -> str:
    return f"catalog-requests-{uuid.UUID(str(user_uuid)).hex}@example.invalid"


class CatalogRequestsTestBase(unittest.TestCase):
    """Connection guard + synthetic store shared by the slice tests."""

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
        cls._seed_store()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    @classmethod
    def _seed_store(cls):
        with cls.conn:
            with cls.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO stores (id, name, cnpj, ibge_code)
                    VALUES (%s, %s, '12345678000199', '3550308')
                    ON CONFLICT (cnpj) DO NOTHING
                    """,
                    (STORE_ID, STORE_NAME),
                )
                cur.execute(
                    """
                    INSERT INTO products (id, name, base_unit)
                    VALUES (%s, 'ARROZ BRANCO TIPO 1 5KG', 'G')
                    ON CONFLICT (name, brand) DO NOTHING
                    """,
                    (PRODUCT_ID,),
                )
                cur.execute(
                    """
                    INSERT INTO presentations
                        (id, product_id, factor_base, sale_unit_recognized,
                         content_kind, content_quantity, content_unit,
                         container_type)
                    VALUES (%s, %s, 5000, 'PC', 'FIXED', 5000, 'G', 'pc')
                    ON CONFLICT (product_id, sale_unit_recognized, content_kind,
                                 content_quantity, content_unit, container_type,
                                 multipack_quantity) DO NOTHING
                    """,
                    (PRESENTATION_ID, PRODUCT_ID),
                )

    # -- per-test isolation -------------------------------------------------

    def setUp(self):
        self.user = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO users (id, name, email)
                    VALUES (%s, 'Slice Catalog', %s)
                    """,
                    (self.user, _norm_email(self.user)),
                )

    def tearDown(self):
        self.conn.rollback()
        with self.conn:
            with self.conn.cursor() as cur:
                # staging_lines/staging_receipts die with the user (cascade),
                # but catalog_write_requests carries the provenance as JSONB --
                # no FK reaches it. Without this clean a request opened by an
                # earlier test would still be here and the counts below would
                # measure the base, not the test.
                cur.execute("DELETE FROM catalog_write_requests")
                cur.execute("DELETE FROM users WHERE id = %s", (self.user,))

    # -- fixture builders ---------------------------------------------------

    def make_receipt(self, *, user_id=None, issued_at="2026-10-01") -> str:
        receipt_id = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO staging_receipts
                        (id, user_id, source, source_ref, store_id, status,
                         issued_at, total_gross, discount_total, amount_paid)
                    VALUES (%s, %s, 'IMPORT', %s, %s, 'IN_REVIEW', %s, 10.00, 0, 10.00)
                    """,
                    (receipt_id, user_id or self.user,
                     f"synthetic-{uuid.uuid4().hex}", STORE_ID, issued_at),
                )
        return receipt_id

    def make_line(
        self,
        receipt_id: str,
        line_no: int,
        *,
        description="SEM EQUIVALENTE NO CATALOGO",
        sale_unit="UN",
        quantity=Decimal("1"),
        unit_price=Decimal("10.00"),
        line_total=None,
        product_id=None,
        presentation_id=None,
        match_source="NONE",
        match_note=None,
        reviewed=False,
        review_state=None,
    ) -> str:
        if line_total is None:
            line_total = (quantity * unit_price).quantize(Decimal("0.01"))
        if isinstance(match_note, (dict, list)):
            match_note = json.dumps(match_note, ensure_ascii=False)
        if review_state is None:
            review_state = "CONFIRMED" if reviewed else "PENDING"
        line_id = str(uuid.uuid4())
        with self.conn:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO staging_lines
                        (id, receipt_id, line_no, description_raw, sale_unit,
                         quantity, unit_price, discount_line, line_total,
                         product_id, presentation_id, match_source, match_note,
                         reviewed, review_state)
                    VALUES (%s, %s, %s, %s, %s,
                             %s, %s, 0, %s,
                             %s, %s, %s, %s,
                             %s, %s)
                    """,
                    (line_id, receipt_id, line_no, description, sale_unit,
                     quantity, unit_price, line_total, product_id,
                     presentation_id, match_source, match_note, reviewed,
                     review_state),
                )
        return line_id

    # -- helpers ------------------------------------------------------------

    def count_requests(self, kind="PRODUCT") -> int:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM catalog_write_requests WHERE kind = %s",
                (kind,),
            )
            return cur.fetchone()[0]

    def fetch_request(self, line_id: str):
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, requested_by, requested_by_email, kind, payload,
                       justification, status, created_at
                  FROM catalog_write_requests
                 WHERE kind = 'PRODUCT' AND payload->>'staging_line_id' = %s
                """,
                (str(line_id),),
            )
            return cur.fetchone()

    def global_catalogue_counts(self) -> tuple[int, int, int]:
        """(products, presentations, synonyms) -- the global catalogue."""
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM products")
            products = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM presentations")
            presentations = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM synonyms")
            synonyms = cur.fetchone()[0]
        return products, presentations, synonyms


class TestNoMatchOpensRequest(CatalogRequestsTestBase):
    """A NO_MATCH review decision leaves exactly one PRODUCT request."""

    def _receipt_with_pending_line(self):
        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        return rid, lid

    def test_no_match_creates_exactly_one_product_request(self):
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        apply_review_decision(
            self.conn, lid, "NO_MATCH",
            match_note="produto sem equivalente no catalogo",
            actor_user_id=self.user,
        )
        self.assertEqual(
            self.count_requests(), 1,
            "NO_MATCH deve gerar exatamente UMA solicitacao PRODUCT",
        )

    def test_request_carries_full_provenance(self):
        from services.consolidation import apply_review_decision

        rid = self.make_receipt()
        lid = self.make_line(rid, 1, description="CAFE TORRADO 500G", sale_unit="PC")
        apply_review_decision(
            self.conn, lid, "NO_MATCH",
            match_note="nao existe no catalogo",
            actor_user_id=self.user,
        )
        row = self.fetch_request(lid)
        self.assertIsNotNone(row, "solicitacao nao encontrada para a linha")
        (req_id, req_by, req_email, kind, payload, justification,
         status, created_at) = row

        self.assertEqual(kind, "PRODUCT")
        self.assertEqual(str(req_by), self.user)
        self.assertEqual(req_email, _norm_email(self.user))
        self.assertEqual(status, "OPEN")
        self.assertIsNotNone(created_at)

        # the raw description preserved + the provenance the approver needs
        self.assertEqual(payload["name"], "CAFE TORRADO 500G")
        self.assertEqual(payload["sale_unit"], "PC")
        self.assertEqual(payload["staging_line_id"], str(lid))
        self.assertEqual(payload["staging_receipt_id"], str(rid))
        self.assertEqual(payload["store_name"], STORE_NAME)
        # the reason + the textual provenance trail
        self.assertIn("nao existe no catalogo", justification)
        self.assertIn(str(rid), justification)

    def test_request_created_even_without_actor_user_id(self):
        """The receipt's owner is the requester when no actor is passed."""
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        apply_review_decision(
            self.conn, lid, "NO_MATCH", match_note="sem equivalente",
        )
        row = self.fetch_request(lid)
        self.assertIsNotNone(row)
        self.assertEqual(str(row[1]), self.user)
        self.assertEqual(row[2], _norm_email(self.user))

    def test_apply_review_decision_returns_the_request(self):
        from services.consolidation import apply_review_decision

        _, lid = self._receipt_with_pending_line()
        result = apply_review_decision(
            self.conn, lid, "NO_MATCH", match_note="sem equivalente",
            actor_user_id=self.user,
        )
        self.assertIn("catalog_request", result,
                      "o retorno de apply_review_decision deve incluir a solicitacao")
        self.assertEqual(result["catalog_request"]["kind"], "PRODUCT")


class TestReplayCreatesNoSecondRequest(CatalogRequestsTestBase):
    """Replaying the decision (or two concurrent replays) keeps ONE request."""

    def test_sequential_replay_returns_the_same_request(self):
        from services.catalog_requests import open_no_match_request
        from services.consolidation import apply_review_decision

        _, lid = self._make_line_with_request()
        before = self.fetch_request(lid)

        again = open_no_match_request(self.conn, lid, actor_user_id=self.user)

        self.assertEqual(again["id"], before[0],
                         "replay deve retornar a solicitacao existente")
        self.assertTrue(again["created_by_replay"])
        self.assertEqual(self.count_requests(), 1,
                         "replay sequencial gerou segunda solicitacao")

    def test_concurrent_replay_creates_only_one_request(self):
        from services.catalog_requests import open_no_match_request

        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        self.conn.commit()

        # A opens the request and HOLDS the transaction (the unique index row
        # lock). B must block on the index, not race past it.
        conn_a = psycopg2.connect(self.dsn)
        conn_a.autocommit = False
        req_a = open_no_match_request(conn_a, lid, actor_user_id=self.user)

        conn_b = psycopg2.connect(self.dsn)
        conn_b.autocommit = True
        outcome_b = {}

        def run_b():
            try:
                outcome_b["req"] = open_no_match_request(
                    conn_b, lid, actor_user_id=self.user
                )
            except Exception as exc:  # noqa: BLE001 - reported via outcome
                outcome_b["error"] = exc

        barrier = threading.Barrier(2)

        def run_b_barrier():
            barrier.wait()
            run_b()

        thread_b = threading.Thread(target=run_b_barrier)
        thread_b.start()
        barrier.wait()

        # Provar que B esta esperando bloqueio real no indice unico (db/022),
        # nao tendo passado direto: se o ON CONFLICT nao serializasse, B
        # completaria antes do commit de A.
        blocked = self._wait_for_lock(timeout=5.0)
        self.assertTrue(
            blocked,
            "B nao bloqueou esperando A -- o indice unico nao serializou",
        )

        conn_a.commit()
        thread_b.join(timeout=5.0)
        self.assertFalse(thread_b.is_alive(), "B nao completou apos A commitar")
        self.assertNotIn("error", outcome_b, f"B falhou: {outcome_b.get('error')}")

        # B converged to A's request; exactly one row exists.
        self.assertEqual(outcome_b["req"]["id"], req_a["id"])
        self.assertEqual(self.count_requests(), 1,
                         "replay concorrente gerou segunda solicitacao")

        conn_a.close()
        conn_b.close()

    def _make_line_with_request(self):
        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        from services.consolidation import apply_review_decision
        apply_review_decision(
            self.conn, lid, "NO_MATCH", match_note="sem equivalente",
            actor_user_id=self.user,
        )
        return rid, lid

    def _wait_for_lock(self, timeout: float) -> bool:
        """True when some OTHER session is waiting for a Lock right now.

        No query filter: the concurrent open may be blocked on the line's
        FOR UPDATE (the first lock it takes) or on the unique index at the
        INSERT -- either way it is waiting on THIS test's base, which is
        exclusive to it.
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self.conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT count(*) FROM pg_stat_activity
                     WHERE state = 'active'
                       AND wait_event_type = 'Lock'
                       AND pid <> pg_backend_pid()
                    """
                )
                if cur.fetchone()[0] > 0:
                    return True
            time.sleep(0.05)
        return False


class TestRequestAssertsNoIdentity(CatalogRequestsTestBase):
    """The request writes NOTHING to the global catalogue."""

    def test_confirmed_decision_creates_no_request(self):
        from services.consolidation import apply_review_decision

        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        # a real product/presentation pair from the synthetic catalogue
        apply_review_decision(
            self.conn, lid, "CONFIRMED",
            product_id=PRODUCT_ID,
            presentation_id=PRESENTATION_ID,
            actor_user_id=self.user,
        )
        self.assertEqual(self.count_requests(), 0,
                         "CONFIRMED nao deve gerar solicitacao de catalogo")

    def test_no_match_leaves_global_catalogue_untouched(self):
        from services.consolidation import apply_review_decision

        before = self.global_catalogue_counts()
        _, lid = self._receipt_with_pending_line()
        apply_review_decision(
            self.conn, lid, "NO_MATCH", match_note="sem equivalente",
            actor_user_id=self.user,
        )
        after = self.global_catalogue_counts()
        self.assertEqual(
            before, after,
            "a solicitacao NAO pode escrever no catalogo global: "
            f"antes={before} depois={after}",
        )
        # and the request row itself carries no identity claim:
        # kind=PRODUCT, target_id NULL (no existing row is adjusted)
        row = self.fetch_request(lid)
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT target_id FROM catalog_write_requests WHERE id = %s",
                (row[0],),
            )
            target_id = cur.fetchone()[0]
        self.assertIsNone(target_id,
                          "solicitacao de criacao nao aponta item existente")

    def _receipt_with_pending_line(self):
        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        return rid, lid


if __name__ == "__main__":
    unittest.main()


class TestRejectedRequestReopens(CatalogRequestsTestBase):
    """R3: NO_MATCH novo depois da reabertura não herda a recusa antiga."""

    def test_a_new_no_match_reopens_the_request_with_the_new_reason(self):
        from services.consolidation import apply_review_decision, reopen_review_line

        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        apply_review_decision(
            self.conn, lid, "NO_MATCH",
            match_note="primeira razao", actor_user_id=self.user,
        )
        primeira = self.fetch_request(lid)
        self.assertIsNotNone(primeira)
        req_id = primeira[0]

        # O curador recusa a solicitação (é o que deixa o pedido REJECTED).
        with self.conn:
            with self.conn.cursor() as cur:
                # `ck_catalog_write_requests_decided` exige revisor e data numa
                # solicitacao decidida: a recusa tem de ser coerente.
                cur.execute(
                    "UPDATE catalog_write_requests SET status='REJECTED',"
                    " reviewed_by=%s, reviewed_by_email=%s, review_note='nao e produto novo',"
                    " decided_at=now() WHERE id=%s",
                    (self.user, f"revisor-{self.user}@example.invalid", req_id),
                )

        reopen_review_line(self.conn, lid, actor_user_id=self.user)
        apply_review_decision(
            self.conn, lid, "NO_MATCH",
            match_note="segunda razao, produto diferente", actor_user_id=self.user,
        )

        depois = self.fetch_request(lid)
        self.assertIsNotNone(depois)
        (req_id2, _by, _email, _kind, _payload, justification,
         status, _created) = depois
        self.assertEqual(str(req_id2), str(req_id), "não pode criar um segundo pedido")
        self.assertEqual(self.count_requests(), 1)
        self.assertEqual(status, "OPEN", "pedido recusado tem de voltar a OPEN")
        self.assertIn("segunda razao", justification)
        self.assertNotIn("primeira razao", justification)


class TestOpenNoMatchRequestErrors(CatalogRequestsTestBase):
    """Os caminhos de erro: linha inexistente e solicitante que não existe."""

    def test_unknown_line_is_refused(self):
        from services.catalog_requests import open_no_match_request

        with self.assertRaisesRegex(ValueError, "not found"):
            open_no_match_request(self.conn, str(uuid.uuid4()))

    def test_actor_that_does_not_exist_is_refused(self):
        from services.catalog_requests import open_no_match_request

        rid = self.make_receipt()
        lid = self.make_line(rid, 1)
        with self.assertRaisesRegex(ValueError, "requester"):
            open_no_match_request(self.conn, lid, actor_user_id=str(uuid.uuid4()))


class TestOpenNoMatchRequestWithFakeCursor(unittest.TestCase):
    """Os dois ramos que o banco não deixa alcançar: e-mail em branco (constraint)
    e o pedido que some entre o INSERT ON CONFLICT e a releitura."""

    class _Cursor:
        def __init__(self, respostas):
            self.respostas = list(respostas)
            self.sqls = []

        def close(self):
            pass

        def execute(self, sql, params=None):
            self.sqls.append(sql)

        def fetchone(self):
            return self.respostas.pop(0) if self.respostas else None

    class _Conn:
        def __init__(self, cur):
            self._cur = cur

        def cursor(self, cursor_factory=None):
            return self._cur

    def _open(self, respostas, **kwargs):
        from services.catalog_requests import open_no_match_request

        return open_no_match_request(self._Conn(self._Cursor(respostas)), "line-1", **kwargs)

    def test_requester_with_blank_email_is_named_before_the_constraint(self):
        linha = ("r-1", 1, "CAFE", "UN", None, "u-1", None)
        with self.assertRaisesRegex(ValueError, "no e-mail"):
            self._open([linha, ("   ",)], actor_user_id="u-1")

    def test_row_that_vanishes_between_insert_and_read_back_is_an_error(self):
        linha = ("r-1", 1, "CAFE", "UN", "motivo", "u-1", None)
        with self.assertRaisesRegex(RuntimeError, "vanished"):
            self._open([linha, ("a@example.invalid",), None, None], actor_user_id="u-1")


#!/usr/bin/env python3
"""home_shopper -- catalogue write requests opened from a NO_MATCH review
line (ITEM 4, card t_8bdd240c).

The human decision "this item is not in the catalogue" is registered by
`services/consolidation.apply_review_decision` (db/008 review_state
NO_MATCH). This module is the OTHER half of that decision: the line leaves
a trace that survives it -- a request in `catalog_write_requests` (db/009,
decision D3 form 1) carrying who asked, when, which line/receipt/store it
came from, and the raw description preserved.

The request asserts NO identity: it creates no product, no global alias and
changes no presentation. Publishing into the shared catalogue is the
approval act, performed by a data owner/steward through a path outside this
card (the approval screen is explicitly out of scope).

Idempotency is a rule of the database, not a convention: the unique partial
index `uq_catalog_write_requests_staging_line` (db/022) makes at most one
PRODUCT request exist per staging line, and the INSERT ... ON CONFLICT below
converges a replay into a read of the existing request instead of raising.
Under concurrency the index serializes the two insertions (same pattern as
db/021 and the note fork it closed).
"""
from __future__ import annotations

import json
from typing import Optional

import psycopg2.extensions

from services.cursors import tuple_cursor

# The payload key that carries the provenance of a request opened from a
# review line -- and the column db/022's unique partial index is on.
SOURCE_LINE_KEY = "staging_line_id"

REQUEST_KIND = "PRODUCT"

# Fallback only: apply_review_decision always writes a match_note on a
# NO_MATCH line (db/008 ck_staging_lines_no_match), so a request opened
# through it never reaches this. A direct call without a reason is still
# recorded honestly rather than silently dropped.
_DEFAULT_REASON = "sem motivo informado"


def open_no_match_request(
    conn: psycopg2.extensions.connection,
    line_id: str,
    *,
    actor_user_id: Optional[str] = None,
) -> dict:
    """Open (or return) the PRODUCT request a NO_MATCH review line owes.

    Reads the line and its receipt under `FOR UPDATE`, resolves the requester
    (the actor when given, otherwise the receipt's owner -- the person whose
    line is being reviewed), and inserts the request. A request that already
    exists for the line is returned unchanged (`created_by_replay=True`):
    the unique index, not this function, is what makes "replaying creates no
    second request" hold under concurrency.

    Returns the request as a dict; raises ValueError for an unknown line or
    a requester that no longer exists (the receipt's owner is FK-guaranteed,
    but the caller may pass an actor that was erased).
    """
    with tuple_cursor(conn) as cur:
        cur.execute(
            """
            SELECT sl.receipt_id, sl.line_no, sl.description_raw, sl.sale_unit,
                   sl.match_note, sr.user_id AS receipt_user_id, sr.store_id
              FROM staging_lines sl
              JOIN staging_receipts sr ON sr.id = sl.receipt_id
             WHERE sl.id = %s
               FOR UPDATE OF sl
            """,
            (line_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"staging line {line_id} not found")
        (receipt_id, line_no, description, sale_unit, match_note,
         receipt_user_id, store_id) = row

        requester_id = actor_user_id or receipt_user_id

        cur.execute("SELECT email FROM users WHERE id = %s", (requester_id,))
        user_row = cur.fetchone()
        if user_row is None:
            raise ValueError(f"requester {requester_id} not found")
        requester_email = user_row[0]
        if not requester_email or not requester_email.strip():
            # ck_catalog_write_requests_requester_email would refuse this row
            # and abort the whole review transaction -- name it here instead.
            raise ValueError(
                f"requester {requester_id} has no e-mail: "
                "catalog_write_requests.requested_by_email is NOT NULL"
            )

        store_name = None
        if store_id is not None:
            cur.execute("SELECT name FROM stores WHERE id = %s", (store_id,))
            store_row = cur.fetchone()
            if store_row is not None:
                store_name = store_row[0]

        reason = (match_note or _DEFAULT_REASON).strip()
        payload = {
            "name": description,
            "sale_unit": sale_unit,
            SOURCE_LINE_KEY: str(line_id),
            "staging_receipt_id": str(receipt_id),
            "store_name": store_name,
        }
        justification = (
            f"{reason} ; linha {line_no} do recibo {receipt_id} "
            f"(loja: {store_name or 'desconhecida'})"
        )

        cur.execute(
            """
            INSERT INTO catalog_write_requests
                (requested_by, requested_by_email, kind, payload, justification)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT ((payload->>'staging_line_id'))
                       WHERE kind = 'PRODUCT' AND payload ? 'staging_line_id'
            DO NOTHING
            RETURNING id, requested_by, requested_by_email, kind, payload,
                      justification, status, created_at
            """,
            (requester_id, requester_email, REQUEST_KIND,
             json.dumps(payload, ensure_ascii=False), justification),
        )
        inserted = cur.fetchone()
        created_by_replay = False
        if inserted is None:
            # The line already had a request (a previous run, or a concurrent
            # one that committed first). Read it back -- the request the line
            # owes is this one, and the replay changed nothing.
            created_by_replay = True
            cur.execute(
                f"""
                SELECT id, requested_by, requested_by_email, kind, payload,
                       justification, status, created_at
                  FROM catalog_write_requests
                 WHERE kind = %s
                   AND payload->>%s = %s
                """,
                (REQUEST_KIND, SOURCE_LINE_KEY, str(line_id)),
            )
            inserted = cur.fetchone()
            if inserted is not None and inserted[6] == "REJECTED":
                # Um NO_MATCH novo depois da reabertura não herda a recusa
                # antiga: o pedido volta a OPEN com a razão atual. Sem isso, a
                # justificativa nova nunca chega a quem cuida do catálogo.
                cur.execute(
                    """
                    UPDATE catalog_write_requests
                       SET status = 'OPEN',
                           justification = %s,
                           requested_by = %s,
                           requested_by_email = %s,
                           decided_at = NULL,
                           reviewed_by = NULL,
                           reviewed_by_email = NULL,
                           review_note = NULL
                     WHERE id = %s
                    RETURNING id, requested_by, requested_by_email, kind, payload,
                              justification, status, created_at
                    """,
                    (justification, requester_id, requester_email, inserted[0]),
                )
                inserted = cur.fetchone()
            if inserted is None:
                # Unreachable while the index exists: the INSERT either
                # inserted or conflicted, and the conflicting row is this
                # SELECT's row. Name the impossible instead of returning None.
                raise RuntimeError(
                    f"catalog_write_requests row for line {line_id} vanished "
                    "between the INSERT ON CONFLICT and the read-back"
                )

        (req_id, req_by, req_email, kind, req_payload, req_justification,
         status, created_at) = inserted
        return {
            "id": str(req_id),
            "requested_by": str(req_by) if req_by else None,
            "requested_by_email": req_email,
            "kind": kind,
            "payload": req_payload,
            "justification": req_justification,
            "status": status,
            "created_at": created_at.isoformat() if created_at else None,
            "created_by_replay": created_by_replay,
        }
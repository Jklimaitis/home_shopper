-- =============================================================================
-- home_shopper -- part 22: one PRODUCT request per review line (ITEM 4)
-- PostgreSQL 16
--
-- TASK-ITEM-4. Card `t_8bdd240c`: the path that leads a NO_MATCH review line
-- to a catalogue write request. `services/catalog_requests.py` opens a
-- `catalog_write_requests` row (kind='PRODUCT', db/009) when the human
-- decision on a staging line is NO_MATCH -- "this item is not in the
-- catalogue". The request carries the provenance (who asked, when, which
-- line/receipt/store it came from, the raw description preserved) and asserts
-- NO identity: it creates no product, no global alias and changes no
-- presentation. Publishing is the approval act (decision D3, form 1).
--
-- WHY A UNIQUE INDEX AND NOT A CHECK IN THE SERVICE
--   "Replaying the decision must not create a second request" can be enforced
--   in Python (SELECT then INSERT), but that is a convention, not a rule:
--   two concurrent executions both read "no request exists" and both insert.
--   The repository's precedent for exactly this race is db/021 (the note
--   fork): an INSERT ... ON CONFLICT DO NOTHING needs a unique index to
--   know what conflicts, and the index -- not the code -- is the arbiter.
--   db/021 made `purchase_notes.staging_receipt_id` unique; this file makes
--   the pair (kind='PRODUCT', payload->>'staging_line_id') unique.
--
-- WHY PARTIAL, AND WHY ON THE JSONB FIELD
--   `catalog_write_requests` is deliberately generic (db/009): one payload
--   shape per kind, no per-kind table. The provenance of a request opened
--   from a review line lives in the payload, so the uniqueness predicate is
--   an expression on `payload->>'staging_line_id'`. It is partial in BOTH
--   dimensions:
--     * kind = 'PRODUCT' -- a PRESENTATION / SYNONYM / ADJUSTMENT request
--       has no business being deduplicated by a staging line;
--     * payload ? 'staging_line_id' -- a PRODUCT request opened by hand (a
--       steward typing a new item, no review line behind it) carries no
--       provenance key, so it is OUTSIDE the index and may legitimately
--       repeat. The index only ever deduplicates what this card's path opens.
--
--   A plain (non-partial) unique index on the expression would be WRONG:
--   rows where the expression is NULL never collide, so duplicate
--   provenance-less PRODUCT requests would still be possible -- but the
--   payload ? 'staging_line_id' predicate also keeps them out of the index
--   entirely, which is the honest statement: uniqueness is only promised
--   where provenance exists.
--
--   ON CONFLICT in `services/catalog_requests.py` references this exact
--   index (expression + predicate), so a replay converges to the existing
--   request instead of raising.
--
-- NO DATA MOVED, NO DESIGN TOUCHED
--   db/009 is applied and its PR is open (card t_8c422349); this file adds
--   one index and nothing else. Editing 009 would make the canonical
--   database and a fresh one diverge -- the reason every migration since
--   005 is a new file.
-- =============================================================================

BEGIN;

-- Idempotent: a re-apply (CI on a database that already ran it) is a no-op.
CREATE UNIQUE INDEX IF NOT EXISTS uq_catalog_write_requests_staging_line
    ON catalog_write_requests ((payload->>'staging_line_id'))
    WHERE kind = 'PRODUCT' AND payload ? 'staging_line_id';

COMMENT ON INDEX uq_catalog_write_requests_staging_line IS
    'At most one PRODUCT request per review line (ITEM 4). The provenance of '
    'a request opened from a NO_MATCH review line lives in the payload '
    '(payload->>''staging_line_id''); this index is the database-level '
    'arbiter that makes "replaying the decision creates no second request" '
    'true even under concurrency. Partial: kinds other than PRODUCT and '
    'PRODUCT requests without the provenance key are outside the index -- '
    'hand-opened requests may repeat, and only this card''s path is '
    'deduplicated.';

COMMIT;
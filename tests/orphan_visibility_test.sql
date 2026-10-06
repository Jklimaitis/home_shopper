-- =============================================================================
-- home_shopper -- TASK-DM-021 (D8) proof: the catalogue entry survives an LGPD
-- erasure and is reported as having NO price history.
--
-- Run against a THROWAWAY database (never the canonical one):
--   psql -v ON_ERROR_STOP=1 -f db/001..006 -f db/011 -f tests/orphan_visibility_test.sql
--
-- The whole file runs inside one transaction and ends in ROLLBACK: the proof
-- leaves the disposable database exactly as it found it.
--
-- Fixtures, by design:
--   * product P  -- history comes from a LINE ITEM only (user A);
--   * product Q  -- history comes from PRICE REFS only (user B, two stores).
-- That exercises "line_item OR price_ref" for the has_history definition and
-- gives v_best_price a real row (Q, two stores) to contrast with the orphan.
-- =============================================================================

BEGIN;

CREATE TEMP TABLE t021_results (
    check_name TEXT,
    observed   TEXT,
    expected   TEXT,
    result     TEXT
) ON COMMIT DROP;

-- -----------------------------------------------------------------------------
-- Fixtures
-- -----------------------------------------------------------------------------
INSERT INTO users (name, email) VALUES ('Orphan A', 'orphan.a@example.com');
INSERT INTO users (name, email) VALUES ('Survivor B', 'survivor.b@example.com');

INSERT INTO stores (name, cnpj, ibge_code, trade_name) VALUES
    ('Store One', '11111111111111', '3550308', 'ONE'),
    ('Store Two', '22222222222222', '3550308', 'TWO');

INSERT INTO products (name, brand, base_unit) VALUES
    ('Produto Orfao',      'Marca X', 'UN'),
    ('Produto Comparavel', 'Marca Y', 'UN');

INSERT INTO presentations
    (product_id, sale_unit_recognized, content_kind, content_quantity,
     content_unit, factor_base)
SELECT p.id, 'UN', 'FIXED', 1, 'UN', 1
  FROM products p
 WHERE p.name IN ('Produto Orfao', 'Produto Comparavel');

-- The store's wording (catalogue, survives the purge).
INSERT INTO presentation_sources
    (presentation_id, store_id, sale_unit, description_raw, description_search,
     match_source, reviewed)
SELECT pr.id, s.id, 'UN', v.descr, v.descr, 'MANUAL', TRUE
  FROM (VALUES
        ('Produto Orfao',      'ONE', 'PRODUTO ORFAO UN'),
        ('Produto Comparavel', 'ONE', 'PRODUTO COMPARAVEL ONE UN'),
        ('Produto Comparavel', 'TWO', 'PRODUTO COMPARAVEL TWO UN')
       ) AS v(pname, store_trade, descr)
  JOIN products p ON p.name = v.pname
  JOIN presentations pr ON pr.product_id = p.id
  JOIN stores s ON s.trade_name = v.store_trade;

-- User A: a consolidated note with ONE line for P. This is P's only history.
INSERT INTO purchase_notes (user_id, store_id, purchase_date, amount_paid)
SELECT (SELECT id FROM users WHERE name='Orphan A'),
       (SELECT id FROM stores WHERE trade_name='ONE'),
       DATE '2026-08-01', 5.00;

INSERT INTO line_items (note_id, product_id, presentation_id, line_no,
                        unit_price, quantity, line_total)
SELECT (SELECT n.id FROM purchase_notes n JOIN users u ON u.id=n.user_id
         WHERE u.name='Orphan A'),
       p.id, pr.id, 1, 5.00, 1, 5.00
  FROM products p JOIN presentations pr ON pr.product_id=p.id
 WHERE p.name='Produto Orfao';

-- User B: no line items, but price refs for Q in TWO stores. This is Q's only
-- history, and what makes v_best_price emit a row.
INSERT INTO price_refs (user_id, product_id, store_id, ref_date,
                        base_price, base_unit)
SELECT (SELECT id FROM users WHERE name='Survivor B'),
       p.id, s.id, d.ref_date, d.price, 'UN'
  FROM products p
  CROSS JOIN (VALUES ('ONE', DATE '2026-08-02', 4.90),
                      ('TWO', DATE '2026-08-03', 5.40)) AS d(trade, ref_date, price)
  JOIN stores s ON s.trade_name = d.trade
 WHERE p.name='Produto Comparavel';

-- -----------------------------------------------------------------------------
-- C0 -- control: BEFORE the purge, both products have history
-- -----------------------------------------------------------------------------
INSERT INTO t021_results
SELECT 'C0 coverage before purge: orphan',
       (SELECT has_history::text FROM v_catalog_coverage
         WHERE product_name='Produto Orfao'), 'true',
       CASE WHEN (SELECT has_history FROM v_catalog_coverage
                   WHERE product_name='Produto Orfao') THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C0 coverage before purge: comparable',
       (SELECT has_history::text FROM v_catalog_coverage
         WHERE product_name='Produto Comparavel'), 'true',
       CASE WHEN (SELECT has_history FROM v_catalog_coverage
                   WHERE product_name='Produto Comparavel') THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C0 orphan stores_count before purge',
       (SELECT stores_count::text FROM v_catalog_coverage
         WHERE product_name='Produto Orfao'), '1',
       CASE WHEN (SELECT stores_count FROM v_catalog_coverage
                   WHERE product_name='Produto Orfao') = 1 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C0 comparable stores_count before purge',
       (SELECT stores_count::text FROM v_catalog_coverage
         WHERE product_name='Produto Comparavel'), '2',
       CASE WHEN (SELECT stores_count FROM v_catalog_coverage
                   WHERE product_name='Produto Comparavel') = 2 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C0 v_best_price has the 2-store product',
       (SELECT count(*)::text FROM v_best_price
         WHERE product_name='Produto Comparavel'), '1',
       CASE WHEN (SELECT count(*) FROM v_best_price
                   WHERE product_name='Produto Comparavel') = 1 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C0 v_best_price has NO orphan (single store)',
       (SELECT count(*)::text FROM v_best_price
         WHERE product_name='Produto Orfao'), '0',
       CASE WHEN (SELECT count(*) FROM v_best_price
                   WHERE product_name='Produto Orfao') = 0 THEN 'PASS' ELSE 'FAIL' END;

-- Capture counts BEFORE the purge (the "contagem antes").
CREATE TEMP TABLE t021_before
ON COMMIT DROP
AS
SELECT (SELECT count(*) FROM products)       AS products,
       (SELECT count(*) FROM presentations)  AS presentations,
       (SELECT count(*) FROM line_items)     AS line_items,
       (SELECT count(*) FROM purchase_notes) AS notes,
       (SELECT count(*) FROM price_refs)     AS price_refs;

-- -----------------------------------------------------------------------------
-- The erasure, exactly as the LGPD path prescribes: the proof row first, then
-- DELETE FROM users (cascades notes -> lines, and price_refs).
-- -----------------------------------------------------------------------------
INSERT INTO data_erasure_requests (user_id, email, reason)
SELECT id, email, 'TASK-DM-021 proof'
  FROM users WHERE name='Orphan A';

DELETE FROM users WHERE name='Orphan A';

-- -----------------------------------------------------------------------------
-- C1 -- the orphan product SURVIVES (count before == after)
-- -----------------------------------------------------------------------------
INSERT INTO t021_results
SELECT 'C1 orphan product survives',
       (SELECT count(*)::text FROM products WHERE name='Produto Orfao'), '1',
       CASE WHEN (SELECT count(*) FROM products WHERE name='Produto Orfao') = 1
            THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C1 total products unchanged',
       (SELECT count(*)::text FROM products), (SELECT products::text FROM t021_before),
       CASE WHEN (SELECT count(*) FROM products) = (SELECT products FROM t021_before)
            THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C1 orphan presentation survives',
       (SELECT count(*)::text FROM presentations pr JOIN products p ON p.id=pr.product_id
         WHERE p.name='Produto Orfao'), '1',
       CASE WHEN (SELECT count(*) FROM presentations pr JOIN products p ON p.id=pr.product_id
                   WHERE p.name='Produto Orfao') = 1 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C1 orphan wording survives',
       (SELECT count(*)::text FROM presentation_sources ps
          JOIN presentations pr ON pr.id=ps.presentation_id
          JOIN products p ON p.id=pr.product_id
         WHERE p.name='Produto Orfao'), '1',
       CASE WHEN (SELECT count(*) FROM presentation_sources ps
                    JOIN presentations pr ON pr.id=ps.presentation_id
                    JOIN products p ON p.id=pr.product_id
                   WHERE p.name='Produto Orfao') = 1 THEN 'PASS' ELSE 'FAIL' END;

-- -----------------------------------------------------------------------------
-- C2 -- the erasure removed the purchase data (contagem antes/depois)
-- -----------------------------------------------------------------------------
INSERT INTO t021_results
SELECT 'C2 line_items removed (before -> after)',
       (SELECT line_items::text FROM t021_before) || ' -> ' || (SELECT count(*)::text FROM line_items),
       '1 -> 0',
       CASE WHEN (SELECT line_items FROM t021_before) = 1
             AND (SELECT count(*) FROM line_items) = 0 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C2 purchase_notes removed (before -> after)',
       (SELECT notes::text FROM t021_before) || ' -> ' || (SELECT count(*)::text FROM purchase_notes),
       '1 -> 0',
       CASE WHEN (SELECT notes FROM t021_before) = 1
             AND (SELECT count(*) FROM purchase_notes) = 0 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C2 price_refs survive (owned by B)',
       (SELECT count(*)::text FROM price_refs), (SELECT price_refs::text FROM t021_before),
       CASE WHEN (SELECT count(*) FROM price_refs) = (SELECT price_refs FROM t021_before)
            THEN 'PASS' ELSE 'FAIL' END;

-- -----------------------------------------------------------------------------
-- C3 -- v_catalog_coverage reports the orphan with has_history = false
-- -----------------------------------------------------------------------------
INSERT INTO t021_results
SELECT 'C3 orphan has_history = false',
       (SELECT has_history::text FROM v_catalog_coverage WHERE product_name='Produto Orfao'),
       'false',
       CASE WHEN NOT (SELECT has_history FROM v_catalog_coverage
                       WHERE product_name='Produto Orfao') THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C3 orphan stores_count = 0',
       (SELECT stores_count::text FROM v_catalog_coverage WHERE product_name='Produto Orfao'),
       '0',
       CASE WHEN (SELECT stores_count FROM v_catalog_coverage
                   WHERE product_name='Produto Orfao') = 0 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C3 orphan last_seen_date IS NULL',
       coalesce((SELECT last_seen_date::text FROM v_catalog_coverage
                  WHERE product_name='Produto Orfao'), 'NULL'), 'NULL',
       CASE WHEN (SELECT last_seen_date FROM v_catalog_coverage
                   WHERE product_name='Produto Orfao') IS NULL THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C3 comparable product still has history',
       (SELECT has_history::text FROM v_catalog_coverage
         WHERE product_name='Produto Comparavel'), 'true',
       CASE WHEN (SELECT has_history FROM v_catalog_coverage
                   WHERE product_name='Produto Comparavel') THEN 'PASS' ELSE 'FAIL' END;

-- -----------------------------------------------------------------------------
-- C4 -- the orphan is absent from v_best_price and v_current_prices
-- -----------------------------------------------------------------------------
INSERT INTO t021_results
SELECT 'C4 orphan absent from v_best_price (0 rows, no error)',
       (SELECT count(*)::text FROM v_best_price WHERE product_name='Produto Orfao'), '0',
       CASE WHEN (SELECT count(*) FROM v_best_price WHERE product_name='Produto Orfao') = 0
            THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C4 orphan absent from v_current_prices (0 rows)',
       (SELECT count(*)::text FROM v_current_prices WHERE product_name='Produto Orfao'), '0',
       CASE WHEN (SELECT count(*) FROM v_current_prices WHERE product_name='Produto Orfao') = 0
            THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C4 no price was invented for the orphan',
       coalesce((SELECT best_price::text FROM v_best_price WHERE product_name='Produto Orfao'), 'NULL'),
       'NULL',
       CASE WHEN (SELECT best_price FROM v_best_price WHERE product_name='Produto Orfao') IS NULL
            THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C4 comparable product still comparable',
       (SELECT count(*)::text FROM v_best_price WHERE product_name='Produto Comparavel'), '1',
       CASE WHEN (SELECT count(*) FROM v_best_price WHERE product_name='Produto Comparavel') = 1
            THEN 'PASS' ELSE 'FAIL' END;

-- -----------------------------------------------------------------------------
-- C5 -- the orphan is REUSABLE: a new user buys the same product and the view
--       reports history again, with NO write to `products`.
-- This is the card's own scenario ("outro usuário pode fazer o match e ganhar
-- comparação") and, at the same time, the proof that a STORED marker would be
-- wrong: a cached `orphan_since` would still say "orphan" here, because nothing
-- fires on the insert to clear it.
-- -----------------------------------------------------------------------------
INSERT INTO users (name, email) VALUES ('New Buyer C', 'buyer.c@example.com');

INSERT INTO purchase_notes (user_id, store_id, purchase_date, amount_paid)
SELECT (SELECT id FROM users WHERE name='New Buyer C'),
       (SELECT id FROM stores WHERE trade_name='TWO'),
       DATE '2026-09-10', 5.20;

INSERT INTO line_items (note_id, product_id, presentation_id, line_no,
                        unit_price, quantity, line_total)
SELECT (SELECT n.id FROM purchase_notes n JOIN users u ON u.id=n.user_id
         WHERE u.name='New Buyer C'),
       p.id, pr.id, 1, 5.20, 1, 5.20
  FROM products p JOIN presentations pr ON pr.product_id=p.id
 WHERE p.name='Produto Orfao';

INSERT INTO t021_results
SELECT 'C5 reused orphan has_history back to true (no writer)',
       (SELECT has_history::text FROM v_catalog_coverage WHERE product_name='Produto Orfao'),
       'true',
       CASE WHEN (SELECT has_history FROM v_catalog_coverage
                   WHERE product_name='Produto Orfao') THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C5 reused orphan stores_count reflects the new store',
       (SELECT stores_count::text FROM v_catalog_coverage WHERE product_name='Produto Orfao'), '1',
       CASE WHEN (SELECT stores_count FROM v_catalog_coverage
                   WHERE product_name='Produto Orfao') = 1 THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C5 reused orphan last_seen_date is the new purchase',
       (SELECT last_seen_date::text FROM v_catalog_coverage WHERE product_name='Produto Orfao'),
       '2026-09-10',
       CASE WHEN (SELECT last_seen_date FROM v_catalog_coverage
                   WHERE product_name='Produto Orfao') = DATE '2026-09-10'
            THEN 'PASS' ELSE 'FAIL' END;

-- -----------------------------------------------------------------------------
-- C6 -- NO migration was needed: db/011 added no column and no trigger
-- -----------------------------------------------------------------------------
INSERT INTO t021_results
SELECT 'C6 products has no orphan marker column',
       (SELECT count(*)::text FROM information_schema.columns
         WHERE table_name='products' AND column_name LIKE '%orphan%'), '0',
       CASE WHEN (SELECT count(*) FROM information_schema.columns
                   WHERE table_name='products' AND column_name LIKE '%orphan%') = 0
            THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C6 products keeps only its own touch trigger',
       (SELECT count(*)::text FROM pg_trigger
         WHERE tgrelid='products'::regclass AND NOT tgisinternal), '1',
       CASE WHEN (SELECT count(*) FROM pg_trigger
                   WHERE tgrelid='products'::regclass AND NOT tgisinternal) = 1
            THEN 'PASS' ELSE 'FAIL' END;

INSERT INTO t021_results
SELECT 'C6 v_catalog_coverage is a VIEW',
       (SELECT count(*)::text FROM pg_views WHERE viewname='v_catalog_coverage'), '1',
       CASE WHEN (SELECT count(*) FROM pg_views WHERE viewname='v_catalog_coverage') = 1
            THEN 'PASS' ELSE 'FAIL' END;

-- -----------------------------------------------------------------------------
-- Report
-- -----------------------------------------------------------------------------
\echo ''
\echo '--- TASK-DM-021: orphan visibility after an LGPD erasure ---'
SELECT check_name, observed, expected, result FROM t021_results ORDER BY check_name;

SELECT 'TOTAL' AS check_name,
       count(*) FILTER (WHERE result='PASS')::text || '/' || count(*)::text AS observed,
       'all PASS' AS expected,
       CASE WHEN count(*) FILTER (WHERE result='FAIL') = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM t021_results;

ROLLBACK;

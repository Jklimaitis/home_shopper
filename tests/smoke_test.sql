-- home_shopper: fail-fast domain assertions, PostgreSQL 16.
-- stdin: psql -X -A -t -v ON_ERROR_STOP=1 < tests/smoke_test.sql
-- Receipt amounts/descriptions retain the anonymised 14-line fixture.
-- All identities, emails, CNPJs and access keys are synthetic.
-- No job, automatic consolidation or LGPD compliance is implied.
-- All helpers/data are transaction-local. Audit sequence gaps can remain
-- after rollback (sequences are not transactional); audit rows cannot.
BEGIN;
CREATE TEMP TABLE test_results (label TEXT PRIMARY KEY) ON COMMIT DROP;
CREATE FUNCTION pg_temp.assert_true(actual BOOLEAN, label TEXT)
RETURNS VOID LANGUAGE plpgsql AS $$
BEGIN
    IF actual IS DISTINCT FROM TRUE THEN
        RAISE EXCEPTION 'Assertion failed: % (actual=%)', label, actual;
    END IF;
    INSERT INTO pg_temp.test_results VALUES (label);
END;
$$;
-- Unique sentinel: runner replaces TRUE with FALSE and NULL in memory.
SELECT pg_temp.assert_true(TRUE, 'assertion_helper_accepts_true');
SELECT pg_temp.assert_true(
    NOT EXISTS (
        SELECT 1 FROM pg_constraint c
        JOIN pg_namespace n ON n.oid = c.connamespace
        WHERE n.nspname = 'public' AND c.conname !~ '^(pk|uk|ck|fk)_'
    ), 'schema_constraints_follow_named_convention');
DO $$
DECLARE rejected BOOLEAN := FALSE;
BEGIN
    BEGIN
        PERFORM pg_temp.assert_true(FALSE, 'negative_control_false');
    EXCEPTION WHEN raise_exception THEN
        rejected := SQLERRM = 'Assertion failed: negative_control_false (actual=f)';
    END;
    PERFORM pg_temp.assert_true(rejected, 'assertion_helper_rejects_false');
    rejected := FALSE;
    BEGIN
        PERFORM pg_temp.assert_true(NULL, 'negative_control_null');
    EXCEPTION WHEN raise_exception THEN
        rejected := SQLERRM = 'Assertion failed: negative_control_null (actual=<NULL>)';
    END;
    PERFORM pg_temp.assert_true(rejected, 'assertion_helper_rejects_null');
END $$;
CREATE TEMP TABLE fixture_context ON COMMIT DROP AS
SELECT gen_random_uuid() AS user_a, gen_random_uuid() AS user_b,
       gen_random_uuid() AS store_a, gen_random_uuid() AS store_b,
       gen_random_uuid() AS category, gen_random_uuid() AS receipt_main,
       gen_random_uuid() AS receipt_discount, gen_random_uuid() AS receipt_empty,
       gen_random_uuid() AS note_main, gen_random_uuid() AS note_other,
       gen_random_uuid() AS note_rollback;
INSERT INTO users (id,name,email)
SELECT user_a,'HS smoke A',user_a::text || '@example.invalid' FROM fixture_context
UNION ALL
SELECT user_b,'HS smoke B',user_b::text || '@example.invalid' FROM fixture_context;
INSERT INTO stores (id,name,cnpj,ibge_code)
SELECT store_a,'HS smoke Alpha','00000000000000','3550308' FROM fixture_context
UNION ALL
SELECT store_b,'HS smoke Beta','00000000000001','3550308' FROM fixture_context; -- cnpj-sintetico-ok
INSERT INTO categories (id,name)
SELECT category,'HS smoke ' || category::text FROM fixture_context;
CREATE TEMP TABLE fixture_products (
    product_id UUID DEFAULT gen_random_uuid(),
    presentation_id UUID DEFAULT gen_random_uuid(),
    line_no SMALLINT PRIMARY KEY,
    name TEXT, brand TEXT, sale_unit TEXT, factor_base NUMERIC,
    description TEXT, expected_key TEXT, expected_price NUMERIC
) ON COMMIT DROP;
INSERT INTO fixture_products
    (line_no,name,brand,sale_unit,factor_base,description,expected_key,expected_price)
VALUES
 (1,'Chicken leg Swift','Swift','pc',1000,'COXA DE FRANGO SWIFT 1 kg','coxa de frango swift 1 kg',0.01190000),
 (5,'Minced beef Combo','Combo','pc',1000,'CARNE MOIDA COMBO 1kg','carne moida combo 1kg',0.02990000),
 (6,'Surimi sticks Swift','Swift','pc',250,'KANI KAMA SWIFT 250 g','kani kama swift 250 g',0.04360000),
 (8,'Beef tripe Combo','Combo','kg',1000,'CUPIM COMBO kg','cupim combo kg',0.03990000);
INSERT INTO products (id,name,category_id,brand,base_unit)
SELECT p.product_id,'HS smoke ' || p.name || ' ' || c.category::text,c.category,p.brand,'G'
FROM fixture_products p CROSS JOIN fixture_context c;
INSERT INTO presentations (id,product_id,sale_unit,factor_base,description_raw,description_norm)
SELECT presentation_id,product_id,sale_unit,factor_base,description,description FROM fixture_products;
INSERT INTO staging_receipts (id,user_id,source,source_ref,store_id,total_gross,discount_total,amount_paid)
SELECT receipt_main,user_a,'SEFAZ',repeat('0',44),store_a,337.00,0,337.00 FROM fixture_context;
INSERT INTO staging_lines (receipt_id,line_no,description_raw,store_code,sale_unit,quantity,
                           unit_price,discount_line,line_total,product_id,presentation_id,match_source)
SELECT c.receipt_main,v.line_no,v.description,v.store_code,v.sale_unit,v.quantity,v.unit_price,0,
       v.line_total,p.product_id,p.presentation_id,
       CASE WHEN v.line_no = 8 THEN 'MANUAL'::match_source
            WHEN p.product_id IS NOT NULL THEN 'DESCRIPTION'::match_source ELSE 'NONE'::match_source END
FROM (VALUES
 (1,'COXA DE FRANGO SWIFT 1 kg','6169180','pc',1,11.90,11.90),
 (2,'PALITINHO DE TAPIOCA NUU 300 g','6222760','pc',1,14.90,14.90),
 (3,'BIFE DO VAZIO IQF SWIFT 1kg','6217690','pc',1,45.90,45.90),
 (4,'MILHO MEIA ESPIGA SWIFT 1,02 kg','6232250','pc',1,18.90,18.90),
 (5,'CARNE MOIDA COMBO 1kg','6220110','pc',1,29.90,29.90),
 (6,'KANI KAMA SWIFT 250 g','6187250','pc',1,10.90,10.90),
 (7,'COSTELA DIANTEIRO CUBOS SWIFT 1 kg','6213940','pc',1,42.90,42.90),
 (8,'CUPIM COMBO kg','6221920','kg',1.446,39.90,57.70),
 (9,'MANDIOCA TOLETE SWIFT 1,02 kg','6232010','pc',1,13.90,13.90),
 (10,'FILE DE PEITO BDJ SEARA 1 kg','6229530','pc',1,18.90,18.90),
 (11,'FILE DE POLACA DO ALASKA SWIFT 500 g','6224930','pc',1,17.90,17.90),
 (12,'FILE DE PESCADA SWIFT 500 g','6171010','pc',1,24.90,24.90),
 (13,'MOELA FRANGO ALM SEARA 1 kg','6169080','pc',1,15.50,15.50),
 (14,'SOBRECOHA DE FRANGO SWIFT 1 kg','6169190','pc',1,12.90,12.90)
) v(line_no,description,store_code,sale_unit,quantity,unit_price,line_total)
CROSS JOIN fixture_context c LEFT JOIN fixture_products p ON p.line_no = v.line_no;
SELECT pg_temp.assert_true(
    (SELECT count(*) = 14 AND sum(line_total) = 337.00 FROM staging_lines
     WHERE receipt_id = (SELECT receipt_main FROM fixture_context)),
    'A1_receipt_has_14_lines_and_337_gross');
SELECT pg_temp.assert_true(
    (SELECT total_computed = 337.00 AND divergence_cents = 0 FROM staging_receipts
     WHERE id = (SELECT receipt_main FROM fixture_context)),
    'A1_checksum_trigger_uses_rounded_line_totals');
-- Exercise UPDATE, discarded exclusion and DELETE, restoring the fixture.
UPDATE staging_lines SET line_total = 12.91
WHERE receipt_id = (SELECT receipt_main FROM fixture_context) AND line_no = 14;
SELECT pg_temp.assert_true(
    (SELECT total_computed = 337.01 AND divergence_cents = -1 FROM staging_receipts
     WHERE id = (SELECT receipt_main FROM fixture_context)),
    'A1_checksum_updates_and_preserves_cent_divergence');
UPDATE staging_lines SET line_total = 12.90,discarded = TRUE
WHERE receipt_id = (SELECT receipt_main FROM fixture_context) AND line_no = 14;
SELECT pg_temp.assert_true(
    (SELECT total_computed = 324.10 AND divergence_cents = 1290 FROM staging_receipts
     WHERE id = (SELECT receipt_main FROM fixture_context)),
    'A1_checksum_excludes_discarded_lines');
DELETE FROM staging_lines
WHERE receipt_id = (SELECT receipt_main FROM fixture_context) AND line_no = 14;
SELECT pg_temp.assert_true(
    (SELECT total_computed = 324.10 AND divergence_cents = 1290 FROM staging_receipts
     WHERE id = (SELECT receipt_main FROM fixture_context)),
    'A1_checksum_handles_delete');
INSERT INTO staging_lines (receipt_id,line_no,description_raw,store_code,sale_unit,quantity,unit_price,line_total)
SELECT receipt_main,14,'SOBRECOHA DE FRANGO SWIFT 1 kg','6169190','pc',1,12.90,12.90 FROM fixture_context;
-- Discount fixture persists through the real trigger, not constant arithmetic.
INSERT INTO staging_receipts (id,user_id,source,store_id,total_gross,discount_total,amount_paid)
SELECT receipt_discount,user_a,'MANUAL',store_a,550.93,6.00,544.93 FROM fixture_context;
INSERT INTO staging_lines (receipt_id,line_no,description_raw,sale_unit,quantity,unit_price,line_total)
SELECT c.receipt_discount,v.line_no,'HS synthetic discount line ' || v.line_no,'pc',1,v.amount,v.amount
FROM (VALUES (1,46.84),(2,43.97),(3,95.71),(4,46.31),(5,28.90),(6,28.90),(7,28.90),
             (8,49.90),(9,49.90),(10,34.90),(11,39.90),(12,32.90),(13,23.90)) v(line_no,amount)
CROSS JOIN fixture_context c;
SELECT pg_temp.assert_true(
    (SELECT total_gross = 550.93 AND total_computed = 550.93 AND discount_total = 6.00
            AND amount_paid = 544.93 AND divergence_cents = 0 FROM staging_receipts
     WHERE id = (SELECT receipt_discount FROM fixture_context)),
    'A2_discounted_receipt_checks_gross_not_paid');
-- Simulate explicit review/consolidation; there is no ingestion job here.
SELECT pg_temp.assert_true(
    (SELECT lines_to_review = 14 AND unmatched_lines = 10 AND total_lines = 14 FROM v_review_queue
     WHERE staging_receipt_id = (SELECT receipt_main FROM fixture_context)),
    'A9_queue_counts_unreviewed_and_unmatched_separately');
UPDATE staging_lines SET reviewed = TRUE
WHERE receipt_id = (SELECT receipt_main FROM fixture_context) AND product_id IS NOT NULL;
SELECT pg_temp.assert_true(
    (SELECT lines_to_review = 10 AND unmatched_lines = 10 AND total_lines = 14 FROM v_review_queue
     WHERE staging_receipt_id = (SELECT receipt_main FROM fixture_context)),
    'A9_reviewed_matches_leave_only_ten_to_review');
-- A valid transaction-local actor avoids the audit trigger's UUID cast of ''.
DO $$ BEGIN
    PERFORM set_config('app.user_id',(SELECT user_a::text FROM fixture_context),TRUE);
END $$;
INSERT INTO purchase_notes (id,user_id,store_id,staging_receipt_id,access_key,purchase_date,amount_paid,payment_method)
SELECT c.note_main,c.user_a,c.store_a,r.id,repeat('0',44),DATE '2026-07-10',r.amount_paid,'Credit card'
FROM fixture_context c JOIN staging_receipts r ON r.id = c.receipt_main;
INSERT INTO line_items (note_id,product_id,presentation_id,line_no,unit_price,quantity,discount_line,line_total)
SELECT c.note_main,l.product_id,l.presentation_id,l.line_no,l.unit_price,l.quantity,l.discount_line,l.line_total
FROM fixture_context c JOIN staging_lines l ON l.receipt_id = c.receipt_main
WHERE l.product_id IS NOT NULL AND l.reviewed AND NOT l.discarded;
SELECT pg_temp.assert_true(
    (SELECT count(*) = 4 FROM line_items WHERE note_id = (SELECT note_main FROM fixture_context)),
    'A3_consolidates_exactly_four_reviewed_matches');
-- Literal per-gram expectations, not the trigger's formula repeated.
SELECT pg_temp.assert_true(
    (SELECT count(*) = 4 AND bool_and(i.base_price = p.expected_price AND i.base_unit = 'G')
     FROM line_items i JOIN fixture_products p ON p.product_id = i.product_id
     WHERE i.note_id = (SELECT note_main FROM fixture_context)),
    'A4_normalized_prices_match_four_literal_expectations');
SELECT pg_temp.assert_true(
    (SELECT quantity = 1.446 AND line_total = 57.70 AND base_price = 0.03990000 FROM line_items
     WHERE note_id = (SELECT note_main FROM fixture_context) AND line_no = 8),
    'A4_by_weight_quantity_does_not_change_price_reference');
DO $$
DECLARE blocked BOOLEAN := FALSE;
BEGIN
    BEGIN
        INSERT INTO line_items (note_id,product_id,presentation_id,line_no,unit_price,quantity,line_total)
        SELECT c.note_main,p.product_id,NULL,99,10,1,10
        FROM fixture_context c CROSS JOIN fixture_products p WHERE p.line_no = 1;
    EXCEPTION WHEN check_violation OR not_null_violation THEN blocked := TRUE;
    END;
    PERFORM pg_temp.assert_true(blocked,'A5_missing_presentation_rejected');
    blocked := FALSE;
    BEGIN
        INSERT INTO line_items (note_id,product_id,presentation_id,line_no,unit_price,quantity,line_total)
        SELECT c.note_main,p.product_id,other.presentation_id,99,10,1,10
        FROM fixture_context c CROSS JOIN fixture_products p CROSS JOIN fixture_products other
        WHERE p.line_no = 1 AND other.line_no = 6;
    EXCEPTION WHEN check_violation OR foreign_key_violation THEN blocked := TRUE;
    END;
    PERFORM pg_temp.assert_true(blocked,'R_coherent_product_presentation_in_trusted_layer');
    blocked := FALSE;
    BEGIN
        UPDATE staging_lines SET presentation_id = (SELECT presentation_id FROM fixture_products WHERE line_no = 6)
        WHERE receipt_id = (SELECT receipt_main FROM fixture_context) AND line_no = 1;
    EXCEPTION WHEN foreign_key_violation THEN blocked := TRUE;
    END;
    PERFORM pg_temp.assert_true(blocked,'R_coherent_product_presentation_in_staging');
    blocked := FALSE;
    BEGIN
        INSERT INTO purchase_notes (user_id,store_id,access_key,purchase_date,amount_paid)
        SELECT user_id,store_id,access_key,purchase_date,amount_paid FROM purchase_notes
        WHERE id = (SELECT note_main FROM fixture_context);
    EXCEPTION WHEN unique_violation THEN blocked := TRUE;
    END;
    PERFORM pg_temp.assert_true(blocked,'A6_duplicate_access_key_per_user_rejected');
END $$;
INSERT INTO purchase_notes (id,user_id,store_id,access_key,purchase_date,amount_paid)
SELECT note_other,user_b,store_a,repeat('0',44),DATE '2026-07-10',50 FROM fixture_context;
SELECT pg_temp.assert_true(
    (SELECT count(*) = 2 FROM purchase_notes
     WHERE id IN (SELECT note_main FROM fixture_context UNION ALL SELECT note_other FROM fixture_context)),
    'A6_same_access_key_allowed_for_different_users');
SELECT pg_temp.assert_true(
    (SELECT count(*) = 6 AND bool_and(data_type = 'numeric') FROM information_schema.columns
     WHERE table_schema = 'public' AND (table_name,column_name) IN
       (('purchase_notes','amount_paid'),('line_items','unit_price'),('line_items','line_total'),
        ('line_items','base_price'),('staging_receipts','total_gross'),('price_refs','base_price'))),
    'A7_money_and_normalized_prices_use_numeric');
SELECT pg_temp.assert_true(
    (SELECT count(*) = 5
            AND count(*) FILTER (WHERE table_name = 'purchase_notes' AND operation = 'INSERT') = 1
            AND count(*) FILTER (WHERE table_name = 'line_items' AND operation = 'INSERT') = 4
            AND bool_and(user_id = c.user_a AND after_data IS NOT NULL)
     FROM audit_log a CROSS JOIN fixture_context c
     WHERE a.record_id = c.note_main OR a.record_id IN (SELECT id FROM line_items WHERE note_id = c.note_main)),
    'A8_audit_records_note_and_four_lines_with_actor');
SELECT pg_temp.assert_true(
    (SELECT total_spent = 337.00 AND note_count = 1 AND month = DATE '2026-07-01' FROM v_monthly_spend
     WHERE user_id = (SELECT user_a FROM fixture_context) AND store_id = (SELECT store_a FROM fixture_context)),
    'A10_monthly_spend_uses_fixture_paid_amount');
-- Grouping/count only: do not freeze the known cross-presentation weighting
-- issue in v_price_aggregation as if it were a domain guarantee.
SELECT pg_temp.assert_true(
    (SELECT count(*) = 4 AND bool_and(purchase_count = 1) FROM v_price_aggregation
     WHERE user_id = (SELECT user_a FROM fixture_context)),
    'A10_aggregation_exposes_four_product_groups');
SELECT pg_temp.assert_true(
    (SELECT count(*) = 4 AND bool_and(pr.match_key = p.expected_key)
     FROM presentations pr JOIN fixture_products p ON pr.id = p.presentation_id),
    'R1_match_keys_preserve_uppercase_receipt_text');
-- Do not claim accent removal or that '1kg' and '1 kg' are equivalent.
SELECT pg_temp.assert_true(
    (SELECT count(DISTINCT match_key) = 4 FROM presentations
     WHERE id IN (SELECT presentation_id FROM fixture_products)),
    'R1_fixture_match_keys_do_not_collide');
DO $$
DECLARE fresh UUID; blocked BOOLEAN := FALSE;
BEGIN
    INSERT INTO products (name,category_id,brand,base_unit)
    SELECT 'HS fresh ' || category::text,category,NULL,'G' FROM fixture_context RETURNING id INTO fresh;
    BEGIN
        INSERT INTO products (name,category_id,brand,base_unit)
        SELECT name,category_id,NULL,base_unit FROM products WHERE id = fresh;
    EXCEPTION WHEN unique_violation THEN blocked := TRUE;
    END;
    PERFORM pg_temp.assert_true(blocked,'R2_duplicate_product_with_null_brand_rejected');
END $$;
SELECT pg_temp.assert_true(enum_range(NULL::base_unit)::TEXT[] = ARRAY['UN','G','ML'],
                           'R5_enum_contains_exact_smallest_units');
-- Two store-specific wordings link to one product, no store codes required.
INSERT INTO presentations (product_id,sale_unit,factor_base,description_raw,description_norm,store_id)
SELECT p.product_id,'pc',1000,'FRANGO ALPHA 1KG','FRANGO ALPHA 1KG',c.store_a
FROM fixture_products p CROSS JOIN fixture_context c WHERE p.line_no = 1
UNION ALL
SELECT p.product_id,'pc',1000,'FRANGO BETA 1KG','FRANGO BETA 1KG',c.store_b
FROM fixture_products p CROSS JOIN fixture_context c WHERE p.line_no = 1;
SELECT pg_temp.assert_true(
    (SELECT count(*) = 3 AND count(DISTINCT product_id) = 1 AND count(DISTINCT store_id) = 2
     FROM presentations WHERE product_id = (SELECT product_id FROM fixture_products WHERE line_no = 1)),
    'R4_one_product_supports_global_and_two_store_wordings');
SELECT pg_temp.assert_true(
    NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'
                AND table_name IN ('products','presentations') AND column_name LIKE '%code%')
    AND EXISTS (SELECT 1 FROM staging_lines WHERE receipt_id = (SELECT receipt_main FROM fixture_context)
                AND line_no = 1 AND store_code = '6169180'),
    'R4_store_code_remains_staging_search_aid_not_identity');
-- No price_refs population job exists here: insert synthetic references
-- directly for nonempty current/best views with different dates and tenants.
INSERT INTO price_refs (user_id,product_id,store_id,ref_date,base_price,base_unit)
SELECT c.user_a,p.product_id,c.store_a,DATE '2026-07-01',0.001,'G'::base_unit
FROM fixture_context c CROSS JOIN fixture_products p WHERE p.line_no = 1
UNION ALL
SELECT c.user_a,p.product_id,c.store_a,DATE '2026-07-10',0.012,'G'
FROM fixture_context c CROSS JOIN fixture_products p WHERE p.line_no = 1
UNION ALL
SELECT c.user_a,p.product_id,c.store_b,DATE '2026-07-09',0.010,'G'
FROM fixture_context c CROSS JOIN fixture_products p WHERE p.line_no = 1
UNION ALL
SELECT c.user_b,p.product_id,c.store_a,DATE '2026-08-01',0.002,'G'
FROM fixture_context c CROSS JOIN fixture_products p WHERE p.line_no = 1;
SELECT pg_temp.assert_true(
    (SELECT count(*) = 2 AND min(base_price) = 0.010 AND max(base_price) = 0.012
            AND count(*) FILTER (WHERE store_id = c.store_a AND ref_date = DATE '2026-07-10') = 1
            AND count(*) FILTER (WHERE store_id = c.store_b AND ref_date = DATE '2026-07-09') = 1
     FROM v_current_prices v CROSS JOIN fixture_context c WHERE v.user_id = c.user_a),
    'A10_current_prices_use_latest_per_user_product_store');
SELECT pg_temp.assert_true(
    (SELECT store_count = 2 AND best_price = 0.010 AND worst_price = 0.012
            AND spread_pct = 20.00 AND best_store_id = c.store_b
     FROM v_best_price v CROSS JOIN fixture_context c WHERE v.user_id = c.user_a),
    'A10_best_price_compares_two_current_store_prices');
SELECT pg_temp.assert_true(
    (SELECT count(*) = 1 AND min(base_price) = 0.002 FROM v_current_prices
     WHERE user_id = (SELECT user_b FROM fixture_context))
    AND NOT EXISTS (SELECT 1 FROM v_best_price WHERE user_id = (SELECT user_b FROM fixture_context)),
    'A10_views_do_not_mix_other_tenant_prices');
INSERT INTO staging_receipts (id,user_id,source,store_id)
SELECT receipt_empty,user_a,'OCR',store_a FROM fixture_context;
SELECT pg_temp.assert_true(
    (SELECT total_lines = 0 AND unmatched_lines = 0 AND lines_to_review = 0 FROM v_review_queue
     WHERE staging_receipt_id = (SELECT receipt_empty FROM fixture_context)),
    'A9_empty_receipt_remains_visible_for_review');
-- Audit-safe rollback without resetting app.user_id to ''.
SAVEPOINT audited_write;
INSERT INTO purchase_notes (id,user_id,store_id,purchase_date,amount_paid)
SELECT note_rollback,user_a,store_a,DATE '2026-07-10',1 FROM fixture_context;
ROLLBACK TO SAVEPOINT audited_write;
RELEASE SAVEPOINT audited_write;
SELECT pg_temp.assert_true(
    NOT EXISTS (SELECT 1 FROM purchase_notes WHERE id = (SELECT note_rollback FROM fixture_context))
    AND NOT EXISTS (SELECT 1 FROM audit_log WHERE record_id = (SELECT note_rollback FROM fixture_context)),
    'R_audited_write_rollback_removes_note_and_audit_rows');
-- Operational cascade only. Audit snapshots/actor and the erasure request
-- retain personal metadata: anonymisation/retention remains pending ADR.
-- This is NOT a guarantee of LGPD compliance or audit anonymisation.
DO $$
DECLARE u UUID := gen_random_uuid(); r UUID := gen_random_uuid();
        n UUID := gen_random_uuid(); item UUID := gen_random_uuid(); ref UUID := gen_random_uuid();
BEGIN
    INSERT INTO users (id,name,email) VALUES (u,'HS removal',u::text || '@example.invalid');
    PERFORM set_config('app.user_id',u::text,TRUE);
    INSERT INTO staging_receipts (id,user_id,source) VALUES (r,u,'MANUAL');
    INSERT INTO staging_lines (receipt_id,line_no,description_raw,sale_unit,quantity,unit_price,line_total)
    VALUES (r,1,'HS removal line','pc',1,10.90,10.90);
    INSERT INTO purchase_notes (id,user_id,store_id,staging_receipt_id,purchase_date,amount_paid)
    SELECT n,u,store_a,r,DATE '2026-07-10',10.90 FROM fixture_context;
    INSERT INTO line_items (id,note_id,product_id,presentation_id,line_no,unit_price,quantity,line_total)
    SELECT item,n,product_id,presentation_id,1,10.90,1,10.90 FROM fixture_products WHERE line_no = 6;
    INSERT INTO price_refs (id,user_id,product_id,store_id,ref_date,base_price,base_unit)
    SELECT ref,u,p.product_id,c.store_a,DATE '2026-07-10',0.0436,'G'
    FROM fixture_context c CROSS JOIN fixture_products p WHERE p.line_no = 6;
    INSERT INTO price_alerts (user_id,product_id,price_ref_id,alert_type,var_pct)
    SELECT u,product_id,ref,'PRICE_DROP',-1 FROM fixture_products WHERE line_no = 6;
    INSERT INTO data_erasure_requests (user_id,email,reason)
    VALUES (u,u::text || '@example.invalid','HS operational removal test');
    DELETE FROM users WHERE id = u;
    PERFORM pg_temp.assert_true(
        NOT EXISTS (SELECT 1 FROM users WHERE id = u)
        AND NOT EXISTS (SELECT 1 FROM staging_receipts WHERE user_id = u)
        AND NOT EXISTS (SELECT 1 FROM staging_lines WHERE receipt_id = r)
        AND NOT EXISTS (SELECT 1 FROM purchase_notes WHERE user_id = u)
        AND NOT EXISTS (SELECT 1 FROM line_items WHERE note_id = n)
        AND NOT EXISTS (SELECT 1 FROM price_refs WHERE user_id = u)
        AND NOT EXISTS (SELECT 1 FROM price_alerts WHERE user_id = u),
        'R3_operational_user_data_cascades_on_removal');
    PERFORM pg_temp.assert_true(
        EXISTS (SELECT 1 FROM data_erasure_requests WHERE user_id = u AND email = u::text || '@example.invalid'),
        'R3_erasure_request_survives_with_retained_email');
    PERFORM pg_temp.assert_true(
        (SELECT count(*) = 2 FROM audit_log WHERE user_id = u AND operation = 'DELETE' AND record_id IN (n,item))
        AND EXISTS (SELECT 1 FROM audit_log WHERE record_id = n AND operation = 'DELETE'
                    AND before_data->>'user_id' = u::text),
        'R3_audit_survives_with_retained_actor_and_purchase_snapshot');
    PERFORM pg_temp.assert_true(
        (SELECT count(*) = 4 FROM products WHERE id IN (SELECT product_id FROM fixture_products))
        AND (SELECT count(*) = 2 FROM stores
             WHERE id IN (SELECT store_a FROM fixture_context UNION ALL SELECT store_b FROM fixture_context)),
        'R3_shared_catalogue_survives_user_removal');
    PERFORM set_config('app.user_id',(SELECT user_a::text FROM fixture_context),TRUE);
END $$;
-- Exactly one machine-readable completion row, after every assertion.
SELECT 'HS_SQL_TESTS_COMPLETE:' || count(*) FROM test_results;
ROLLBACK;

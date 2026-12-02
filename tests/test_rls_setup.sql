-- test_rls_setup.sql
-- Setup de dados de teste para test_rls_hardening.sql e test_rls_isolation.sql
-- Execução: psql -U home_shopper -d home_shopper -f tests/test_rls_setup.sql (como superuser)
--
-- Schema real (db/001..db/021):
--   users: id, name, email, created_at, updated_at (sem password_hash)
--   user_credentials: user_id, password_hash (credential separada — LGPD)
--   purchase_notes: id, user_id, store_id, staging_receipt_id, access_key, purchase_date, amount_paid
--   line_items: id, note_id, product_id, presentation_id, line_no, unit_price, quantity, discount_line, line_total, base_price, base_unit
--   staging_receipts: id, user_id, source, source_ref, store_id, status, file_path, total_gross, discount_total, amount_paid, total_computed, divergence_cents, error_message, attempts
--   staging_lines: id, receipt_id, line_no, description_raw, store_code, sale_unit, quantity, unit_price, discount_line, line_total, product_id, presentation_id, match_source, match_note, reviewed, discarded
--   price_refs: id, user_id, product_id, store_id, ref_date, base_price, base_unit, min_30d, max_30d, var_pct_30d
--   price_alerts: id, user_id, product_id, price_ref_id, alert_type, var_pct, message, read
--   data_erasure_requests: id, user_id, email, notes_removed, items_removed, requested_at, executed_at, reason
--   audit_log: id, user_id, table_name, operation, record_id, before_data, after_data, occurred_at
--   stores: id, name, cnpj, ibge_code, trade_name
--   products: id, name, category_id, brand, base_unit
--   presentations: id, product_id, factor_base, content_kind, content_quantity, content_unit, container_type, multipack_quantity, sale_unit_recognized

\set ON_ERROR_STOP on

BEGIN;

-- Usuários de teste (sem password_hash — users não tem essa coluna)
INSERT INTO users (id, name, email, created_at, updated_at)
VALUES
  ('11111111-1111-1111-1111-111111111111', 'User A', 'user_a@test.com', NOW(), NOW()),
  ('22222222-2222-2222-2222-222222222222', 'User B', 'user_b@test.com', NOW(), NOW())
ON CONFLICT (id) DO NOTHING;

-- Credenciais (password_hash vive em user_credentials, não em users)
INSERT INTO user_credentials (user_id, password_hash)
VALUES
  ('11111111-1111-1111-1111-111111111111', 'hash_a'),
  ('22222222-2222-2222-2222-222222222222', 'hash_b')
ON CONFLICT (user_id) DO NOTHING;

-- Stores de teste (purchase_notes exige store_id com FK para stores)
INSERT INTO stores (id, name, cnpj, ibge_code)
VALUES
  ('66666666-6666-6666-6666-666666666666', 'Loja Teste A', '12345678000199', '3550308'),
  ('77777777-7777-7777-7777-777777777777', 'Loja Teste B', '12345678000188', '3550309')
ON CONFLICT (id) DO NOTHING;

-- Produtos e apresentações (necessários para line_items e price_refs)
-- Marca com procedência declarada: desde `db/039` produto com `brand` exige
-- `brand_status = 'com_marca'` e `brand_origem`. Fixture antiga gravava só a
-- marca e passou a violar `ck_products_brand_coerente`.
INSERT INTO products (id, name, brand, brand_status, brand_origem, base_unit)
VALUES
  ('88888888-8888-8888-8888-888888888888', 'Produto Teste A', 'Marca A', 'com_marca', 'derivado', 'UN'),
  ('99999999-9999-9999-9999-999999999999', 'Produto Teste B', 'Marca B', 'com_marca', 'derivado', 'G')
ON CONFLICT (id) DO NOTHING;

INSERT INTO presentations (id, product_id, factor_base, content_kind, content_quantity, content_unit, sale_unit_recognized)
VALUES
  ('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', '88888888-8888-8888-8888-888888888888', 1, 'FIXED', 1, 'UN', 'UN'),
  ('bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb', '99999999-9999-9999-9999-999999999999', 1, 'FIXED', 1, 'G', 'G')
ON CONFLICT (id) DO NOTHING;

-- staging_receipts de teste (2 para User A, 1 para User B)
INSERT INTO staging_receipts (id, user_id, source, store_id, status, total_gross, discount_total, amount_paid, total_computed)
VALUES
  ('10000000-0000-0000-0000-000000000001', '11111111-1111-1111-1111-111111111111', 'MANUAL', '66666666-6666-6666-6666-666666666666', 'PENDING', 100.00, 0, 100.00, 100.00),
  ('10000000-0000-0000-0000-000000000002', '11111111-1111-1111-1111-111111111111', 'MANUAL', '66666666-6666-6666-6666-666666666666', 'PENDING', 50.00, 0, 50.00, 50.00),
  ('10000000-0000-0000-0000-000000000003', '22222222-2222-2222-2222-222222222222', 'MANUAL', '77777777-7777-7777-7777-777777777777', 'PENDING', 75.00, 0, 75.00, 75.00)
ON CONFLICT (id) DO NOTHING;

-- staging_lines de teste (2 para o recibo 1 do User A, 1 para o recibo 3 do User B)
INSERT INTO staging_lines (id, receipt_id, line_no, description_raw, sale_unit, quantity, unit_price, discount_line, line_total, product_id, presentation_id, match_source)
VALUES
  ('20000000-0000-0000-0000-000000000001', '10000000-0000-0000-0000-000000000001', 1, 'PRODUTO TESTE A', 'UN', 1, 100.000, 0, 100.00, '88888888-8888-8888-8888-888888888888', 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 'MANUAL'),
  ('20000000-0000-0000-0000-000000000002', '10000000-0000-0000-0000-000000000001', 2, 'PRODUTO TESTE A', 'UN', 1, 50.000, 0, 50.00, '88888888-8888-8888-8888-888888888888', 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 'MANUAL'),
  ('20000000-0000-0000-0000-000000000003', '10000000-0000-0000-0000-000000000003', 1, 'PRODUTO TESTE B', 'G', 2, 37.500, 0, 75.00, '99999999-9999-9999-9999-999999999999', 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb', 'MANUAL')
ON CONFLICT (id) DO NOTHING;

-- purchase_notes de teste (2 para User A, 1 para User B)
INSERT INTO purchase_notes (id, user_id, store_id, staging_receipt_id, access_key, purchase_date, amount_paid)
VALUES
  ('44444444-4444-4444-4444-444444444444', '11111111-1111-1111-1111-111111111111', '66666666-6666-6666-6666-666666666666', '10000000-0000-0000-0000-000000000001', NULL, CURRENT_DATE, 100.00),
  ('55555555-5555-5555-5555-555555555555', '11111111-1111-1111-1111-111111111111', '66666666-6666-6666-6666-666666666666', NULL, NULL, CURRENT_DATE, 50.00),
  ('66666666-0000-0000-0000-000000000001', '22222222-2222-2222-2222-222222222222', '77777777-7777-7777-7777-777777777777', NULL, NULL, CURRENT_DATE, 75.00)
ON CONFLICT (id) DO NOTHING;

-- line_items de teste (2 para a nota 44444444 do User A, 1 para a nota 66666666 do User B)
INSERT INTO line_items (id, note_id, product_id, presentation_id, line_no, unit_price, quantity, discount_line, line_total, base_price, base_unit)
VALUES
  ('30000000-0000-0000-0000-000000000001', '44444444-4444-4444-4444-444444444444', '88888888-8888-8888-8888-888888888888', 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 1, 100.0000, 1, 0, 100.00, 100.00000000, 'UN'),
  ('30000000-0000-0000-0000-000000000002', '44444444-4444-4444-4444-444444444444', '88888888-8888-8888-8888-888888888888', 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa', 2, 50.0000, 1, 0, 50.00, 50.00000000, 'UN'),
  ('30000000-0000-0000-0000-000000000003', '66666666-0000-0000-0000-000000000001', '99999999-9999-9999-9999-999999999999', 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb', 1, 37.5000, 2, 0, 75.00, 37.50000000, 'G')
ON CONFLICT (id) DO NOTHING;

-- price_refs de teste (2 para User A, 1 para User B)
-- Nota: min_30d/max_30d/var_pct_30d/samples_30d/price_spread_pct foram
-- removidos em db/016. A única coluna de variação restante é price_change_pct.
INSERT INTO price_refs (id, user_id, product_id, store_id, ref_date, base_price, base_unit, price_change_pct)
VALUES
  ('b0000000-0000-0000-0000-000000000001', '11111111-1111-1111-1111-111111111111', '88888888-8888-8888-8888-888888888888', '66666666-6666-6666-6666-666666666666', CURRENT_DATE, 100.00000000, 'UN', -2.50),
  ('b0000000-0000-0000-0000-000000000002', '11111111-1111-1111-1111-111111111111', '99999999-9999-9999-9999-999999999999', '66666666-6666-6666-6666-666666666666', CURRENT_DATE, 37.50000000, 'G', 1.00),
  ('b0000000-0000-0000-0000-000000000003', '22222222-2222-2222-2222-222222222222', '88888888-8888-8888-8888-888888888888', '77777777-7777-7777-7777-777777777777', CURRENT_DATE, 90.00000000, 'UN', -1.00)
ON CONFLICT (id) DO NOTHING;

-- price_alerts de teste (2 para User A, 1 para User B)
INSERT INTO price_alerts (id, user_id, product_id, price_ref_id, alert_type, var_pct, message)
VALUES
  ('c0000000-0000-0000-0000-000000000001', '11111111-1111-1111-1111-111111111111', '88888888-8888-8888-8888-888888888888', 'b0000000-0000-0000-0000-000000000001', 'PRICE_DROP', -5.00, 'Preço caiu'),
  ('c0000000-0000-0000-0000-000000000002', '11111111-1111-1111-1111-111111111111', '99999999-9999-9999-9999-999999999999', 'b0000000-0000-0000-0000-000000000002', 'PRICE_RISE', 2.50, 'Preço subiu'),
  ('c0000000-0000-0000-0000-000000000003', '22222222-2222-2222-2222-222222222222', '88888888-8888-8888-8888-888888888888', 'b0000000-0000-0000-0000-000000000003', 'PRICE_DROP', -3.00, 'Preço caiu')
ON CONFLICT (id) DO NOTHING;

-- data_erasure_requests de teste (1 para cada usuário — user_id sem FK, não cascata)
INSERT INTO data_erasure_requests (id, user_id, email, notes_removed, items_removed, requested_at, executed_at, reason)
VALUES
  ('d0000000-0000-0000-0000-000000000001', '11111111-1111-1111-1111-111111111111', 'user_a@test.com', 2, 3, NOW(), NOW(), 'Teste User A'),
  ('d0000000-0000-0000-0000-000000000002', '22222222-2222-2222-2222-222222222222', 'user_b@test.com', 1, 1, NOW(), NOW(), 'Teste User B')
ON CONFLICT (id) DO NOTHING;

-- audit_log de teste (2 para User A, 1 para User B)
--
-- IDS SINTETICOS ALTOS, e DELETE antes de inserir, de proposito:
-- `audit_log.id` e `DEFAULT nextval(...)` e o trigger `tr_purchase_notes_audit`
-- grava uma linha de auditoria a cada escrita em `purchase_notes`. As
-- insercoes anteriores deste proprio setup ja consomem os ids 1..N (todas com
-- `user_id = NULL`). Com ids fixos 1,2,3 o `ON CONFLICT DO NOTHING` engolia o
-- fixture inteiro (`INSERT 0 0`), e as assercoes de audit_log viam 0 linhas —
-- passando ou falhando conforme a sequencia ja tivesse chegado a esses ids.
-- O DELETE torna o fixture deterministico e reexecutavel.
DELETE FROM audit_log WHERE id BETWEEN 900000001 AND 900000003;

INSERT INTO audit_log (id, user_id, table_name, operation, record_id, before_data, after_data, occurred_at)
VALUES
  (900000001, '11111111-1111-1111-1111-111111111111', 'purchase_notes', 'INSERT', '44444444-4444-4444-4444-444444444444', NULL, '{"id":"44444444-4444-4444-4444-444444444444"}', NOW()),
  (900000002, '11111111-1111-1111-1111-111111111111', 'purchase_notes', 'UPDATE', '44444444-4444-4444-4444-444444444444', '{"amount_paid":100.00}', '{"amount_paid":105.00}', NOW()),
  (900000003, '22222222-2222-2222-2222-222222222222', 'purchase_notes', 'INSERT', '66666666-0000-0000-0000-000000000001', NULL, '{"id":"66666666-0000-0000-0000-000000000001"}', NOW())
ON CONFLICT (id) DO NOTHING;

COMMIT;

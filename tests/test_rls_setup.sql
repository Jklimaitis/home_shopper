-- test_rls_setup.sql
-- Setup de dados de teste para test_rls_hardening.sql
-- Execução: psql -U home_shopper -d home_shopper -f tests/test_rls_setup.sql (como superuser)

\set ON_ERROR_STOP on

BEGIN;

-- Usuários de teste
INSERT INTO users (id, email, password_hash, created_at, updated_at)
VALUES
  ('11111111-1111-1111-1111-111111111111', 'user_a@test.com', 'hash_a', NOW(), NOW()),
  ('22222222-2222-2222-2222-222222222222', 'user_b@test.com', 'hash_b', NOW(), NOW())
ON CONFLICT (id) DO NOTHING;

-- Receipts de teste
INSERT INTO receipts (id, user_id, store_name, total_amount, purchased_at, created_at, updated_at)
VALUES
  ('44444444-4444-4444-4444-444444444444', '11111111-1111-1111-1111-111111111111', 'Loja A', 50.00, NOW(), NOW(), NOW()),
  ('55555555-5555-5555-5555-555555555555', '22222222-2222-2222-2222-222222222222', 'Loja B', 75.00, NOW(), NOW(), NOW())
ON CONFLICT (id) DO NOTHING;

COMMIT;

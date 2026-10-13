-- test_rls_setup.sql
-- Setup de dados de teste para test_rls_hardening.sql
-- Execução: psql -U home_shopper -d home_shopper -f tests/test_rls_setup.sql (como superuser)
--
-- Schema real (db/001..db/020):
--   users: id, name, email, created_at, updated_at (sem password_hash)
--   user_credentials: user_id, password_hash (credential separada — LGPD)
--   purchase_notes: id, user_id, store_id, purchase_date, amount_paid
--   stores: id, name, cnpj (FK obrigatória em purchase_notes)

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

-- Store de teste (purchase_notes exige store_id com FK para stores)
INSERT INTO stores (id, name, cnpj)
VALUES
  ('66666666-6666-6666-6666-666666666666', 'Loja Teste', '12345678000199')
ON CONFLICT (id) DO NOTHING;

-- Notas de compra de teste (purchase_notes, não receipts)
INSERT INTO purchase_notes (id, user_id, store_id, purchase_date, amount_paid)
VALUES
  ('44444444-4444-4444-4444-444444444444', '11111111-1111-1111-1111-111111111111', '66666666-6666-6666-6666-666666666666', CURRENT_DATE, 50.00),
  ('55555555-5555-5555-5555-555555555555', '22222222-2222-2222-2222-222222222222', '66666666-6666-6666-6666-666666666666', CURRENT_DATE, 75.00)
ON CONFLICT (id) DO NOTHING;

COMMIT;

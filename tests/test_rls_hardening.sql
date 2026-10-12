-- test_rls_hardening.sql
-- Teste negativo de Row Level Security
-- Execução: psql -U hs_app -d home_shopper -f tests/test_rls_hardening.sql
-- Requer que dados de teste existam (ver test_rls_setup.sql)

\set ON_ERROR_STOP on

-- ============================================================
-- TESTE 1: User A vê apenas seus próprios dados
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'TESTE 1a: User A vê próprios receipts' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM receipts;

SELECT 'TESTE 1b: User A NÃO vê receipts de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM receipts
WHERE user_id = '22222222-2222-2222-2222-222222222222';

-- ============================================================
-- TESTE 2: User A NÃO consegue inserir receipt para User B
-- ============================================================
SELECT 'TESTE 2: Insert cross-user bloqueado' AS test,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM (
  INSERT INTO receipts (id, user_id, store_name, total_amount, purchased_at)
  VALUES ('33333333-3333-3333-3333-333333333333', '22222222-2222-2222-2222-222222222222', 'Loja Teste', 99.99, NOW())
  RETURNING 1
) inserted;

-- ============================================================
-- TESTE 3: Sem GUC app.user_id, RLS bloqueia tudo
-- ============================================================
RESET app.user_id;

SELECT 'TESTE 3: Sem GUC, SELECT retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM receipts;

-- ============================================================
-- TESTE 4: User B vê apenas seus próprios dados
-- ============================================================
SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'TESTE 4a: User B vê próprios receipts' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM receipts;

SELECT 'TESTE 4b: User B NÃO vê receipts de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM receipts
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

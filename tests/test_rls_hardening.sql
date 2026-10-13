-- test_rls_hardening.sql
-- Teste negativo de Row Level Security
-- Execução: psql -U hs_app -d home_shopper -f tests/test_rls_hardening.sql
-- Requer que dados de teste existam (ver test_rls_setup.sql)
-- Deve rodar como hs_app (NOSUPERUSER, NOBYPASSRLS) — como superuser a RLS é inerte.

\set ON_ERROR_STOP on

-- ============================================================
-- TESTE 1: User A vê apenas seus próprios dados
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'TESTE 1a: User A vê próprias purchase_notes' AS test,
       COUNT(*) AS visible_count,
       -- O fixture (tests/test_rls_setup.sql) carrega DUAS notas para o User A
       -- (4444… e 5555…) e uma para o User B. Este numero tem de acompanhar o
       -- fixture: quando o PR #20 estendeu o fixture para cobrir as 9 tabelas,
       -- esta assercao ficou esperando 1 e passou a reprovar (medido em
       -- 2026-10-13, na verificacao do deploy).
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes;

SELECT 'TESTE 1b: User A NÃO vê purchase_notes de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes
WHERE user_id = '22222222-2222-2222-2222-222222222222';

-- ============================================================
-- TESTE 2: User A NÃO consegue inserir purchase_note para User B
-- ============================================================
DO $$
DECLARE
  blocked boolean := false;
BEGIN
  BEGIN
    INSERT INTO purchase_notes (id, user_id, store_id, purchase_date, amount_paid)
    VALUES ('33333333-3333-3333-3333-333333333333', '22222222-2222-2222-2222-222222222222', '66666666-6666-6666-6666-666666666666', CURRENT_DATE, 99.99);
  EXCEPTION
    WHEN insufficient_privilege OR check_violation THEN
      blocked := true;
  END;

  IF blocked THEN
    RAISE NOTICE 'TESTE 2: Insert cross-user bloqueado | PASS';
  ELSE
    RAISE EXCEPTION 'TESTE 2: Insert cross-user bloqueado | FAIL -- insert foi permitido';
  END IF;
END $$;

-- ============================================================
-- TESTE 3: Sem GUC app.user_id, RLS bloqueia tudo
-- ============================================================
RESET app.user_id;

SELECT 'TESTE 3: Sem GUC, SELECT retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes;

-- ============================================================
-- TESTE 4: User B vê apenas seus próprios dados
-- ============================================================
SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'TESTE 4a: User B vê próprias purchase_notes' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes;

SELECT 'TESTE 4b: User B NÃO vê purchase_notes de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

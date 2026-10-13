-- test_rls_mutation.sql
-- Prova por mutação: remover a policy de uma tabela deve derrubar a asserção dela.
-- Execução: psql -U home_shopper -d home_shopper -f tests/test_rls_mutation.sql (como superuser)
-- Requer que dados de teste existam (ver test_rls_setup.sql)
--
-- Estratégia: executa como superuser (para poder DROP/CREATE POLICY), mas cada
-- verificação de isolamento roda com SET ROLE hs_app — o mesmo papel que a
-- aplicação usa. Sem isso, a RLS é inerte e o teste não prova nada.
--
-- FORCE ROW LEVEL SECURITY (db/020) significa que, sem policy, o acesso é
-- NEGADO por padrão (deny by default). Então a prova por mutação verifica:
--   COM policy → usuário vê as próprias linhas (isolamento funciona)
--   SEM policy → usuário NÃO vê as próprias linhas (asserção original falha)
--
-- Se a asserção "vê as próprias linhas" continuar passando sem policy, o teste
-- é falso-positivo (algo além da policy está concedendo acesso).

\set ON_ERROR_STOP on

-- ============================================================
-- MUTAÇÃO 1: staging_receipts
-- ============================================================
DROP POLICY IF EXISTS staging_receipts_select_own ON staging_receipts;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT1: staging_receipts SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM staging_receipts;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY staging_receipts_select_own ON staging_receipts
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- MUTAÇÃO 2: purchase_notes
-- ============================================================
DROP POLICY IF EXISTS purchase_notes_select_own ON purchase_notes;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT2: purchase_notes SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM purchase_notes;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY purchase_notes_select_own ON purchase_notes
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- MUTAÇÃO 3: price_refs
-- ============================================================
DROP POLICY IF EXISTS price_refs_select_own ON price_refs;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT3: price_refs SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM price_refs;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY price_refs_select_own ON price_refs
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- MUTAÇÃO 4: price_alerts
-- ============================================================
DROP POLICY IF EXISTS price_alerts_select_own ON price_alerts;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT4: price_alerts SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM price_alerts;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY price_alerts_select_own ON price_alerts
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- MUTAÇÃO 5: user_credentials
-- ============================================================
DROP POLICY IF EXISTS user_credentials_select_own ON user_credentials;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT5: user_credentials SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM user_credentials;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY user_credentials_select_own ON user_credentials
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- MUTAÇÃO 6: data_erasure_requests
-- ============================================================
DROP POLICY IF EXISTS data_erasure_requests_select_own ON data_erasure_requests;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT6: data_erasure_requests SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM data_erasure_requests;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY data_erasure_requests_select_own ON data_erasure_requests
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- MUTAÇÃO 7: audit_log
-- ============================================================
DROP POLICY IF EXISTS audit_log_select_own ON audit_log;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT7: audit_log SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM audit_log;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY audit_log_select_own ON audit_log
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- MUTAÇÃO 8: staging_lines
-- ============================================================
DROP POLICY IF EXISTS staging_lines_select_own ON staging_lines;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT8: staging_lines SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM staging_lines;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY staging_lines_select_own ON staging_lines
  FOR SELECT TO hs_app
  USING (
    receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

-- ============================================================
-- MUTAÇÃO 9: line_items
-- ============================================================
DROP POLICY IF EXISTS line_items_select_own ON line_items;

SET ROLE hs_app;
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'MUT9: line_items SEM policy — User A NÃO vê próprias linhas' AS test,
       COUNT(*) AS own_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS (policy removida, acesso negado)' ELSE 'FAIL (acesso residual?)' END AS result
FROM line_items;

RESET app.user_id;
RESET ROLE;

-- Restaurar policy
CREATE POLICY line_items_select_own ON line_items
  FOR SELECT TO hs_app
  USING (
    note_id IN (
      SELECT id FROM purchase_notes
      WHERE user_id = app.current_user_id()
    )
  );

-- ============================================================
-- RESUMO
-- ============================================================
SELECT '=== MUTAÇÃO: 9 policies removidas e restauradas ===' AS summary;

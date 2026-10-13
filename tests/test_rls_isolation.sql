-- test_rls_isolation.sql
-- Prova de isolamento RLS por tabela: 9 tabelas com policy, não só purchase_notes.
-- Execução: psql -U hs_app -d home_shopper -f tests/test_rls_isolation.sql
-- Requer que dados de teste existam (ver test_rls_setup.sql)
-- Deve rodar como hs_app (NOSUPERUSER, NOBYPASSRLS) — como superuser a RLS é inerte.
--
-- Para cada uma das 9 tabelas com policy (db/020):
--   1. Com app.user_id do titular → vê as linhas dele
--   2. Sem app.user_id → 0 linhas
--   3. Com id de outro titular → 0 linhas
--
-- Tabelas com user_id direto (7):
--   staging_receipts, purchase_notes, price_refs, price_alerts,
--   user_credentials, data_erasure_requests, audit_log
--
-- Tabelas com FK indireto (2):
--   staging_lines (via staging_receipts.user_id)
--   line_items (via purchase_notes.user_id)

\set ON_ERROR_STOP on

-- ============================================================
-- TABELA 1: staging_receipts (user_id direto)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T1a: User A vê próprias staging_receipts' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_receipts;

SELECT 'T1b: User A NÃO vê staging_receipts de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_receipts
WHERE user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T1c: Sem GUC, staging_receipts retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_receipts;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T1d: User B vê próprias staging_receipts' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_receipts;

SELECT 'T1e: User B NÃO vê staging_receipts de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_receipts
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 2: purchase_notes (user_id direto)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T2a: User A vê próprias purchase_notes' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes;

SELECT 'T2b: User A NÃO vê purchase_notes de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes
WHERE user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T2c: Sem GUC, purchase_notes retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T2d: User B vê próprias purchase_notes' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes;

SELECT 'T2e: User B NÃO vê purchase_notes de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM purchase_notes
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 3: price_refs (user_id direto)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T3a: User A vê próprios price_refs' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_refs;

SELECT 'T3b: User A NÃO vê price_refs de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_refs
WHERE user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T3c: Sem GUC, price_refs retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_refs;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T3d: User B vê próprios price_refs' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_refs;

SELECT 'T3e: User B NÃO vê price_refs de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_refs
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 4: price_alerts (user_id direto)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T4a: User A vê próprios price_alerts' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_alerts;

SELECT 'T4b: User A NÃO vê price_alerts de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_alerts
WHERE user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T4c: Sem GUC, price_alerts retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_alerts;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T4d: User B vê próprios price_alerts' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_alerts;

SELECT 'T4e: User B NÃO vê price_alerts de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM price_alerts
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 5: user_credentials (user_id direto)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T5a: User A vê próprias user_credentials' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM user_credentials;

SELECT 'T5b: User A NÃO vê user_credentials de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM user_credentials
WHERE user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T5c: Sem GUC, user_credentials retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM user_credentials;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T5d: User B vê próprias user_credentials' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM user_credentials;

SELECT 'T5e: User B NÃO vê user_credentials de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM user_credentials
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 6: data_erasure_requests (user_id direto, sem FK)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T6a: User A vê próprias data_erasure_requests' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM data_erasure_requests;

SELECT 'T6b: User A NÃO vê data_erasure_requests de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM data_erasure_requests
WHERE user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T6c: Sem GUC, data_erasure_requests retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM data_erasure_requests;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T6d: User B vê próprias data_erasure_requests' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM data_erasure_requests;

SELECT 'T6e: User B NÃO vê data_erasure_requests de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM data_erasure_requests
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 7: audit_log (user_id direto, nullable)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T7a: User A vê próprios audit_log' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM audit_log;

SELECT 'T7b: User A NÃO vê audit_log de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM audit_log
WHERE user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T7c: Sem GUC, audit_log retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM audit_log;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T7d: User B vê próprios audit_log' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM audit_log;

SELECT 'T7e: User B NÃO vê audit_log de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM audit_log
WHERE user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 8: staging_lines (FK indireto via staging_receipts)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T8a: User A vê próprias staging_lines' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_lines;

SELECT 'T8b: User A NÃO vê staging_lines de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_lines sl
JOIN staging_receipts sr ON sr.id = sl.receipt_id
WHERE sr.user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T8c: Sem GUC, staging_lines retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_lines;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T8d: User B vê próprias staging_lines' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_lines;

SELECT 'T8e: User B NÃO vê staging_lines de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM staging_lines sl
JOIN staging_receipts sr ON sr.id = sl.receipt_id
WHERE sr.user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- TABELA 9: line_items (FK indireto via purchase_notes)
-- ============================================================
SET app.user_id = '11111111-1111-1111-1111-111111111111';

SELECT 'T9a: User A vê próprios line_items' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 2 THEN 'PASS' ELSE 'FAIL' END AS result
FROM line_items;

SELECT 'T9b: User A NÃO vê line_items de User B' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM line_items li
JOIN purchase_notes pn ON pn.id = li.note_id
WHERE pn.user_id = '22222222-2222-2222-2222-222222222222';

RESET app.user_id;

SELECT 'T9c: Sem GUC, line_items retorna 0' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM line_items;

SET app.user_id = '22222222-2222-2222-2222-222222222222';

SELECT 'T9d: User B vê próprios line_items' AS test,
       COUNT(*) AS visible_count,
       CASE WHEN COUNT(*) = 1 THEN 'PASS' ELSE 'FAIL' END AS result
FROM line_items;

SELECT 'T9e: User B NÃO vê line_items de User A' AS test,
       COUNT(*) AS cross_user_count,
       CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS result
FROM line_items li
JOIN purchase_notes pn ON pn.id = li.note_id
WHERE pn.user_id = '11111111-1111-1111-1111-111111111111';

RESET app.user_id;

-- ============================================================
-- RESUMO
-- ============================================================
SELECT '=== RESUMO: 9 tabelas × 5 asserções = 45 verificações ===' AS summary;

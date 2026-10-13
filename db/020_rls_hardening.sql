-- 020_rls_hardening.sql
-- Row Level Security para todas as tabelas com user_id ou FK indireto.
-- Policy: usuário só vê/insere/modifica dados onde user_id = current_setting('app.user_id')::uuid
-- NULLIF trata string vazia (RESET app.user_id) como NULL, que falha o cast e bloqueia o acesso.
--
-- Tabelas com user_id direto:
--   staging_receipts, purchase_notes, price_refs, price_alerts,
--   user_credentials, data_erasure_requests, audit_log
--
-- Tabelas com FK indireto:
--   staging_lines -> staging_receipts.user_id
--   line_items    -> purchase_notes.user_id
--
-- Tabelas SEM user_id (catálogo global, sem RLS por design — ADR-004):
--   categories, products, users, stores, synonyms, presentations,
--   presentation_sources, presentation_identifiers, category_attributes,
--   product_attributes, retention_policy
--
-- catalog_write_requests fica fora do RLS: não tem user_id, é um
-- ticket de catálogo com requested_by/reviewed_by como metadados de
-- ator (não FK, nullable), similar a audit_log mas sem política de
-- isolamento por usuário definida neste card.

-- ============================================================
-- ROLE: hs_app (NOSUPERUSER, NOBYPASSRLS, login, SEM SENHA)
-- A aplicação deve conectar como este papel, nunca como superuser.
-- A senha é definida no deploy a partir do .env, nunca versionada.
-- ============================================================

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'hs_app') THEN
    CREATE ROLE hs_app LOGIN NOSUPERUSER NOBYPASSRLS;
  END IF;
END
$$;

BEGIN;

-- ============================================================
-- ENABLE + FORCE ROW LEVEL SECURITY
-- ============================================================

-- Tabelas com user_id direto
ALTER TABLE staging_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE staging_receipts FORCE ROW LEVEL SECURITY;

ALTER TABLE purchase_notes ENABLE ROW LEVEL SECURITY;
ALTER TABLE purchase_notes FORCE ROW LEVEL SECURITY;

ALTER TABLE price_refs ENABLE ROW LEVEL SECURITY;
ALTER TABLE price_refs FORCE ROW LEVEL SECURITY;

ALTER TABLE price_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE price_alerts FORCE ROW LEVEL SECURITY;

ALTER TABLE user_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_credentials FORCE ROW LEVEL SECURITY;

ALTER TABLE data_erasure_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE data_erasure_requests FORCE ROW LEVEL SECURITY;

ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log FORCE ROW LEVEL SECURITY;

-- Tabelas com FK indireto
ALTER TABLE staging_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE staging_lines FORCE ROW LEVEL SECURITY;

ALTER TABLE line_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE line_items FORCE ROW LEVEL SECURITY;

-- ============================================================
-- HELPER FUNCTION: obtém user_id do contexto da aplicação
-- ============================================================

CREATE SCHEMA IF NOT EXISTS app;

CREATE OR REPLACE FUNCTION app.current_user_id()
RETURNS uuid
LANGUAGE sql
STABLE
AS $$
  SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
$$;

-- O papel de aplicação precisa executar a função; sem USAGE no schema a chamada
-- falha com "permission denied" e as policies bloqueiam silenciosamente.
GRANT USAGE ON SCHEMA app TO hs_app;
GRANT EXECUTE ON FUNCTION app.current_user_id() TO hs_app;

-- ============================================================
-- POLICIES: staging_receipts (user_id direto)
-- ============================================================

DROP POLICY IF EXISTS staging_receipts_select_own ON staging_receipts;
CREATE POLICY staging_receipts_select_own ON staging_receipts
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

DROP POLICY IF EXISTS staging_receipts_insert_own ON staging_receipts;
CREATE POLICY staging_receipts_insert_own ON staging_receipts
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS staging_receipts_update_own ON staging_receipts;
CREATE POLICY staging_receipts_update_own ON staging_receipts
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS staging_receipts_delete_own ON staging_receipts;
CREATE POLICY staging_receipts_delete_own ON staging_receipts
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: purchase_notes (user_id direto)
-- ============================================================

DROP POLICY IF EXISTS purchase_notes_select_own ON purchase_notes;
CREATE POLICY purchase_notes_select_own ON purchase_notes
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

DROP POLICY IF EXISTS purchase_notes_insert_own ON purchase_notes;
CREATE POLICY purchase_notes_insert_own ON purchase_notes
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS purchase_notes_update_own ON purchase_notes;
CREATE POLICY purchase_notes_update_own ON purchase_notes
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS purchase_notes_delete_own ON purchase_notes;
CREATE POLICY purchase_notes_delete_own ON purchase_notes
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: price_refs (user_id direto)
-- ============================================================

DROP POLICY IF EXISTS price_refs_select_own ON price_refs;
CREATE POLICY price_refs_select_own ON price_refs
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

DROP POLICY IF EXISTS price_refs_insert_own ON price_refs;
CREATE POLICY price_refs_insert_own ON price_refs
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS price_refs_update_own ON price_refs;
CREATE POLICY price_refs_update_own ON price_refs
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS price_refs_delete_own ON price_refs;
CREATE POLICY price_refs_delete_own ON price_refs
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: price_alerts (user_id direto)
-- ============================================================

DROP POLICY IF EXISTS price_alerts_select_own ON price_alerts;
CREATE POLICY price_alerts_select_own ON price_alerts
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

DROP POLICY IF EXISTS price_alerts_insert_own ON price_alerts;
CREATE POLICY price_alerts_insert_own ON price_alerts
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS price_alerts_update_own ON price_alerts;
CREATE POLICY price_alerts_update_own ON price_alerts
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS price_alerts_delete_own ON price_alerts;
CREATE POLICY price_alerts_delete_own ON price_alerts
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: user_credentials (user_id direto)
-- ============================================================

DROP POLICY IF EXISTS user_credentials_select_own ON user_credentials;
CREATE POLICY user_credentials_select_own ON user_credentials
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

DROP POLICY IF EXISTS user_credentials_insert_own ON user_credentials;
CREATE POLICY user_credentials_insert_own ON user_credentials
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS user_credentials_update_own ON user_credentials;
CREATE POLICY user_credentials_update_own ON user_credentials
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS user_credentials_delete_own ON user_credentials;
CREATE POLICY user_credentials_delete_own ON user_credentials
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: data_erasure_requests (user_id direto, sem FK)
-- ============================================================

DROP POLICY IF EXISTS data_erasure_requests_select_own ON data_erasure_requests;
CREATE POLICY data_erasure_requests_select_own ON data_erasure_requests
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

DROP POLICY IF EXISTS data_erasure_requests_insert_own ON data_erasure_requests;
CREATE POLICY data_erasure_requests_insert_own ON data_erasure_requests
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS data_erasure_requests_update_own ON data_erasure_requests;
CREATE POLICY data_erasure_requests_update_own ON data_erasure_requests
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS data_erasure_requests_delete_own ON data_erasure_requests;
CREATE POLICY data_erasure_requests_delete_own ON data_erasure_requests
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: audit_log (user_id nullable — ator metadata)
-- ============================================================

DROP POLICY IF EXISTS audit_log_select_own ON audit_log;
CREATE POLICY audit_log_select_own ON audit_log
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

DROP POLICY IF EXISTS audit_log_insert_own ON audit_log;
CREATE POLICY audit_log_insert_own ON audit_log
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS audit_log_update_own ON audit_log;
CREATE POLICY audit_log_update_own ON audit_log
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

DROP POLICY IF EXISTS audit_log_delete_own ON audit_log;
CREATE POLICY audit_log_delete_own ON audit_log
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: staging_lines (FK indireto via staging_receipts)
-- ============================================================

DROP POLICY IF EXISTS staging_lines_select_own ON staging_lines;
CREATE POLICY staging_lines_select_own ON staging_lines
  FOR SELECT TO hs_app
  USING (
    receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

DROP POLICY IF EXISTS staging_lines_insert_own ON staging_lines;
CREATE POLICY staging_lines_insert_own ON staging_lines
  FOR INSERT TO hs_app
  WITH CHECK (
    receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

DROP POLICY IF EXISTS staging_lines_update_own ON staging_lines;
CREATE POLICY staging_lines_update_own ON staging_lines
  FOR UPDATE TO hs_app
  USING (
    receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  )
  WITH CHECK (
    receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

DROP POLICY IF EXISTS staging_lines_delete_own ON staging_lines;
CREATE POLICY staging_lines_delete_own ON staging_lines
  FOR DELETE TO hs_app
  USING (
    receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

-- ============================================================
-- POLICIES: line_items (FK indireto via purchase_notes)
-- ============================================================

DROP POLICY IF EXISTS line_items_select_own ON line_items;
CREATE POLICY line_items_select_own ON line_items
  FOR SELECT TO hs_app
  USING (
    note_id IN (
      SELECT id FROM purchase_notes
      WHERE user_id = app.current_user_id()
    )
  );

DROP POLICY IF EXISTS line_items_insert_own ON line_items;
CREATE POLICY line_items_insert_own ON line_items
  FOR INSERT TO hs_app
  WITH CHECK (
    note_id IN (
      SELECT id FROM purchase_notes
      WHERE user_id = app.current_user_id()
    )
  );

DROP POLICY IF EXISTS line_items_update_own ON line_items;
CREATE POLICY line_items_update_own ON line_items
  FOR UPDATE TO hs_app
  USING (
    note_id IN (
      SELECT id FROM purchase_notes
      WHERE user_id = app.current_user_id()
    )
  )
  WITH CHECK (
    note_id IN (
      SELECT id FROM purchase_notes
      WHERE user_id = app.current_user_id()
    )
  );

DROP POLICY IF EXISTS line_items_delete_own ON line_items;
CREATE POLICY line_items_delete_own ON line_items
  FOR DELETE TO hs_app
  USING (
    note_id IN (
      SELECT id FROM purchase_notes
      WHERE user_id = app.current_user_id()
    )
  );

COMMIT;

-- ============================================================
-- GRANTS: hs_app precisa de permissões nas tabelas
-- Executar como superuser após a migration
-- ============================================================
GRANT USAGE ON SCHEMA public TO hs_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO hs_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO hs_app;

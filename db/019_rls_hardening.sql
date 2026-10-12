-- 019_rls_hardening.sql
-- Row Level Security para todas as tabelas com user_id ou FK indireto.
-- Policy: usuário só vê/insere/modifica dados onde user_id = current_setting('app.user_id')::uuid
-- NULLIF trata string vazia (RESET app.user_id) como NULL, que falha o cast e bloqueia o acesso.

-- Tabelas com user_id direto
-- categories, products, receipts, receipt_audits, price_alerts, user_credentials, staging_receipts

-- Tabelas com FK indireto (staging_lines -> staging_receipts.user_id, line_items -> receipts.user_id)

BEGIN;

-- ============================================================
-- ENABLE + FORCE ROW LEVEL SECURITY
-- ============================================================

-- Tabelas com user_id direto
ALTER TABLE categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE categories FORCE ROW LEVEL SECURITY;

ALTER TABLE products ENABLE ROW LEVEL SECURITY;
ALTER TABLE products FORCE ROW LEVEL SECURITY;

ALTER TABLE receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE receipts FORCE ROW LEVEL SECURITY;

ALTER TABLE receipt_audits ENABLE ROW LEVEL SECURITY;
ALTER TABLE receipt_audits FORCE ROW LEVEL SECURITY;

ALTER TABLE price_alerts ENABLE ROW LEVEL SECURITY;
ALTER TABLE price_alerts FORCE ROW LEVEL SECURITY;

ALTER TABLE user_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_credentials FORCE ROW LEVEL SECURITY;

ALTER TABLE staging_receipts ENABLE ROW LEVEL SECURITY;
ALTER TABLE staging_receipts FORCE ROW LEVEL SECURITY;

-- Tabelas com FK indireto
ALTER TABLE staging_lines ENABLE ROW LEVEL SECURITY;
ALTER TABLE staging_lines FORCE ROW LEVEL SECURITY;

ALTER TABLE line_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE line_items FORCE ROW LEVEL SECURITY;

-- ============================================================
-- HELPER FUNCTION: obtém user_id do contexto da aplicação
-- ============================================================

CREATE OR REPLACE FUNCTION app.current_user_id()
RETURNS uuid
LANGUAGE sql
STABLE
AS $$
  SELECT NULLIF(current_setting('app.user_id', true), '')::uuid
$$;

-- ============================================================
-- POLICIES: categories (user_id direto)
-- ============================================================

CREATE POLICY categories_select_own ON categories
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

CREATE POLICY categories_insert_own ON categories
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY categories_update_own ON categories
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY categories_delete_own ON categories
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: products (user_id direto)
-- ============================================================

CREATE POLICY products_select_own ON products
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

CREATE POLICY products_insert_own ON products
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY products_update_own ON products
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY products_delete_own ON products
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: receipts (user_id direto)
-- ============================================================

CREATE POLICY receipts_select_own ON receipts
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

CREATE POLICY receipts_insert_own ON receipts
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY receipts_update_own ON receipts
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY receipts_delete_own ON receipts
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: receipt_audits (user_id direto)
-- ============================================================

CREATE POLICY receipt_audits_select_own ON receipt_audits
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

CREATE POLICY receipt_audits_insert_own ON receipt_audits
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY receipt_audits_update_own ON receipt_audits
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY receipt_audits_delete_own ON receipt_audits
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: price_alerts (user_id direto)
-- ============================================================

CREATE POLICY price_alerts_select_own ON price_alerts
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

CREATE POLICY price_alerts_insert_own ON price_alerts
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY price_alerts_update_own ON price_alerts
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY price_alerts_delete_own ON price_alerts
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: user_credentials (user_id direto)
-- ============================================================

CREATE POLICY user_credentials_select_own ON user_credentials
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

CREATE POLICY user_credentials_insert_own ON user_credentials
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY user_credentials_update_own ON user_credentials
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY user_credentials_delete_own ON user_credentials
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: staging_receipts (user_id direto)
-- ============================================================

CREATE POLICY staging_receipts_select_own ON staging_receipts
  FOR SELECT TO hs_app
  USING (user_id = app.current_user_id());

CREATE POLICY staging_receipts_insert_own ON staging_receipts
  FOR INSERT TO hs_app
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY staging_receipts_update_own ON staging_receipts
  FOR UPDATE TO hs_app
  USING (user_id = app.current_user_id())
  WITH CHECK (user_id = app.current_user_id());

CREATE POLICY staging_receipts_delete_own ON staging_receipts
  FOR DELETE TO hs_app
  USING (user_id = app.current_user_id());

-- ============================================================
-- POLICIES: staging_lines (FK indireto via staging_receipts)
-- ============================================================

CREATE POLICY staging_lines_select_own ON staging_lines
  FOR SELECT TO hs_app
  USING (
    staging_receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

CREATE POLICY staging_lines_insert_own ON staging_lines
  FOR INSERT TO hs_app
  WITH CHECK (
    staging_receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

CREATE POLICY staging_lines_update_own ON staging_lines
  FOR UPDATE TO hs_app
  USING (
    staging_receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  )
  WITH CHECK (
    staging_receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

CREATE POLICY staging_lines_delete_own ON staging_lines
  FOR DELETE TO hs_app
  USING (
    staging_receipt_id IN (
      SELECT id FROM staging_receipts
      WHERE user_id = app.current_user_id()
    )
  );

-- ============================================================
-- POLICIES: line_items (FK indireto via receipts)
-- ============================================================

CREATE POLICY line_items_select_own ON line_items
  FOR SELECT TO hs_app
  USING (
    receipt_id IN (
      SELECT id FROM receipts
      WHERE user_id = app.current_user_id()
    )
  );

CREATE POLICY line_items_insert_own ON line_items
  FOR INSERT TO hs_app
  WITH CHECK (
    receipt_id IN (
      SELECT id FROM receipts
      WHERE user_id = app.current_user_id()
    )
  );

CREATE POLICY line_items_update_own ON line_items
  FOR UPDATE TO hs_app
  USING (
    receipt_id IN (
      SELECT id FROM receipts
      WHERE user_id = app.current_user_id()
    )
  )
  WITH CHECK (
    receipt_id IN (
      SELECT id FROM receipts
      WHERE user_id = app.current_user_id()
    )
  );

CREATE POLICY line_items_delete_own ON line_items
  FOR DELETE TO hs_app
  USING (
    receipt_id IN (
      SELECT id FROM receipts
      WHERE user_id = app.current_user_id()
    )
  );

-- ============================================================
-- ROLE: hs_app (NOSUPERUSER, NOBYPASSRLS, login)
-- A aplicação deve conectar como este papel, nunca como superuser.
-- ============================================================

DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'hs_app') THEN
    CREATE ROLE hs_app LOGIN NOSUPERUSER NOBYPASSRLS;
  END IF;
END
$$;

-- Garantir que home_shopper NÃO tem BYPASSRLS
-- (deve ser executado por superuser fora desta migration)
-- ALTER ROLE home_shopper NOBYPASSRLS;

COMMIT;

-- ============================================================
-- GRANTS: hs_app precisa de permissões nas tabelas
-- (Executar como superuser após a migration)
-- ============================================================
-- GRANT USAGE ON SCHEMA public TO hs_app;
-- GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO hs_app;
-- GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO hs_app;

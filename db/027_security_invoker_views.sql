-- =============================================================================
-- 027 -- SECURITY INVOKER NAS VIEWS: o RLS volta a valer na fronteira da view
-- =============================================================================
--
-- O QUE ESTA MIGRAÇÃO ENTREGA -- E O QUE ELA NÃO ENTREGA
--
--   Entrega a correção de isolamento entre titulares nas views criadas antes
--   do db/020: elas rodavam com os privilégios do DONO (`home_shopper`), que
--   neste deploy é superusuário — e superusuário ignora RLS, mesmo com FORCE
--   ROW LEVEL SECURITY. O `GRANT SELECT ON ALL TABLES` do db/020 alcança views
--   também, então o papel da aplicação (`hs_app`) lia, por elas, dados de todos
--   os titulares: a tabela protegia e a view entregava.
--
--   Não entrega mudança de SQL nem de coluna: `ALTER VIEW ... SET` troca apenas
--   a reloption. O texto de cada view continua idêntico.
--
--   Não entrega, também, o papel operacional dedicado para a fila de expurgo
--   (v_retention_due). Com security_invoker, `hs_app` passa a ver só as linhas
--   do próprio titular; o job de expurgo continua vendo a fila completa porque
--   roda como `DB_USER` (dono). Separar um papel operacional é endurecimento
--   posterior, exige mudança de deploy e não é pré-requisito desta correção.
--
-- EVIDÊNCIA QUE MOTIVOU A MIGRAÇÃO (2026-11-27, banco local)
--
--   Conectado como `hs_app` com `app.user_id` = UUID inexistente:
--     price_refs      -> 0 linhas      (RLS da tabela funcionando)
--     v_current_prices-> 393 linhas    (vazamento entre titulares)
--     v_best_price    -> 8 linhas
--     v_price_window  -> 2.400 linhas
--
-- ORDEM DE APLICAÇÃO
--
--   Depois do db/026, como qualquer migração da cadeia. Idempotente: repetir o
--   ALTER numa view que já está com security_invoker não muda nada.
--
-- REQUISITO OPERACIONAL
--
--   Rotinas que precisam ver vários titulares de uma vez (load_price_refs.py,
--   purge_coupon_image.py, retention_common.py) deixam de ter visão global se
--   um dia rodarem como papel sujeito a RLS. Hoje rodam como `DB_USER` (dono,
--   superusuário neste deploy) e continuam vendo tudo. Se o deploy endurecer o
--   dono (sem superusuário), essas rotinas precisam de papel com BYPASSRLS
--   próprio — não de security_invoker desligado.
-- =============================================================================

BEGIN;

-- Preço: as três views projetam user_id e eram lidas sem filtro pelo dono.
ALTER VIEW v_current_prices   SET (security_invoker = true);
ALTER VIEW v_best_price       SET (security_invoker = true);
ALTER VIEW v_price_window     SET (security_invoker = true);
ALTER VIEW v_price_aggregation SET (security_invoker = true);

-- Gasto e fila de revisão do titular.
ALTER VIEW v_monthly_spend    SET (security_invoker = true);
ALTER VIEW v_review_queue     SET (security_invoker = true);

-- Fila de expurgo LGPD: expõe record_owner, record_id e o file_path do cupom.
ALTER VIEW v_retention_due    SET (security_invoker = true);

-- Views de catálogo que resumem escrita pendente e cobertura: sem dado de
-- titular na maioria das linhas, mas têm user_id/requested_by no caminho.
ALTER VIEW v_catalog_write_queue SET (security_invoker = true);
ALTER VIEW v_catalog_coverage    SET (security_invoker = true);

COMMIT;

-- =============================================================================
-- VERIFICAÇÃO (rodar à mão; não faz parte da migração)
-- =============================================================================
--
--   -- 1. Todas as views de public devem estar com security_invoker
--   SELECT c.relname, coalesce(array_to_string(c.reloptions, ','), '(falta)')
--     FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
--    WHERE n.nspname = 'public' AND c.relkind = 'v' ORDER BY 1;
--
--   -- 2. Como hs_app, com contexto de um titular sem linhas, as views de
--   --    preço devem devolver 0 (antes devolviam 393 / 8 / 2.400)
--   SET ROLE hs_app;
--   SELECT set_config('app.user_id', '00000000-0000-0000-0000-000000000000', true);
--   SELECT count(*) FROM v_current_prices;   -- esperado: 0
--   RESET ROLE;
-- =============================================================================

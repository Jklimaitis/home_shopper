-- ============================================================================
-- home_shopper -- seed: eixo `product_type` em Laticínios (2026-11-29)
-- PostgreSQL 16
--
-- POR QUE EXISTE
--
--   A família de "alternativas de compra" (db/033) agrupa SKUs que são
--   alternativas de compra entre marcas. Em Laticínios os eixos declarados são
--   `fat_content` e `lactose_free` -- nenhum deles distingue **leite** de
--   **queijo** ou **iogurte**, e sem essa distinção um queijo "integral" seria
--   candidato à família do leite integral.
--
--   A identidade canônica NÃO depende deste eixo: ela segue decidida pela spec
--   ratificada de 2026-10-01 (descrição + `fat_content` + `lactose_free`). O
--   eixo serve SÓ ao agrupamento de alternativas. Decisão D2 de 2026-10-05
--   enxugou os eixos de propósito (o atributo removido foi `flavor`); o próprio
--   seed daquele dia registra que ampliar a lista é DADO, não migração.
--
--   Decisão de Jonas (2026-11-29): P07 = A.
--
-- ESCOPO
--
--   Uma linha: Laticínios × `product_type` (TEXT). Nenhum valor de produto é
--   preenchido aqui -- isso é curadoria (fase 3), com dry-run e auditoria.
--
-- IDEMPOTENCIA
--
--   `ON CONFLICT (category_id, attribute) DO NOTHING`, ancorado no
--   `uk_category_attributes_category_attribute` do db/007. Reexecutar é no-op.
-- ============================================================================

BEGIN;

INSERT INTO category_attributes (category_id, attribute, value_kind)
SELECT c.id, 'product_type', 'TEXT'
  FROM categories c
 WHERE lower(btrim(c.name)) = 'laticínios'
ON CONFLICT (category_id, attribute) DO NOTHING;

DO $$
DECLARE
    n INTEGER;
BEGIN
    SELECT count(*) INTO n
      FROM category_attributes ca
      JOIN categories c ON c.id = ca.category_id
     WHERE lower(btrim(c.name)) = 'laticínios'
       AND ca.attribute = 'product_type'
       AND ca.value_kind = 'TEXT';
    IF n <> 1 THEN
        RAISE EXCEPTION 'eixo product_type de Laticinios ausente ou duplicado (%)', n;
    END IF;
    RAISE NOTICE 'RESULT: PASS -- Laticinios declara product_type (uso: agrupamento de alternativas)';
END $$;

COMMIT;

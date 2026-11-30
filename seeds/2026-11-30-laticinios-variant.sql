-- ============================================================================
-- home_shopper -- seed: eixo `variant` em Laticínios (2026-11-30)
-- PostgreSQL 16
--
-- POR QUE EXISTE
--
--   O eixo `product_type` (seed de 2026-11-29) separa leite de queijo -- e só.
--   Na revisão dos 48 produtos de Laticínios, os 14 queijos caíram todos em
--   `queijo`, o que faria mussarela, minas frescal, minas padrão, provoleta,
--   fondue e ralado virarem "alternativas" uns dos outros: ninguém troca
--   mussarela por minas frescal.
--
--   `variant` é o eixo que a Mercearia, a Higiene e a Limpeza já usam para
--   distinguir dentro do tipo. Aqui ele guarda o tipo de queijo (mussarela,
--   minas frescal, minas padrão, provolone, fondue, mussarela ralada).
--
--   Como o `product_type`, ele serve **só** ao agrupamento de alternativas: a
--   identidade canônica continua decidida pela spec ratificada de 2026-10-01
--   (R2/R5).
--
--   Decisão de Jonas (2026-11-30): aplicar `variant` junto com a carga dos
--   atributos revisados.
--
-- IDEMPOTENCIA
--
--   `ON CONFLICT (category_id, attribute) DO NOTHING` -- reexecutar é no-op.
-- ============================================================================

BEGIN;

INSERT INTO category_attributes (category_id, attribute, value_kind)
SELECT c.id, 'variant', 'TEXT'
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
       AND ca.attribute IN ('product_type', 'variant')
       AND ca.value_kind = 'TEXT';
    IF n <> 2 THEN
        RAISE EXCEPTION 'Laticinios deveria declarar product_type e variant (encontrados %)', n;
    END IF;
    RAISE NOTICE 'RESULT: PASS -- Laticinios declara product_type e variant';
END $$;

COMMIT;

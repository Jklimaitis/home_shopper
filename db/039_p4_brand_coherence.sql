-- ============================================================================
-- 039 -- P4: coerência de marca vale para toda escrita nova
-- ============================================================================
--
-- O QUE MUDA
--   `ck_products_brand_coerente` passa a exigir que marca, status e origem
--   andem juntos: não existe mais produto com `brand` preenchida e as duas
--   colunas de procedência nulas sendo criado por engano.
--
-- POR QUE `NOT VALID`
--   Medido no banco vivo em 2026-12-02: **28 produtos** têm `brand` preenchida
--   com `brand_status` e `brand_origem` nulos — catálogo anterior à `db/026`,
--   cuja procedência real é desconhecida. Reclassificá-los seria inventar
--   origem ("derivado" ou "informado") sem evidência; apagá-los seria perder
--   dado curado. `NOT VALID` fecha a porta para escrita nova e deixa os 28
--   legados intactos, visíveis e pendentes de curadoria:
--
--     SELECT count(*) FROM products
--      WHERE brand IS NOT NULL AND brand_status IS NULL AND brand_origem IS NULL;
--
--   Quando a curadoria terminar, `ALTER TABLE products VALIDATE CONSTRAINT
--   ck_products_brand_coerente;` promove a constrição sem reescrever a tabela
--   (só uma varredura com lock fraco).
--
-- ORDEM
--   Depois da `db/026`. Não altera dados. Recria a constraint a cada execução
--   (o resultado é o mesmo texto), então reaplicar é no-op de estrutura.
-- ============================================================================
BEGIN;

-- Troca incondicional: a definição antiga (db/026) também contém
-- "brand_origem IS NOT NULL" e qualquer detecção por substring a confundiria
-- com a nova. Recriar é idempotente por construção -- o resultado é o mesmo
-- texto de constraint -- e roda numa transação só.
ALTER TABLE products DROP CONSTRAINT IF EXISTS ck_products_brand_coerente;
ALTER TABLE products ADD CONSTRAINT ck_products_brand_coerente CHECK (
    (brand_status IS NULL AND brand_origem IS NULL AND brand IS NULL)
    OR (brand_status = 'com_marca' AND brand IS NOT NULL AND brand_origem IS NOT NULL)
    OR (brand_status = 'sem_marca' AND brand IS NULL AND brand_origem IS NULL)
    OR (brand_status = 'pendente' AND brand IS NULL AND brand_origem IS NULL)
) NOT VALID;

DO $$
DECLARE
    v_def TEXT;
    v_legado INTEGER;
    v_marcados INTEGER;
BEGIN
    SELECT pg_get_constraintdef(oid) INTO v_def
      FROM pg_constraint
     WHERE conname = 'ck_products_brand_coerente';

    IF v_def IS NULL
       OR position('brand_origem IS NOT NULL' IN v_def) = 0
       OR position('brand_origem IS NULL' IN v_def) = 0
       OR position('brand IS NULL' IN v_def) = 0 THEN
        RAISE EXCEPTION 'ck_products_brand_coerente ausente ou sem as clausulas de coerencia';
    END IF;

    SELECT count(*) INTO v_marcados FROM products WHERE brand IS NOT NULL;
    SELECT count(*) INTO v_legado
      FROM products
     WHERE brand IS NOT NULL AND brand_status IS NULL AND brand_origem IS NULL;

    RAISE NOTICE 'RESULT: PASS -- marca exige status+origem em escrita nova; % produto(s) com marca, % legado(s) pendente(s) de curadoria',
        v_marcados, v_legado;
END $$;

COMMIT;

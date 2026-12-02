-- ============================================================================
-- 039 -- P4: marca sem procedência fica visível (não proibida)
-- ============================================================================
--
-- O QUE MUDA
--   Cria `v_products_brand_undeclared`: produtos com `brand` preenchida e as
--   colunas de procedência (`brand_status`, `brand_origem`) nulas. Nada de DML,
--   nada de constraint nova.
--
-- POR QUE NÃO UMA CONSTRAINT MAIS DURA
--   A revisão sugeria apertar `ck_products_brand_coerente` para exigir
--   status/origem sempre que houver `brand`. Medido no banco vivo em
--   2026-12-02 antes de decidir:
--
--     * `brand_origem` preenchida com `brand_status` nula: **0 linhas** -- a
--       constraint atual (db/026) já recusa essa combinação; o achado, nesse
--       ponto, não se reproduz.
--     * `brand` preenchida com status e origem nulas: **28 produtos** do
--       catálogo anterior à db/026. É o estado "herdado, sem procedência".
--
--   Proibir essa forma tornaria o legado inescrevível (inclusive em teste, que
--   precisa representá-lo) e forçaria a inventar procedência -- "derivado" ou
--   "informado" -- para 28 produtos cuja origem ninguém registrou. Fechar o
--   achado por **visibilidade** preserva a verdade do dado e mantém a lacuna
--   mensurável até a curadoria.
--
--   A escrita que sabe a procedência passa a declará-la em vez de deixar nulo:
--   `POST /products` e `scripts/curadoria_pedidos.py` gravam
--   `brand_status = 'com_marca'` e `brand_origem = 'informado'` quando a marca
--   é informada por quem cuida do catálogo.
--
-- USO
--   SELECT count(*) FROM v_products_brand_undeclared;            -- tamanho
--   SELECT id, name, brand FROM v_products_brand_undeclared;     -- curadoria
--
-- ORDEM
--   Depois da `db/026`. Idempotente: `CREATE OR REPLACE VIEW`.
-- ============================================================================
BEGIN;

CREATE OR REPLACE VIEW v_products_brand_undeclared AS
SELECT p.id,
       p.name,
       p.brand,
       p.created_at
  FROM products p
 WHERE p.brand IS NOT NULL
   AND p.brand_status IS NULL
   AND p.brand_origem IS NULL;

-- Leitura pela aplicação segue a regra da base: objeto novo lido pela API leva
-- GRANT explícito; sem isso a rota dá 500 no fio enquanto o teste com dublê passa.
GRANT SELECT ON v_products_brand_undeclared TO hs_app;

COMMENT ON VIEW v_products_brand_undeclared IS
    'Produtos com marca preenchida e sem procedencia declarada (catálogo anterior '
    'à db/026 ou escrita que não informou origem). Alvo de curadoria: enquanto houver '
    'linha aqui, o rótulo de marca não tem procedência.';

DO $$
DECLARE
    n INTEGER;
    total INTEGER;
BEGIN
    IF to_regclass('public.v_products_brand_undeclared') IS NULL THEN
        RAISE EXCEPTION 'v_products_brand_undeclared ausente';
    END IF;

    IF NOT has_table_privilege('hs_app', 'public.v_products_brand_undeclared', 'SELECT') THEN
        RAISE EXCEPTION 'hs_app sem SELECT em v_products_brand_undeclared';
    END IF;

    SELECT count(*) INTO n FROM v_products_brand_undeclared;
    SELECT count(*) INTO total FROM products WHERE brand IS NOT NULL;

    RAISE NOTICE 'RESULT: PASS -- % produto(s) com marca, % sem procedencia visivel em v_products_brand_undeclared',
        total, n;
END $$;

COMMIT;

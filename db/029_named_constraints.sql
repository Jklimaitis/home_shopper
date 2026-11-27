-- =============================================================================
-- 029 -- CONSTRAINTS COM NOME EXPLICITO (convencao pk_/uk_/ck_/fk_)
-- =============================================================================
--
-- O QUE ESTA MIGRACAO ENTREGA
--
--   Renomeia quatro constraints que `db/026` e `db/028` criaram com o nome
--   automatico do PostgreSQL (`PRIMARY KEY` / `REFERENCES` / `CHECK` inline),
--   para a convencao do repositorio: `pk_`/`uk_`/`ck_`/`fk_` antes do nome.
--   A CI (job "Schema and domain tests", passo "Every constraint is named")
--   recusa qualquer constraint em `public` que nao comece com esses prefixos;
--   sem esta migracao a `main` fica vermelha desde `db/026`/`db/028`, mesmo com
--   o resto verde.
--
--   Mudanca e so de NOME: `ALTER TABLE ... RENAME CONSTRAINT` e metadado puro.
--   Nenhuma coluna, indice, dado ou comportamento muda.
--
-- NAO TOCA o schema `sess` (`db/025`): a checagem da CI filtra
-- `nspname = 'public'`, e as constraints de sessao nao entram.
--
-- IDEMPOTENTE: cada RENAME so roda se a constraint antiga existe e a nova ainda
-- nao; reaplicar o arquivo e no-op. O self-check no fim falha alto se sobrar
-- qualquer constraint de `public` fora da convencao.
-- =============================================================================

BEGIN;

DO $$
DECLARE
    par record;
BEGIN
    FOR par IN
        SELECT * FROM (VALUES
            ('public.product_brand_audit', 'product_brand_audit_pkey',           'pk_product_brand_audit'),
            ('public.product_brand_audit', 'product_brand_audit_product_id_fkey', 'fk_product_brand_audit_product_id'),
            ('public.product_brand_audit', 'product_brand_audit_origem_check',    'ck_product_brand_audit_origem'),
            ('public.login_attempt',       'login_attempt_pkey',                  'pk_login_attempt')
        ) AS v(tabela, antiga, nova)
    LOOP
        IF to_regclass(par.tabela) IS NULL THEN
            CONTINUE;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conrelid = par.tabela::regclass AND conname = par.antiga)
           AND NOT EXISTS (SELECT 1 FROM pg_constraint
                            WHERE conrelid = par.tabela::regclass AND conname = par.nova) THEN
            EXECUTE format('ALTER TABLE %s RENAME CONSTRAINT %I TO %I',
                           par.tabela, par.antiga, par.nova);
        END IF;
    END LOOP;
END $$;

-- -----------------------------------------------------------------------------
-- Self-check -- roda em qualquer banco da cadeia, e de novo na reaplicacao.
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    n        INTEGER;
    sem_nome TEXT;
BEGIN
    -- As quatro devem existir com o nome da convencao.
    SELECT count(*) INTO n
      FROM pg_constraint
     WHERE conname IN ('pk_product_brand_audit', 'fk_product_brand_audit_product_id',
                       'ck_product_brand_audit_origem', 'pk_login_attempt');
    IF n <> 4 THEN
        RAISE EXCEPTION 'esperava 4 constraints renomeadas, encontrei %', n;
    END IF;

    -- Nenhuma constraint em `public` pode ficar fora da convencao: e a mesma
    -- query do ci.yml (passo "Every constraint is named").
    SELECT coalesce(string_agg(c.conname, ', '), '') INTO sem_nome
      FROM pg_constraint c
      JOIN pg_namespace ns ON ns.oid = c.connamespace
     WHERE ns.nspname = 'public'
       AND c.conname !~ '^(pk|uk|ck|fk)_';
    IF sem_nome <> '' THEN
        RAISE EXCEPTION 'constraints sem prefixo pk_/uk_/ck_/fk_ em public: %', sem_nome;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- 4 constraints renomeadas para pk_/fk_/ck_; zero constraint sem prefixo em public';
END $$;

COMMIT;

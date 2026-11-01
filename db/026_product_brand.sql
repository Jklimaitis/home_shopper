-- =============================================================================
-- 026 -- BRAND COM PROCEDÊNCIA: origem, status, lote e auditoria
-- =============================================================================
--
-- O QUE ESTA MIGRAÇÃO ENTREGA -- E O QUE ELA NÃO ENTREGA
--
--   Entrega a ESTRUTURA para registrar marca de produto com procedência:
--   cinco colunas em `products` (`brand_origem`, `brand_status`,
--   `brand_updated_at`, `brand_updated_by`, `brand_lote`), três constraints
--   que amarram valor e estado, um índice por status e a tabela de auditoria
--   `product_brand_audit`.
--
--   NÃO carrega nenhuma marca. `products.brand` continua com os mesmos valores
--   de antes (vazio nos 384 produtos, medido em 2026-11-01). NÃO cria
--   endpoint, view, tela, trigger nem job. Carga, endpoint e tela são unidades
--   separadas, com autorização própria.
--
-- POR QUE COLUNAS E NÃO UMA TABELA `product_brand`
--
--   `brand` já existe em `products` desde `db/001` e já participa de
--   `uk_products_name_brand UNIQUE NULLS NOT DISTINCT (name, brand)`. Mover o
--   valor para outra tabela obrigaria a reescrever essa chave e todo consumidor
--   que já lê `products.brand`. O que faltava não era o valor: era saber DE ONDE
--   ele veio e SE ele existe por decisão. Isso cabe ao lado do valor.
--
-- POR QUE `brand_status` SEPARADO DE `brand IS NULL`
--
--   Nulo sozinho não distingue duas situações opostas:
--
--     * "ninguém avaliou este produto"  -> lacuna, trabalho a fazer;
--     * "avaliado: não tem fabricante" -> decisão (hortifruti, corte, granel).
--
--   Sem essa distinção, 109 produtos legítimos (decisão do Jonas em 2026-11-01)
--   seriam indistinguíveis de catálogo por revisar, e o sistema tentaria
--   "descobrir" marca de alface para sempre. `brand_status = 'sem_marca'` é o
--   registro de que alguém olhou.
--
-- POR QUE A PRECEDÊNCIA NÃO ESTÁ AQUI
--
--   `informado` vence `derivado` é regra do CARREGADOR, não do banco: o banco
--   não sabe qual lote é mais novo nem quem tem autoridade sobre o token. A
--   constraint cuida da coerência interna (valor x estado); a precedência entre
--   origens é aplicada no script de carga, que também recusa sobrescrever
--   `informado` com valor derivado. Colocar isso em trigger esconderia a regra
--   no lugar onde ninguém procura.
--
-- IDEMPOTÊNCIA
--
--   Tudo usa `IF NOT EXISTS` ou bloco `DO` que checa `pg_constraint`. Reaplicar
--   esta migração não altera nada e não falha -- o mesmo critério das anteriores.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Colunas de procedência
-- -----------------------------------------------------------------------------
ALTER TABLE products
    ADD COLUMN IF NOT EXISTS brand_origem     text,
    ADD COLUMN IF NOT EXISTS brand_status     text,
    ADD COLUMN IF NOT EXISTS brand_updated_at timestamptz,
    ADD COLUMN IF NOT EXISTS brand_updated_by text,
    ADD COLUMN IF NOT EXISTS brand_lote       uuid;

COMMENT ON COLUMN products.brand_origem IS
    'derivado = veio do dicionario token->marca; informado = decisao por produto. NULL quando nao ha marca.';
COMMENT ON COLUMN products.brand_status IS
    'com_marca | sem_marca | pendente. NULL = nunca avaliado. Diferenca central: sem_marca e decisao, NULL e lacuna.';
COMMENT ON COLUMN products.brand_lote IS
    'lote (uuid) da carga que gravou o valor; usado no rollback pela auditoria.';

-- -----------------------------------------------------------------------------
-- 2. Constraints de coerência
-- -----------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_brand_status') THEN
        ALTER TABLE products ADD CONSTRAINT ck_products_brand_status
            CHECK (brand_status IS NULL
                   OR brand_status IN ('com_marca', 'sem_marca', 'pendente'));
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_brand_origem') THEN
        ALTER TABLE products ADD CONSTRAINT ck_products_brand_origem
            CHECK (brand_origem IS NULL
                   OR brand_origem IN ('derivado', 'informado'));
    END IF;

    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_brand_coerente') THEN
        ALTER TABLE products ADD CONSTRAINT ck_products_brand_coerente CHECK (
            -- LEGADO / IMPORTACAO: `brand` pode existir sem procedencia. Ha
            -- escritores que gravam marca direto (importacao, seeds, testes de
            -- RLS, criacao de produto pela API) e esta migracao nao pode
            -- quebra-los. `brand_status IS NULL` com brand preenchido significa
            -- "valor herdado, sem procedencia registrada" -- e o carregador e
            -- quem passa a preencher a metadata daqui para frente.
               (brand_status IS NULL AND brand_origem IS NULL)
            -- DECIDIDO COM MARCA: exige valor e origem.
            OR (brand_status = 'com_marca'
                AND brand IS NOT NULL AND brand_origem IS NOT NULL)
            -- DECIDIDO SEM MARCA: nao admite valor nem origem.
            OR (brand_status = 'sem_marca'
                AND brand IS NULL AND brand_origem IS NULL)
            -- PENDENTE: aguardando decisao, nunca com valor.
            OR (brand_status = 'pendente'
                AND brand IS NULL AND brand_origem IS NULL)
        );
    END IF;
END $$;

-- `products.brand` ja tem indice parcial desde db/004 (`idx_products_brand`,
-- WHERE brand IS NOT NULL). Nao se cria outro igual aqui.

CREATE INDEX IF NOT EXISTS ix_products_brand_status ON products (brand_status);

-- -----------------------------------------------------------------------------
-- 3. Auditoria — imutavel, por lote
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS product_brand_audit (
    id           bigserial PRIMARY KEY,
    product_id   uuid NOT NULL REFERENCES products(id),
    brand_antes  text,
    brand_depois text,
    origem       text NOT NULL
                 CHECK (origem IN ('derivado', 'informado', 'sem_marca')),
    lote         uuid NOT NULL,
    autor        text NOT NULL,
    fonte        text,
    criado_em    timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_pba_lote ON product_brand_audit (lote);
CREATE INDEX IF NOT EXISTS ix_pba_produto ON product_brand_audit (product_id, criado_em DESC);

COMMENT ON TABLE product_brand_audit IS
    'Trilha de cada escrita de marca: valor antes/depois, origem, lote, autor e fonte. Rollback le daqui.';

-- Sem UPDATE nem DELETE: a trilha e registro historico. Um rollback ACRESCENTA
-- linha (o estado restaurado tambem e um evento), nunca apaga o passado.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_rules WHERE rulename = 'r_product_brand_audit_no_delete') THEN
        CREATE RULE r_product_brand_audit_no_delete AS
            ON DELETE TO product_brand_audit DO INSTEAD NOTHING;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_rules WHERE rulename = 'r_product_brand_audit_no_update') THEN
        CREATE RULE r_product_brand_audit_no_update AS
            ON UPDATE TO product_brand_audit DO INSTEAD NOTHING;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 4. Provas
-- -----------------------------------------------------------------------------

-- 4.1 Estrutura no lugar
DO $$
DECLARE
    faltando text := '';
    col text;
BEGIN
    FOREACH col IN ARRAY ARRAY['brand_origem','brand_status','brand_updated_at','brand_updated_by','brand_lote'] LOOP
        IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                       WHERE table_name = 'products' AND column_name = col) THEN
            faltando := faltando || col || ' ';
        END IF;
    END LOOP;
    IF faltando <> '' THEN
        RAISE EXCEPTION 'colunas ausentes em products: %', faltando;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'product_brand_audit') THEN
        RAISE EXCEPTION 'product_brand_audit ausente';
    END IF;
END $$;

-- 4.2 Nenhuma marca foi escrita por esta migracao
DO $$
DECLARE n bigint;
BEGIN
    SELECT count(*) INTO n FROM products WHERE brand_status IS NOT NULL;
    IF n <> 0 THEN
        RAISE EXCEPTION 'esta migracao nao carrega marca, mas % produto(s) ja tem brand_status', n;
    END IF;
END $$;

-- 4.3 Prova NEGATIVA: a constraint recusa marca sem origem e sem estado.
--     Um guard que so testa o caminho feliz passa no vacuo; aqui o passo falha
--     de proposito e o PASS so sai se a recusa acontecer -- e se o dado
--     original continuar intacto depois da tentativa.
DO $$
DECLARE
    recusou  boolean := false;
    alvo     uuid;
    original text;
    depois   text;
BEGIN
    SELECT id, brand INTO alvo, original FROM products LIMIT 1;
    IF alvo IS NULL THEN
        RAISE NOTICE 'RESULT: SKIP -- products vazio; prova negativa nao aplicavel';
        RETURN;
    END IF;
    BEGIN
        UPDATE products SET brand = 'Marca Inventada', brand_status = 'sem_marca' WHERE id = alvo;
    EXCEPTION WHEN check_violation THEN
        recusou := true;
    END;
    IF NOT recusou THEN
        RAISE EXCEPTION 'ck_products_brand_coerente aceitou sem_marca com brand preenchido';
    END IF;
    SELECT brand INTO depois FROM products WHERE id = alvo;
    IF depois IS DISTINCT FROM original THEN
        RAISE EXCEPTION 'o UPDATE de prova alterou o dado (antes=%, depois=%)', original, depois;
    END IF;
END $$;

DO $$
BEGIN
    RAISE NOTICE 'RESULT: PASS -- brand com procedencia: 5 colunas, 3 constraints, auditoria imutavel por lote; zero marca escrita';
END $$;

COMMIT;

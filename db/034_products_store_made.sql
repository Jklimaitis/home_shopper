-- =============================================================================
-- 034 -- PRODUTO DE PRODUÇÃO DA LOJA (`store_made`)
-- =============================================================================
--
-- POR QUE ESTA MIGRAÇÃO EXISTE
--
--   "Bandeja de sushi 190 g" do Armazém e a do Carone não são o mesmo alimento:
--   muda peça, peixe e proporção. Comparar preço entre elas diria "o do Carone
--   é mais barato" quando o que se compara é OUTRA comida. O mesmo vale para
--   rotisseria em geral (frango assado, salgado, bolo do dia).
--
--   Item industrializado (onigiri de marca, bandeja de fabricante) continua
--   comparável: mesma embalagem, mesmo conteúdo, mesma EAN.
--
-- POR QUE UM CAMPO E NÃO "MARCA NULA"
--
--   Marca nula já significa "marca desconhecida" — e desconhecido não é
--   "produção da loja". Derivar um do outro faria todo produto sem marca
--   cadastrada perder a comparação por acidente. O campo é explícito, curado,
--   com default FALSE (o que já existe continua comparando até alguém marcar).
--
-- O QUE ELA ENTREGA
--
--   `products.store_made` BOOLEAN NOT NULL DEFAULT FALSE, com índice parcial
--   para a leitura que filtra os comparáveis. Sem RLS nova: a coluna é do
--   catálogo compartilhado (ADR-0004), como nome e marca.
--
-- ORDEM
--
--   Depois do `db/033`. Idempotente (`ADD COLUMN IF NOT EXISTS`, índice com
--   `IF NOT EXISTS`) e sem DML: nenhum produto é marcado por esta migração.
-- =============================================================================

BEGIN;

DO $$
DECLARE
    v_existia BOOLEAN;
BEGIN
    SELECT EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_schema = 'public' AND table_name = 'products' AND column_name = 'store_made'
    ) INTO v_existia;

    IF NOT v_existia THEN
        ALTER TABLE products ADD COLUMN store_made BOOLEAN NOT NULL DEFAULT FALSE;
    END IF;

    -- Guardado na transação: a prova "nenhum produto marcado" só faz sentido
    -- quando a coluna nasce agora. Depois do primeiro uso legítimo do recurso
    -- existem produtos marcados, e reaplicar a migração não pode falhar por
    -- isso.
    PERFORM set_config('hs.store_made_criada_agora', CASE WHEN v_existia THEN '0' ELSE '1' END, true);
END $$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_store_made_boolean') THEN
        -- A coluna é NOT NULL DEFAULT FALSE; o CHECK documenta que nulo não é
        -- estado válido (nem "desconhecido") e protege contra escrita manual.
        ALTER TABLE products ADD CONSTRAINT ck_products_store_made_boolean
            CHECK (store_made IS NOT NULL);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_products_store_made ON products (id)
    WHERE store_made;

-- -----------------------------------------------------------------------------
-- Self-check
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    n INTEGER;
    v_marcados INTEGER;
    v_criada_agora BOOLEAN := coalesce(current_setting('hs.store_made_criada_agora', true), '0') = '1';
BEGIN
    SELECT count(*) INTO n
      FROM information_schema.columns
     WHERE table_name = 'products' AND column_name = 'store_made' AND is_nullable = 'NO';
    IF n <> 1 THEN
        RAISE EXCEPTION 'products.store_made ausente ou nulável';
    END IF;

    SELECT count(*) INTO v_marcados FROM products WHERE store_made;

    IF v_criada_agora AND v_marcados > 0 THEN
        -- Na criação a coluna nasce FALSE para todo mundo: se já houver marca,
        -- a migração mexeu em dado que não era dela.
        RAISE EXCEPTION 'a migracao nao marca produto; encontrados % marcados', v_marcados;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- products.store_made existe, NOT NULL DEFAULT FALSE; coluna %; % produto(s) marcado(s) por uso legítimo',
        CASE WHEN v_criada_agora THEN 'criada nesta execução' ELSE 'já existia' END,
        v_marcados;
END $$;

COMMIT;

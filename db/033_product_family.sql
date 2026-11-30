-- =============================================================================
-- 033 -- FAMÍLIA DE PRODUTOS: "ALTERNATIVAS DE COMPRA"
-- =============================================================================
--
-- POR QUE ESTA MIGRAÇÃO EXISTE
--
--   A pergunta "qual leite integral 1L está mais barato?" não tem resposta hoje:
--   a identidade canônica é decidida pela spec ratificada de 2026-10-01 (R2/R5),
--   e lá MARCA separa produto (`LEITE ITAMBÉ INTEGRAL 1L` ≠ `LEITE HERC
--   INTEGRAL 1L`, NÃO-MATCH). O catálogo tem 5 marcas de leite integral 1L como
--   5 produtos, e a comparação só acontece dentro de cada um.
--
--   Esta migração cria o nível que faltava: a **família** agrupa produtos que
--   são ALTERNATIVAS DE COMPRA (mesmo tipo e mesmas variantes, marcas
--   diferentes). Ela NÃO reescreve identidade canônica, NÃO altera o matcher e
--   NÃO funde produto: `products.family_id` é um vínculo adicional, e o rótulo
--   na tela é sempre "alternativa equivalente", nunca "mesmo produto".
--
--   Decisões de Jonas (2026-11-29): P01=A (família com coluna em `products` e
--   snapshot dos eixos), P02=A (sistema propõe, humano confirma), P07=A (o eixo
--   `product_type` entra como DADO em Laticínios, seed próprio).
--
-- O QUE ELA ENTREGA
--
--   1. `product_family` -- a família: categoria, rótulo e autoria.
--   2. `product_family_attribute` -- o SNAPSHOT dos eixos que definem a família
--      (categoria × atributo × valor). A regra fica escrita na família e não
--      depende do produto-semente continuar igual.
--   3. `products.family_id` -- um produto pertence a NO MÁXIMO uma família (a
--      coluna única garante); a FK composta impede família de outra categoria.
--   4. `v_family_incoherent_members` -- membro cujo atributo atual diverge do
--      snapshot, que perdeu um eixo, que mudou de categoria ou que foi fundido
--      depois de entrar. O healthcheck lê esta view; a tela mostra a
--      inconformidade em vez de comparar preço errado.
--
-- O QUE ELA NÃO ENTREGA
--
--   * nenhuma família criada, nenhum produto vinculado, nenhum atributo de
--     produto preenchido -- isso é curadoria (fases 2 e 3);
--   * nenhuma rota de leitura (`/families/...`), nenhuma tela;
--   * nenhuma alteração em `products.name`/`brand`/`category_id`/`merged_into`;
--   * nenhuma mudança no matcher nem nas regras de MATCH/NÃO-MATCH.
--
-- DECISÕES DE DESENHO
--
--   * **Coluna, não tabela de membros** (P01=A): um produto tem uma identidade
--     canônica e, no máximo, um grupo de alternativas. A FK em `products`
--     torna "pertencer a duas famílias" impossível por construção.
--   * **Snapshot dos eixos** em `product_family_attribute`, com FK dupla para
--     `category_attributes`: só é possível declarar na família um eixo que a
--     categoria declarou. Editar o produto-semente depois não muda a regra.
--   * **Ausência de valor não é igualdade**: a view de inconformidade marca o
--     membro sem o atributo. O serviço de entrada recusa o vínculo -- a tela
--     nunca assume "não informado = igual".
--   * **`ON DELETE SET NULL (family_id)`** na FK composta: apagar uma família
--     desfaz o vínculo e preserva o produto (e a categoria dele).
--
-- ORDEM DE APLICAÇÃO
--
--   Depois do `db/032`. Idempotente: `CREATE TABLE IF NOT EXISTS`,
--   `CREATE OR REPLACE VIEW`, `ADD COLUMN IF NOT EXISTS` e constraint só quando
--   ausente. Não depende de nenhum dado existente.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. Família e o snapshot dos eixos
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS product_family (
    id          UUID        NOT NULL DEFAULT gen_random_uuid(),
    category_id UUID        NOT NULL,
    label       TEXT        NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_by  UUID,
    CONSTRAINT pk_product_family PRIMARY KEY (id),
    -- Necessário para a FK composta de `products`: a família e o produto têm de
    -- estar na MESMA categoria.
    CONSTRAINT uk_product_family_id_category UNIQUE (id, category_id),
    CONSTRAINT ck_product_family_label CHECK (btrim(label) <> ''),
    CONSTRAINT fk_product_family_category
        FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE RESTRICT,
    CONSTRAINT fk_product_family_created_by
        FOREIGN KEY (created_by) REFERENCES users (id) ON DELETE SET NULL
);

-- Rótulo único por categoria, sem diferenciar caixa nem espaço nas pontas: duas
-- famílias "leite integral" na mesma categoria seriam a mesma família.
CREATE UNIQUE INDEX IF NOT EXISTS uk_product_family_label_per_category
    ON product_family (category_id, lower(btrim(label)));

CREATE TABLE IF NOT EXISTS product_family_attribute (
    id             UUID        NOT NULL DEFAULT gen_random_uuid(),
    family_id      UUID        NOT NULL,
    category_id    UUID        NOT NULL,
    attribute      TEXT        NOT NULL,
    value_text     TEXT,
    value_boolean  BOOLEAN,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT pk_product_family_attribute PRIMARY KEY (id),
    CONSTRAINT uk_product_family_attribute_attribute UNIQUE (family_id, attribute),
    -- Um eixo tem UM valor: texto ou booleano, nunca os dois, nunca nenhum.
    CONSTRAINT ck_product_family_attribute_exactly_one_value
        CHECK ((value_text IS NULL) <> (value_boolean IS NULL)),
    CONSTRAINT ck_product_family_attribute_value_text
        CHECK (value_text IS NULL OR btrim(value_text) <> ''),
    CONSTRAINT ck_product_family_attribute_attribute
        CHECK (attribute ~ '^[a-z][a-z0-9_]*$'),
    CONSTRAINT fk_product_family_attribute_family
        FOREIGN KEY (family_id, category_id)
        REFERENCES product_family (id, category_id) ON DELETE CASCADE,
    -- O eixo só existe se a categoria o declarou (`category_attributes`).
    CONSTRAINT fk_product_family_attribute_category_attribute
        FOREIGN KEY (category_id, attribute)
        REFERENCES category_attributes (category_id, attribute) ON DELETE RESTRICT
);

-- -----------------------------------------------------------------------------
-- 2. Vínculo produto -> família
-- -----------------------------------------------------------------------------
ALTER TABLE products ADD COLUMN IF NOT EXISTS family_id UUID;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_products_family'
    ) THEN
        ALTER TABLE products
            ADD CONSTRAINT fk_products_family
            FOREIGN KEY (family_id, category_id)
            REFERENCES product_family (id, category_id)
            -- PG 15+: só `family_id` volta para NULL; a categoria do produto fica.
            ON DELETE SET NULL (family_id);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_family_requires_category'
    ) THEN
        -- FK composta com categoria nula não é verificada (MATCH SIMPLE):
        -- produto sem categoria não pode entrar em família nenhuma.
        ALTER TABLE products
            ADD CONSTRAINT ck_products_family_requires_category
            CHECK (family_id IS NULL OR category_id IS NOT NULL);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS ix_products_family ON products (family_id)
    WHERE family_id IS NOT NULL;

-- -----------------------------------------------------------------------------
-- 3. Inconformidade: membro que não honra mais o snapshot da família
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_family_incoherent_members AS
SELECT p.id            AS product_id,
       p.name          AS product_name,
       p.brand         AS brand,
       p.family_id     AS family_id,
       pf.label        AS family_label,
       CASE
           WHEN p.category_id IS DISTINCT FROM pf.category_id
               THEN 'categoria diferente da família'
           WHEN p.merged_into IS NOT NULL
               THEN 'produto fundido dentro de uma família'
           ELSE 'atributo ausente ou divergente: ' || fa.attribute
       END             AS reason
FROM products p
JOIN product_family pf ON pf.id = p.family_id
LEFT JOIN product_family_attribute fa ON fa.family_id = p.family_id
LEFT JOIN product_attributes pa
       ON pa.product_id = p.id
      AND pa.category_id = fa.category_id
      AND pa.attribute = fa.attribute
WHERE p.category_id IS DISTINCT FROM pf.category_id
   OR p.merged_into IS NOT NULL
   OR fa.id IS NULL
   OR pa.id IS NULL
   OR pa.value_text IS DISTINCT FROM fa.value_text
   OR pa.value_boolean IS DISTINCT FROM fa.value_boolean;

-- A view não expõe preço, marca alheia nem identidade de titular: só o
-- produto do catálogo compartilhado e o motivo da inconformidade.

-- -----------------------------------------------------------------------------
-- 4. Privilégios da aplicação
-- -----------------------------------------------------------------------------
-- Sem isto a rota `/families/{id}/alternatives` devolve **500** no fio:
-- `psycopg2.errors.InsufficientPrivilege: permission denied for table
-- product_family`. O papel da API lê a família e a inconformidade; escrita
-- continua fora dele (curadoria é script administrativo).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        GRANT SELECT ON product_family, product_family_attribute TO hs_app;
        GRANT SELECT ON v_family_incoherent_members TO hs_app;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- Self-check
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    n            INTEGER;
    has_family   BOOLEAN;
    view_rows    INTEGER;
BEGIN
    SELECT count(*) INTO n
      FROM pg_constraint
     WHERE conrelid = 'public.product_family'::regclass
       AND contype IN ('p', 'u', 'c', 'f');
    IF n < 5 THEN
        RAISE EXCEPTION 'product_family com constraints faltando (encontradas %)', n;
    END IF;

    SELECT count(*) INTO n
      FROM pg_constraint
     WHERE conrelid = 'public.product_family_attribute'::regclass
       AND contype IN ('p', 'u', 'c', 'f');
    IF n < 6 THEN
        RAISE EXCEPTION 'product_family_attribute com constraints faltando (encontradas %)', n;
    END IF;

    SELECT count(*) INTO n
      FROM pg_constraint
     WHERE conname IN ('fk_products_family', 'ck_products_family_requires_category')
       AND conrelid = 'public.products'::regclass;
    IF n <> 2 THEN
        RAISE EXCEPTION 'vinculo de products com a familia incompleto (% de 2)', n;
    END IF;

    SELECT EXISTS (
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'products' AND column_name = 'family_id'
    ) INTO has_family;
    IF NOT has_family THEN
        RAISE EXCEPTION 'products.family_id nao existe';
    END IF;

    SELECT count(*) INTO view_rows FROM v_family_incoherent_members;
    -- Família vazia não é erro; o que não pode existir é membro incoerente numa
    -- base que ainda não tem nenhum vínculo.
    IF view_rows <> 0 THEN
        RAISE EXCEPTION 'ja existem % membros incoerentes ao criar a familia', view_rows;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- familia de produtos criada: snapshot de eixos, vinculo unico por produto e inconformidade visivel';
END $$;

COMMIT;

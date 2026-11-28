-- =============================================================================
-- 030 -- SOFT-DELETE DE PRODUTOS PARA A FUSAO (merged_into + merged_at)
-- =============================================================================
--
-- O QUE ESTA MIGRACAO ENTREGA -- E O QUE ELA NAO ENTREGA
--
--   Entrega a ESTRUTURA que permite a fusao de produtos duplicados sem apagar
--   nada: duas colunas em `products` (`merged_into`, `merged_at`), as
--   constraints que amarram o estado de fusao, um indice parcial para achar o
--   grupo e um self-check que falha alto se qualquer peca faltar.
--
--   NAO funde produto nenhum. `merged_into` nasce NULL em todas as linhas e o
--   self-check prova isso. NAO cria servico, rota, view nem job: a operacao em
--   si (re-apontar `presentations`, `price_refs`, `price_alerts`,
--   `line_items`, `staging_lines`, `product_attributes` e colapsar as
--   apresentacoes identicas) e outra unidade, com autorizacao propria --
--   desenho P1=A..P4=A aprovado pelo Jonas em 2026-11-28.
--
-- POR QUE SOFT-DELETE E NAO DELETE
--
--   O duplicado nao e lixo: ele carrega o historico que explica por que duas
--   grafias existiam (de qual loja veio cada uma, qual match_key as ligou).
--   Apagar a linha apagaria essa memoria. Pior: `products` e a chave logica de
--   presentations, line_items e price_refs; um DELETE fisico exigiria mover
--   todos os filhos na mesma transacao e, se a fusao estiver errada, nao ha
--   caminho de volta -- o produto morto nao volta com o mesmo id.
--
--   `merged_into` mantem o id vivo, apontando para o survivor; `merged_at`
--   registra QUANDO. Reverter e `UPDATE ... SET merged_into = NULL,
--   merged_at = NULL` mais o re-apontamento dos filhos: a fusao e uma decisao
--   reversivel, nao uma amputacao.
--
-- POR QUE DUAS COLUNAS E NAO UM `deleted_at`
--
--   "saiu do catalogo" e "foi fundido em X" sao estados diferentes. Um produto
--   retirado por engano nao tem survivor; um duplicado tem. Uma unica coluna
--   de data nao responde a pergunta central do dominio -- para onde esta
--   mercadoria foi? -- e o consumidor teria de adivinhar.
--
-- POR QUE A FUSAO EM CADEIA NAO E PROIBIDA AQUI
--
--   A constraint impede o caso sem sentido (produto fundido em si mesmo) e o
--   estado pela metade (aponta para alguem mas nao diz quando). Ela NAO impede
--   A -> B -> C, porque detectar ciclo exige olhar outras linhas, e um CHECK
--   nao enxerga outra linha. Quem resolve o survivor final e uma consulta
--   recursiva (ou o servico, que ja opera numa transacao so). Inventar um
--   trigger para isso colocaria a regra num lugar onde ninguem procura --
--   mesmo criterio da precedencia de marca em `db/026`.
--
-- POR QUE A FK NAO TEM ON DELETE
--
--   `fk_products_merged_into` fica com o NO ACTION padrao. Um survivor que
--   absorveu duplicados nao pode ser apagado enquanto eles apontarem para ele:
--   o banco recusa em vez de zerar o ponteiro em silencio, perdendo a
--   informacao de que houve fusao. Produto nao e apagado neste sistema --
--   e justamente o que esta migracao torna explicito.
--
-- IDEMPOTENCIA
--
--   `ADD COLUMN IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS` e bloco `DO` que
--   checa `pg_constraint` pelo nome antes de criar. Reaplicar o arquivo nao
--   altera estrutura nem dado e nao falha -- o mesmo criterio de `db/025` a
--   `db/029`.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. As duas colunas do estado de fusao
-- -----------------------------------------------------------------------------
-- Sem `REFERENCES` inline: a FK nasce anonima e a CI (passo "Every constraint
-- is named") recusa qualquer constraint de `public` fora de pk_/uk_/ck_/fk_.
-- A coluna entra sozinha e a FK e criada nomeada logo abaixo.
ALTER TABLE products
    ADD COLUMN IF NOT EXISTS merged_into uuid,
    ADD COLUMN IF NOT EXISTS merged_at   timestamptz;

COMMENT ON COLUMN products.merged_into IS
    'Survivor para onde este produto foi fundido. NULL = produto vivo no catalogo. Soft-delete reversivel: reverter e zerar junto com merged_at.';
COMMENT ON COLUMN products.merged_at IS
    'Instante da fusao. Sempre preenchido quando merged_into esta preenchido; os dois andam juntos (ck_products_merged_coerente).';

-- -----------------------------------------------------------------------------
-- 2. Constraints
-- -----------------------------------------------------------------------------
-- 2.1 FK nomeada para o survivor.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_products_merged_into') THEN
        ALTER TABLE products ADD CONSTRAINT fk_products_merged_into
            FOREIGN KEY (merged_into) REFERENCES products(id);
    END IF;
END $$;

-- 2.2 Um produto nao pode ser fundido em si mesmo: a linha apontaria para si,
--     o "survivor final" de uma consulta recursiva nunca terminaria e o
--     catalogo passaria a esconder um produto que existe. Nao e hipotese
--     teorica -- e o erro de um laco que recebe o survivor na lista de
--     duplicados (o servico recusa com 422; o banco nao deixa passar).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_merged_into_self') THEN
        ALTER TABLE products ADD CONSTRAINT ck_products_merged_into_self
            CHECK (merged_into IS NULL OR merged_into <> id);
    END IF;
END $$;

-- 2.3 Os dois campos andam juntos. `merged_into` sem `merged_at` e uma fusao
--     sem data (nao da para auditar nem ordenar o rollback); `merged_at` sem
--     `merged_into` e uma data que nao aponta para nada. Qualquer um dos dois
--     sozinho e estado pela metade, e estado pela metade nao tem leitura.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_products_merged_coerente') THEN
        ALTER TABLE products ADD CONSTRAINT ck_products_merged_coerente
            CHECK ((merged_into IS NULL) = (merged_at IS NULL));
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 3. Indice do grupo de fusao
-- -----------------------------------------------------------------------------
-- Consulta que ele serve: "quais produtos foram absorvidos por este survivor?"
-- (auditoria da fusao, tela de desfazer). Parcial porque o lado que importa e
-- a MINORIA: num catalogo saudavel quase toda linha tem merged_into NULL, e
-- indexar NULL em massa so pesaria a escrita. O catalogo vivo continua lendo
-- pela pk.
CREATE INDEX IF NOT EXISTS ix_products_merged_into
    ON products (merged_into) WHERE merged_into IS NOT NULL;

-- -----------------------------------------------------------------------------
-- 4. Self-check -- roda em qualquer banco da cadeia, e de novo na reaplicacao.
-- -----------------------------------------------------------------------------
DO $$
DECLARE
    faltando text := '';
    tipo     text;
BEGIN
    -- 4.1 As colunas existem, com o tipo certo.
    SELECT udt_name INTO tipo FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'products' AND column_name = 'merged_into';
    IF tipo IS DISTINCT FROM 'uuid' THEN
        faltando := faltando || 'products.merged_into(' || coalesce(tipo, 'ausente') || ') ';
    END IF;
    SELECT udt_name INTO tipo FROM information_schema.columns
     WHERE table_schema = 'public' AND table_name = 'products' AND column_name = 'merged_at';
    IF tipo IS DISTINCT FROM 'timestamptz' THEN
        faltando := faltando || 'products.merged_at(' || coalesce(tipo, 'ausente') || ') ';
    END IF;
    IF faltando <> '' THEN
        RAISE EXCEPTION 'colunas ausentes ou com tipo errado: %', faltando;
    END IF;

    -- 4.2 A FK aponta para products(id).
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint c
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
         WHERE c.conname = 'fk_products_merged_into'
           AND c.contype = 'f'
           AND c.conrelid = 'products'::regclass
           AND c.confrelid = 'products'::regclass
           AND a.attname = 'merged_into'
    ) THEN
        RAISE EXCEPTION 'fk_products_merged_into ausente ou apontando para o alvo errado';
    END IF;

    -- 4.3 As duas constraints de coerencia existem.
    IF (SELECT count(*) FROM pg_constraint
         WHERE conname IN ('ck_products_merged_into_self', 'ck_products_merged_coerente')) <> 2 THEN
        RAISE EXCEPTION 'constraints de coerencia da fusao ausentes em products';
    END IF;

    -- 4.4 O indice parcial existe.
    IF NOT EXISTS (SELECT 1 FROM pg_indexes
                    WHERE schemaname = 'public' AND tablename = 'products'
                      AND indexname = 'ix_products_merged_into') THEN
        RAISE EXCEPTION 'ix_products_merged_into ausente';
    END IF;

    -- 4.5 Esta migracao nao funde ninguem: nenhuma linha pode sair marcada.
    IF EXISTS (SELECT 1 FROM products WHERE merged_into IS NOT NULL OR merged_at IS NOT NULL) THEN
        RAISE EXCEPTION 'esta migracao nao funde produtos, mas ha linha com merged_into/merged_at';
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 5. Provas NEGATIVAS -- o guard so vale se morder.
-- -----------------------------------------------------------------------------
-- Um self-check que so testa o caminho feliz passa no vacuo: ele continuaria
-- verde se a constraint nao existisse. Aqui cada UPDATE e feito DE PROPOSITO
-- errado; o PASS so sai se o banco RECUSAR e se a linha original continuar
-- intacta depois da tentativa (o bloco de excecao desfaz a escrita).
DO $$
DECLARE
    alvo      uuid;
    outro     uuid;
    recusou   boolean;
    depois    uuid;
BEGIN
    -- Dois produtos distintos, ambos ainda vivos.
    SELECT id INTO alvo  FROM products WHERE merged_into IS NULL ORDER BY id LIMIT 1;
    SELECT id INTO outro FROM products WHERE merged_into IS NULL AND id <> alvo ORDER BY id LIMIT 1;

    IF alvo IS NULL THEN
        RAISE NOTICE 'RESULT: SKIP -- products vazio; provas negativas nao aplicaveis';
        RETURN;
    END IF;

    -- 5.1 Fundir em si mesmo tem de ser recusado (ck_products_merged_into_self).
    recusou := false;
    BEGIN
        UPDATE products SET merged_into = alvo, merged_at = now() WHERE id = alvo;
    EXCEPTION WHEN check_violation THEN
        recusou := true;
    END;
    IF NOT recusou THEN
        RAISE EXCEPTION 'ck_products_merged_into_self aceitou um produto fundido em si mesmo';
    END IF;

    -- 5.2 Apontar sem datar tem de ser recusado (ck_products_merged_coerente).
    --     Sem um segundo produto a prova de coerencia usa o proprio alvo como
    --     ponteiro -- a recusa tem de ser a da coerencia, nao a do self -- e
    --     por isso o caso 5.2 so roda quando existe `outro`.
    IF outro IS NOT NULL THEN
        recusou := false;
        BEGIN
            UPDATE products SET merged_into = outro, merged_at = NULL WHERE id = alvo;
        EXCEPTION WHEN check_violation THEN
            recusou := true;
        END;
        IF NOT recusou THEN
            RAISE EXCEPTION 'ck_products_merged_coerente aceitou merged_into sem merged_at';
        END IF;
    ELSE
        RAISE NOTICE 'NOTICE: products tem um unico produto vivo; prova 5.2 (coerencia) nao aplicavel';
    END IF;

    -- 5.3 Survivor inexistente tem de ser recusado (fk_products_merged_into).
    recusou := false;
    BEGIN
        UPDATE products SET merged_into = gen_random_uuid(), merged_at = now() WHERE id = alvo;
    EXCEPTION WHEN foreign_key_violation THEN
        recusou := true;
    END;
    IF NOT recusou THEN
        RAISE EXCEPTION 'fk_products_merged_into aceitou um survivor que nao existe';
    END IF;

    -- 5.4 Nenhuma das tentativas deixou marca.
    SELECT merged_into INTO depois FROM products WHERE id = alvo;
    IF depois IS NOT NULL THEN
        RAISE EXCEPTION 'uma tentativa recusada alterou o dado (merged_into=%)', depois;
    END IF;
END $$;

DO $$
BEGIN
    RAISE NOTICE 'RESULT: PASS -- fusao de produtos: merged_into + merged_at, FK, 2 constraints de coerencia e indice parcial; zero produto fundido';
END $$;

COMMIT;

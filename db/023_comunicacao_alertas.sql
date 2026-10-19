-- =============================================================================
-- 023 -- CAMADA DE COMUNICACAO (D5), FATIA 1: alerta in-app com dedup e silencio
-- =============================================================================
--
-- Fonte normativa: docs/superpowers/specs/2026-10-05-alertas-e-resumo-de-mercado.md,
-- aprovada em tres rodadas de revisao (2026-10-05). Este modulo implementa o
-- MVP do §9:
--
--   * as tres views derivadas do §7 -- v_price_movements, v_market_summary,
--     v_comparison_coverage;
--   * as tres colunas novas de price_alerts do §5.4 -- dedup_key, channel,
--     delivered_at -- com a chave unica do §5.3.4;
--   * nada de e-mail (§5.2: fase 2, exige opt-in que nao existe);
--   * nada de cesta (§9: proximo ciclo; depende de cobertura real).
--
-- O QUE ESTE MODULO NAO FAZ, E POR QUE
--   A spec foi escrita em 2026-10-05, antes de db/014 e db/016. Os §7 e §8
--   pedem produtor para min_30d/max_30d/var_pct_30d/samples_30d/obs_count_30d
--   e uma coluna nova price_refs.obs_count_30d. Essas colunas NAO existem mais:
--   db/016 (decisao D10) as removeu porque a janela virou consulta -- "sem 2
--   amostras, NULL, nunca 0". Recriar obs_count_30d como coluna armazenada
--   reverteria a D10 e criaria uma segunda verdade sobre a mesma janela.
--   Onde a spec e o schema divergem, o schema posterior vence; a divergencia
--   fica registrada aqui e no relatorio da entrega.
--
--   Consequencia pratica: a contagem de amostras que o alerta exige (§6.1:
--   >= 3 observacoes em 30 d) e calculada na view, no momento da consulta,
--   sobre a mesma definicao de janela do db/016 -- nunca lida de uma coluna.
--
-- REGRA DE DATA
--   Nenhum CURRENT_DATE neste arquivo. Toda ancora de data vem do dado
--   (max(ref_date) do titular) ou de parametro explicito. Uma view que usa
--   CURRENT_DATE muda de resultado amanha e nao e testavel (precedente: db/004
--   e db/016).
--
-- ISOLAMENTO
--   As tres views nascem com security_invoker = true. Sem isso, uma view criada
--   pelo dono das tabelas roda com os privilegios do dono e a RLS do db/020 e
--   ignorada (o superusuario sempre a ignora) -- a view devolveria linhas de
--   todos os titulares. Com security_invoker, quem consulta precisa passar
--   pelas policies, exatamente como consultaria a tabela.
-- =============================================================================

BEGIN;

-- -----------------------------------------------------------------------------
-- 1. price_alerts: registro de entrega, nao tabela nova (§5.4)
--
--    dedup_key   chave natural do §5.3.4: (user, produto, tipo, semana ISO da
--                ultima observacao). Indice UNIQUE parcial: as linhas antigas
--                (anteriores a este modulo) tem NULL e continuam validas;
--                NULL nao colide com NULL.
--    channel     'in_app' no MVP; 'email' existe so para o Phase 2. `read`
--                continua sendo "lido no app", nao "entregue".
--    delivered_at quando saiu pelo canal; `created_at` e quando o alerta nasceu.
-- -----------------------------------------------------------------------------

ALTER TABLE price_alerts ADD COLUMN IF NOT EXISTS dedup_key    TEXT;
ALTER TABLE price_alerts ADD COLUMN IF NOT EXISTS channel      TEXT;
ALTER TABLE price_alerts ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ;

-- Backfill minimo: todo alerta existente foi entregue in-app (o unico canal que
-- existia). Depois a coluna passa a ser NOT NULL com default.
UPDATE price_alerts SET channel = 'in_app' WHERE channel IS NULL;
ALTER TABLE price_alerts ALTER COLUMN channel SET DEFAULT 'in_app';
ALTER TABLE price_alerts ALTER COLUMN channel SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
         WHERE conname = 'ck_price_alerts_channel'
           AND conrelid = 'price_alerts'::regclass
    ) THEN
        ALTER TABLE price_alerts
            ADD CONSTRAINT ck_price_alerts_channel
            CHECK (channel IN ('in_app', 'email'));
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_price_alerts_dedup_key
    ON price_alerts (dedup_key)
    WHERE dedup_key IS NOT NULL;

COMMENT ON COLUMN price_alerts.dedup_key IS
    'Chave natural do alerta (spec D5 §5.3.4): user_id | product_id | alert_type | '
    'semana ISO da ultima observacao. UNIQUE parcial: um reprocessamento nao '
    'reenvia o mesmo alerta. NULL = linha anterior ao modulo 023.';
COMMENT ON COLUMN price_alerts.channel IS
    'Canal de entrega: in_app (MVP) ou email (Phase 2, so com opt-in).';
COMMENT ON COLUMN price_alerts.delivered_at IS
    'Quando o alerta saiu pelo canal. `read` continua sendo quando o usuario leu.';

-- -----------------------------------------------------------------------------
-- 2. v_price_movements -- ultima observacao contra a anterior do MESMO par
--
--    Par = (produto, loja) do titular, na mesma base_unit: comparar G com ML
--    seria comparar escalas (ADR-0003 §1). gap_days e var_pct sao calculados
--    por LAG, sem CURRENT_DATE -- a mesma consulta devolve o mesmo resultado
--    em qualquer dia.
--
--    samples_30d e a contagem de observacoes do par na janela de 30 dias que
--    TERMINA em ref_date, inclusive nas duas pontas (mesma definicao do
--    db/016). E o numero que o §6.1 usa: publicar exige 2, notificar exige 3.
--
--    movement_class: queda/alta/estavel pelo limiar de +-10% (§2.2); NULL
--    quando nao ha var_pct (primeira observacao) -- nunca 0.
-- -----------------------------------------------------------------------------

DROP VIEW IF EXISTS v_price_movements;

CREATE VIEW v_price_movements
WITH (security_invoker = true) AS
WITH obs AS (
    SELECT
        pr.id AS price_ref_id,
        pr.user_id,
        pr.product_id,
        pr.store_id,
        pr.base_unit,
        pr.ref_date,
        pr.base_price
    FROM price_refs pr
),
lagged AS (
    SELECT
        o.*,
        lag(o.ref_date)  OVER w AS prev_date,
        lag(o.base_price) OVER w AS prev_price
    FROM obs o
    WINDOW w AS (
        PARTITION BY o.user_id, o.product_id, o.store_id, o.base_unit
        ORDER BY o.ref_date
    )
),
windowed AS (
    SELECT
        l.*,
        (
            SELECT count(*)
              FROM price_refs pr2
             WHERE pr2.user_id    = l.user_id
               AND pr2.product_id = l.product_id
               AND pr2.store_id   = l.store_id
               AND pr2.base_unit  = l.base_unit
               AND pr2.ref_date BETWEEN l.ref_date - 29 AND l.ref_date
        ) AS samples_30d
    FROM lagged l
)
SELECT
    w.price_ref_id,
    w.user_id,
    w.product_id,
    w.store_id,
    w.base_unit,
    w.ref_date,
    w.base_price,
    w.prev_date,
    w.prev_price,
    (w.ref_date - w.prev_date) AS gap_days,
    CASE
        WHEN w.prev_price IS NOT NULL AND w.prev_price <> 0
        THEN round((w.base_price - w.prev_price) / w.prev_price * 100, 2)
    END AS var_pct,
    w.samples_30d,
    CASE
        WHEN w.prev_price IS NULL OR w.prev_price = 0 THEN NULL
        WHEN (w.base_price - w.prev_price) / w.prev_price * 100 <= -10 THEN 'DROP'
        WHEN (w.base_price - w.prev_price) / w.prev_price * 100 >=  10 THEN 'RISE'
        ELSE 'STABLE'
    END AS movement_class,
    -- Movimento valido do §2.2: as duas observacoes a <= 30 dias uma da outra.
    (w.prev_date IS NOT NULL AND (w.ref_date - w.prev_date) <= 30) AS valid_movement
FROM windowed w;

COMMENT ON VIEW v_price_movements IS
    'Ultima observacao de cada par (produto, loja, base_unit) contra a anterior, '
    'por titular. gap_days e a distancia entre as duas; var_pct e a variacao '
    'percentual (NULL na primeira observacao, nunca 0); samples_30d conta as '
    'observacoes na janela de 30 dias que termina em ref_date; valid_movement '
    'exige gap_days <= 30 (spec D5 §2.2). Sem CURRENT_DATE. security_invoker: '
    'a RLS do db/020 se aplica a quem consulta.';

-- -----------------------------------------------------------------------------
-- 3. v_market_summary -- ranking de loja por indice, nao por media crua (§3.2)
--
--    Uma loja so entra no ranking sobre produtos que COMPARTILHA com pelo menos
--    outra loja, e precisa de >= 3 desses produtos com par fresco (<= 90 d entre
--    as ULTIMAS observacoes das duas lojas -- definicao fixada no §1.1, nao a
--    menor distancia entre observacoes quaisquer).
--
--    price_index: para cada produto em comum e fresco, normaliza o preco da loja
--    pelo menor preco observado entre as lojas que tem o produto, e tira a media
--    por produto. Uma loja nao ganha por ter mais itens -- ganha por ser mais
--    barata nos produtos que ambas tem.
-- -----------------------------------------------------------------------------

DROP VIEW IF EXISTS v_market_summary;

CREATE VIEW v_market_summary
WITH (security_invoker = true) AS
WITH last_obs AS (
    SELECT DISTINCT ON (pr.user_id, pr.product_id, pr.store_id)
        pr.user_id,
        pr.product_id,
        pr.store_id,
        pr.base_unit,
        pr.ref_date,
        pr.base_price
    FROM price_refs pr
    ORDER BY pr.user_id, pr.product_id, pr.store_id, pr.ref_date DESC
),
pairs AS (
    SELECT
        a.user_id,
        a.store_id,
        a.product_id,
        abs(a.ref_date - b.ref_date) AS freshness_days
    FROM last_obs a
    JOIN last_obs b
      ON b.user_id    = a.user_id
     AND b.product_id = a.product_id
     AND b.store_id  <> a.store_id
),
store_product AS (
    SELECT
        p.user_id,
        p.store_id,
        p.product_id,
        bool_or(p.freshness_days <= 90) AS has_fresh_pair
    FROM pairs p
    GROUP BY p.user_id, p.store_id, p.product_id
),
comparable AS (
    SELECT
        l.user_id,
        l.product_id,
        l.store_id,
        l.base_price,
        min(l.base_price) OVER (PARTITION BY l.user_id, l.product_id) AS min_price,
        count(*)          OVER (PARTITION BY l.user_id, l.product_id) AS store_count
    FROM last_obs l
),
ratios AS (
    SELECT
        c.user_id,
        c.store_id,
        c.product_id,
        c.base_price / nullif(c.min_price, 0) AS ratio
    FROM comparable c
    JOIN store_product sp
      ON sp.user_id    = c.user_id
     AND sp.store_id   = c.store_id
     AND sp.product_id = c.product_id
    WHERE c.store_count > 1
      AND sp.has_fresh_pair
),
store_dates AS (
    SELECT
        l.user_id,
        l.store_id,
        min(l.ref_date) AS first_ref_date,
        max(l.ref_date) AS last_ref_date
    FROM last_obs l
    GROUP BY l.user_id, l.store_id
)
SELECT
    sp.user_id,
    sp.store_id,
    count(*)                                              AS shared_products,
    count(*) FILTER (WHERE sp.has_fresh_pair)             AS fresh_shared_products,
    round(avg(r.ratio), 4)                                AS price_index,
    sd.first_ref_date,
    sd.last_ref_date,
    (count(*) FILTER (WHERE sp.has_fresh_pair) >= 3)      AS eligible
FROM store_product sp
JOIN store_dates sd
  ON sd.user_id = sp.user_id AND sd.store_id = sp.store_id
LEFT JOIN ratios r
  ON r.user_id = sp.user_id AND r.store_id = sp.store_id AND r.product_id = sp.product_id
GROUP BY sp.user_id, sp.store_id, sd.first_ref_date, sd.last_ref_date;

COMMENT ON VIEW v_market_summary IS
    'Ranking possivel de lojas por titular (spec D5 §3.2): produtos compartilhados, '
    'produtos compartilhados com par fresco (<= 90 d entre as ultimas observacoes), '
    'price_index (media do preco normalizado pelo menor preco do produto) e '
    'eligible = fresh_shared_products >= 3. Abaixo de 3 a loja NAO entra no '
    'ranking -- o card fica em cobertura insuficiente. Sem CURRENT_DATE.';

-- -----------------------------------------------------------------------------
-- 4. v_comparison_coverage -- o card 1, consultado por toda tela (§2.1, §1.2)
--
--    observed_products   produtos com pelo menos uma observacao
--    comparable_products produtos com observacao em >= 2 lojas
--    fresh_comparable    produtos com >= 2 LOJAS FRESCAS (§1.1)
--    coverage_ratio      comparable / observed (NULL quando nao ha observacao --
--                        "sem dado" e diferente de zero, §1.2 item 3)
-- -----------------------------------------------------------------------------

DROP VIEW IF EXISTS v_comparison_coverage;

CREATE VIEW v_comparison_coverage
WITH (security_invoker = true) AS
WITH observed AS (
    SELECT
        pr.user_id,
        count(DISTINCT pr.product_id) AS observed_products,
        max(pr.ref_date)              AS last_ref_date
    FROM price_refs pr
    GROUP BY pr.user_id
),
store_counts AS (
    SELECT
        pr.user_id,
        pr.product_id,
        count(DISTINCT pr.store_id) AS store_count
    FROM price_refs pr
    GROUP BY pr.user_id, pr.product_id
),
last_obs AS (
    SELECT DISTINCT ON (pr.user_id, pr.product_id, pr.store_id)
        pr.user_id,
        pr.product_id,
        pr.store_id,
        pr.ref_date
    FROM price_refs pr
    ORDER BY pr.user_id, pr.product_id, pr.store_id, pr.ref_date DESC
),
fresh_pairs AS (
    SELECT
        a.user_id,
        a.product_id
    FROM last_obs a
    JOIN last_obs b
      ON b.user_id    = a.user_id
     AND b.product_id = a.product_id
     AND b.store_id  <> a.store_id
    WHERE abs(a.ref_date - b.ref_date) <= 90
    GROUP BY a.user_id, a.product_id
),
comparable AS (
    SELECT
        sc.user_id,
        count(*) FILTER (WHERE sc.store_count > 1) AS comparable_products
    FROM store_counts sc
    GROUP BY sc.user_id
),
fresh AS (
    SELECT fp.user_id, count(*) AS fresh_comparable_products
    FROM fresh_pairs fp
    GROUP BY fp.user_id
)
SELECT
    o.user_id,
    o.observed_products,
    coalesce(c.comparable_products, 0)      AS comparable_products,
    coalesce(f.fresh_comparable_products, 0) AS fresh_comparable_products,
    CASE
        WHEN o.observed_products > 0
        THEN round(coalesce(c.comparable_products, 0)::numeric / o.observed_products, 4)
    END AS coverage_ratio,
    o.last_ref_date,
    CASE
        WHEN o.observed_products = 0 THEN 'NO_OBSERVATIONS'
        WHEN coalesce(c.comparable_products, 0) = 0 THEN 'NO_COMPARISON'
        WHEN coalesce(c.comparable_products, 0) < 10 THEN 'INSUFFICIENT'
        ELSE 'OK'
    END AS coverage_state
FROM observed o
LEFT JOIN comparable c ON c.user_id = o.user_id
LEFT JOIN fresh f      ON f.user_id = o.user_id;

COMMENT ON VIEW v_comparison_coverage IS
    'Card 1 do Resumo Geral (spec D5 §2.1): por titular, produtos observados, '
    'comparaveis (>= 2 lojas), com >= 2 lojas frescas, a razao e o estado '
    '(NO_OBSERVATIONS, NO_COMPARISON, INSUFFICIENT < 10, OK). coverage_ratio e '
    'NULL quando nao ha observacao -- zero e "sem dado" sao coisas diferentes.';

-- -----------------------------------------------------------------------------
-- 5. Permissoes do papel da aplicacao
--
--    `db/020` concedeu SELECT/INSERT/UPDATE/DELETE em TODAS as tabelas da epoca.
--    Um GRANT em ALL TABLES e uma foto, nao uma regra: objetos criados depois
--    (estas views) ficam de fora e o papel da aplicacao recebe "permission
--    denied" na consulta -- exatamente o tipo de falha silenciosa que so
--    aparece em runtime. A concessao vai aqui, no mesmo modulo que cria os
--    objetos.
-- -----------------------------------------------------------------------------

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        GRANT SELECT ON v_price_movements, v_market_summary, v_comparison_coverage TO hs_app;
    END IF;
END $$;

-- -----------------------------------------------------------------------------
-- 6. Self-check do modulo
--
--    Roda em qualquer banco, inclusive vazio: nenhuma assercao depende de dado
--    real. Falha com excecao se o modulo nao ficou como declarado.
-- -----------------------------------------------------------------------------

DO $$
DECLARE
    missing TEXT;
    n_views INTEGER;
    n_invoker INTEGER;
    n_unique INTEGER;
    n_grants INTEGER;
    definition TEXT;
BEGIN
    SELECT string_agg(c.column_name, ', ')
      INTO missing
      FROM (VALUES ('dedup_key'), ('channel'), ('delivered_at')) AS c(column_name)
     WHERE NOT EXISTS (
           SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name   = 'price_alerts'
              AND column_name  = c.column_name
     );
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'price_alerts sem as colunas: %', missing;
    END IF;

    SELECT count(*), count(*) FILTER (WHERE 'security_invoker=true' = ANY(v.reloptions))
      INTO n_views, n_invoker
      FROM pg_class v
      JOIN pg_namespace n ON n.oid = v.relnamespace
     WHERE n.nspname = 'public'
       AND v.relname IN ('v_price_movements', 'v_market_summary', 'v_comparison_coverage');
    IF n_views <> 3 OR n_invoker <> 3 THEN
        RAISE EXCEPTION 'views esperadas 3 com security_invoker=true; encontradas % (invoker=%)',
            n_views, n_invoker;
    END IF;

    SELECT count(*) INTO n_unique
      FROM pg_index i
      JOIN pg_class c ON c.oid = i.indexrelid
     WHERE c.relname = 'uq_price_alerts_dedup_key' AND i.indisunique;
    IF n_unique <> 1 THEN
        RAISE EXCEPTION 'uq_price_alerts_dedup_key ausente ou nao unico (n=%)', n_unique;
    END IF;

    SELECT pg_get_viewdef('v_price_movements'::regclass, true) INTO definition;
    IF definition ~* 'current_date' THEN
        RAISE EXCEPTION 'v_price_movements depende de CURRENT_DATE';
    END IF;

    -- O papel da aplicacao precisa de SELECT nas tres views, ou a camada
    -- responde "permission denied" apenas quando a tela pedir.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hs_app') THEN
        SELECT count(*) INTO n_grants
          FROM unnest(ARRAY['v_price_movements', 'v_market_summary', 'v_comparison_coverage']) AS t(name)
         WHERE has_table_privilege('hs_app', t.name, 'SELECT');
        IF n_grants <> 3 THEN
            RAISE EXCEPTION 'hs_app sem SELECT em % das 3 views', n_grants;
        END IF;
    END IF;

    RAISE NOTICE 'RESULT: PASS -- price_alerts (3 colunas + unique), 3 views com security_invoker, SELECT para hs_app';
END $$;

COMMIT;

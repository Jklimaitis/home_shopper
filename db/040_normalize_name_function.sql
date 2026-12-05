-- db/040 — app.normalize_name(text): a MESMA normalização do nome canônico, no banco
--
-- Motivo (medido em 2026-12-04): o candidato por nome canônico do matcher comparava
-- `lower(btrim(p.name))` com a descrição do cupom. Mas o nome canônico é gravado por
-- `services/catalog_curation.normalize_name`, que também colapsa espaço e insere espaço
-- antes da unidade (`200ML` -> `200 ml`). Sem a mesma normalização dos dois lados, 7 de
-- 52 linhas indecididas casavam; com ela, 12.
--
-- Esta função é o espelho SQL de `normalize_name`:
--   1. btrim + minúsculo + espaço simples
--   2. número colado na unidade ganha espaço (`500g` -> `500 g`, `1,5l` -> `1,5 l`)
--   3. pontuação de borda removida (espaço, vírgula, ponto e vírgula, ponto)
--
-- O teste `tests/test_normalize_name_parity.py` compara Python x SQL em vários casos:
-- duas implementações da mesma regra divergem em silêncio se ninguém confrontar.

CREATE OR REPLACE FUNCTION app.normalize_name(texto text)
RETURNS text
LANGUAGE sql
IMMUTABLE
STRICT
PARALLEL SAFE
AS $$
    SELECT btrim(
             regexp_replace(
               regexp_replace(
                 lower(btrim(regexp_replace(coalesce(texto, ''), '\s+', ' ', 'g'))),
                 '(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*(kg|g|mg|ml|l|un|unid|cx|pc|pct)\y',
                 E'\\1 \\2', 'g'),
               '\s{2,}', ' ', 'g'),
             ' ,;.')
$$;

-- Índice de expressão: a consulta do matcher é igualdade sobre a forma normalizada.
CREATE INDEX IF NOT EXISTS idx_products_name_normalized
    ON products (app.normalize_name(name));

-- A aplicação precisa executar a função (o GRANT em schema `app` já cobre isso nas
-- migrações anteriores; explícito aqui para não depender de default de PUBLIC).
GRANT EXECUTE ON FUNCTION app.normalize_name(text) TO hs_app;

DO $$
DECLARE
    amostra text;
BEGIN
    SELECT app.normalize_name('  LEITE  Integral 1L  ') INTO amostra;
    IF amostra IS DISTINCT FROM 'leite integral 1 l' THEN
        RAISE EXCEPTION 'normalize_name divergiu do esperado: %', amostra;
    END IF;
    SELECT app.normalize_name('CAROCO200G PCT') INTO amostra;
    IF amostra IS DISTINCT FROM 'caroco200g pct' THEN
        RAISE EXCEPTION 'normalize_name partiu palavra no meio: %', amostra;
    END IF;
    RAISE NOTICE 'RESULT: PASS -- app.normalize_name(text) espelha a normalizacao do nome canonico';
END $$;

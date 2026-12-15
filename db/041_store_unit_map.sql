-- db/041 — mapa de unidade impressa opaca -> unidade reconhecida, por emissor (CNPJ)
--
-- Emissores como Carrefour e Atacadão imprimem rótulos opacos (`UN9`/`KG9`,
-- `UND9`/`UND8`/`PCT9`). O ADR-0003 §4 já os classifica como rótulos do
-- emissor, não unidades de medida: ficam verbatim em `staging_lines.sale_unit` e
-- em `presentation_sources.sale_unit`; a interpretação vive em
-- `presentations.sale_unit_recognized`.
--
-- O mapeamento é POR CNPJ do emissor (não por rede nem por nome): o mesmo
-- rótulo pode significar outra coisa em outra loja, e o CNPJ é a identidade
-- estável — a mesma regra do ADR/2026-10-17 sobre não propagar mapeamentos
-- entre lojas. Só entra aqui o que foi conferido; rótulo sem linha continua
-- opaco e não casa por unidade.
--
-- O matcher consulta este mapa para traduzir a unidade da linha e a unidade do
-- mapeamento da loja antes de comparar com `sale_unit_recognized`.
--
-- Idempotente: CREATE TABLE IF NOT EXISTS + INSERT ... ON CONFLICT DO NOTHING.

BEGIN;

CREATE TABLE IF NOT EXISTS store_unit_map (
    id              UUID        NOT NULL DEFAULT gen_random_uuid(),
    store_cnpj      TEXT        NOT NULL,
    printed_unit    TEXT        NOT NULL,
    recognized_unit sale_unit_recognized NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT pk_store_unit_map PRIMARY KEY (id),
    CONSTRAINT uk_store_unit_map_cnpj_printed UNIQUE (store_cnpj, printed_unit),
    CONSTRAINT ck_store_unit_map_cnpj CHECK (store_cnpj ~ '^[0-9]{14}$'),
    CONSTRAINT ck_store_unit_map_printed CHECK (btrim(printed_unit) <> '')
);

-- Leitura pelo papel da aplicação (o matcher roda como hs_app).
GRANT SELECT ON store_unit_map TO hs_app;

-- Rótulos conferidos em notas reais (2026-12-15). Rótulos opacos ainda não
-- mapeados (ex.: BDJ1/BDJ8/BDJ9, MCO5, PTE9 do Atacadão) ficam de fora até
-- confirmação: adivinhar semântica de unidade contaminaria o preço-base.
INSERT INTO store_unit_map (store_cnpj, printed_unit, recognized_unit) VALUES
    -- Carrefour Comercio e Industria Ltda — CNPJ 45.543.915/0050-60
    ('45543915005060', 'UN9', 'UN'),
    ('45543915005060', 'KG9', 'KG'),
    -- Atacadão S.A — CNPJ 75.315.333/0226-92
    ('75315333022692', 'UND9', 'UN'),
    ('75315333022692', 'UND8', 'UN'),
    ('75315333022692', 'KG9', 'KG'),
    ('75315333022692', 'PCT9', 'PCT')
ON CONFLICT (store_cnpj, printed_unit) DO NOTHING;

DO $$
DECLARE
    n INTEGER;
BEGIN
    SELECT count(*) INTO n FROM store_unit_map WHERE store_cnpj = '45543915005060';
    IF n < 2 THEN
        RAISE EXCEPTION 'store_unit_map: seed do Carrefour ausente (%)', n;
    END IF;
    SELECT count(*) INTO n FROM store_unit_map WHERE store_cnpj = '75315333022692';
    IF n < 4 THEN
        RAISE EXCEPTION 'store_unit_map: seed do Atacadao ausente (%)', n;
    END IF;
    IF NOT has_table_privilege('hs_app', 'store_unit_map', 'SELECT') THEN
        RAISE EXCEPTION 'store_unit_map: hs_app sem SELECT';
    END IF;
    RAISE NOTICE 'RESULT: PASS -- store_unit_map criada, seed por CNPJ e SELECT para hs_app';
END $$;

COMMIT;

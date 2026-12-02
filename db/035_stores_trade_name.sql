-- =============================================================================
-- 035 -- NOME FANTASIA DA LOJA NA TELA (`stores.trade_name`)
-- =============================================================================
--
-- POR QUE ESTA MIGRAÇÃO EXISTE
--
--   O nome que vem da nota fiscal é a RAZÃO SOCIAL: "ARMAZEM BRASIL COM
--   ALIMENTOS LTDA", "Cia Brasileira de Distribuicao". Ninguém chama a loja
--   assim — o nome do dia a dia é a fantasia (Sacolão, Atacadão, Sonda), e é
--   esse que o usuário reconhece na fila e na comparação.
--
--   A coluna `stores.trade_name` já existe desde o `db/001` e nunca foi usada
--   para exibição: tudo lia `stores.name`. Esta migração é o que liga uma na
--   outra, sem apagar a razão social (ela continua no banco, e a ficha da loja
--   devolve as duas).
--
-- O QUE ELA ENTREGA
--
--   * `ck_stores_trade_name_not_blank`: fantasia vazia (`''`) é dado ruim --
--     não distingue "sem fantasia" (NULL, cai na razão social) de "apaguei o
--     texto e sobrou espaço".
--   * `v_review_queue.store_name` passa a ser `COALESCE(trade_name, name)`, e
--     a view ganha `store_legal_name` com a razão social, para a tela poder
--     mostrar a fantasia em destaque e a razão social como detalhe.
--
-- ORDEM
--
--   Depois do `db/034`. Idempotente (constraint e view recriadas com guarda) e
--   sem DML: nenhuma loja é renomeada por esta migração — os nomes fantasia são
--   curadoria, e entram pelo `scripts/nome_fantasia.py`.
-- =============================================================================

BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'ck_stores_trade_name_not_blank'
    ) THEN
        ALTER TABLE stores
            ADD CONSTRAINT ck_stores_trade_name_not_blank
            CHECK (trade_name IS NULL OR btrim(trade_name) <> '');
    END IF;
END $$;

-- A view da fila é recriada inteira porque a lista de colunas muda (entra
-- `store_legal_name`). CREATE OR REPLACE só aceita acrescentar coluna no FINAL,
-- e a ordem aqui é a que o `api/main.py` lê por nome.
CREATE OR REPLACE VIEW v_review_queue AS
SELECT
    sr.id AS staging_receipt_id,
    sr.user_id,
    sr.source,
    sr.status,
    sr.total_gross,
    sr.discount_total,
    sr.amount_paid,
    sr.total_computed,
    sr.divergence_cents,
    COALESCE(s.trade_name, s.name) AS store_name,
    count(sl.id) FILTER (WHERE sl.product_id IS NULL AND NOT sl.discarded)
        AS unmatched_lines,
    count(sl.id) FILTER (WHERE sl.review_state IN ('PENDING', 'SKIPPED')
                          AND NOT sl.discarded)
        AS lines_to_review,
    count(sl.id) AS total_lines,
    count(sl.id) FILTER (WHERE sl.review_state = 'SKIPPED' AND NOT sl.discarded)
        AS lines_skipped,
    s.name AS store_legal_name
FROM staging_receipts sr
LEFT JOIN stores s ON s.id = sr.store_id
LEFT JOIN staging_lines sl ON sl.receipt_id = sr.id
WHERE sr.status IN ('PENDING', 'IN_REVIEW')
GROUP BY sr.id, sr.user_id, sr.source, sr.status, sr.total_gross,
         sr.discount_total, sr.amount_paid, sr.total_computed,
         sr.divergence_cents, s.trade_name, s.name
ORDER BY abs(sr.divergence_cents) DESC NULLS LAST,
         count(sl.id) FILTER (WHERE sl.product_id IS NULL) DESC;

-- Autoverificação: a view precisa expor as duas colunas e preferir a fantasia.
DO $$
DECLARE
    tem_fantasia BOOLEAN;
    tem_razao BOOLEAN;
BEGIN
    SELECT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_name = 'v_review_queue' AND column_name = 'store_legal_name')
      INTO tem_razao;
    SELECT EXISTS (SELECT 1 FROM information_schema.columns
                    WHERE table_name = 'v_review_queue' AND column_name = 'store_name')
      INTO tem_fantasia;
    IF NOT (tem_fantasia AND tem_razao) THEN
        RAISE EXCEPTION 'v_review_queue nao expoe store_name/store_legal_name';
    END IF;
    RAISE NOTICE 'RESULT: PASS -- db/035 aplicado';
END $$;

COMMIT;

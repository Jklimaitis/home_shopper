-- ==============================================================
-- db/021: indice unico em purchase_notes.staging_receipt_id
-- ==============================================================
-- Fecha a corrida achar-ou-criar da nota (ITEM 3b).
--
-- Sem indice unico, `SELECT ... FOR UPDATE` sobre linha inexistente
-- nao toma lock nenhum -- o Postgres nao tem gap lock para esse caso.
-- Duas execucoes concorrentes bifurcam a nota silenciosamente.
--
-- ON CONFLICT DO NOTHING precisa de um indice unico para determinar
-- o conflito. Este e o indice. NULL nao colide (indice parcial),
-- entao notas antigas sem staging_receipt_id ficam fora.
--
-- Idempotente: IF NOT EXISTS.
-- ==============================================================

CREATE UNIQUE INDEX IF NOT EXISTS uq_purchase_notes_staging_receipt
    ON purchase_notes (staging_receipt_id)
    WHERE staging_receipt_id IS NOT NULL;

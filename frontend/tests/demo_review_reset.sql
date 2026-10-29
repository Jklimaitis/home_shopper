-- Reset dos dados sintéticos da Tela 4, para a evidência rodar do zero.
-- Só toca ids 90000000-* criados por demo_review.sql; nada canônico.
BEGIN;
DELETE FROM line_items
 WHERE note_id IN (
   SELECT id FROM purchase_notes WHERE staging_receipt_id::text LIKE '90000000-%'
 );
DELETE FROM purchase_notes WHERE staging_receipt_id::text LIKE '90000000-%';
DELETE FROM staging_lines    WHERE receipt_id::text LIKE '90000000-%';
DELETE FROM staging_receipts WHERE id::text        LIKE '90000000-%';
COMMIT;

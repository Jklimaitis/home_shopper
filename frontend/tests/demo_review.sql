-- Dados de demonstração da Tela 4 (fila de revisão) para a evidência de
-- navegador. SINTÉTICO: descrições de cupom inventadas, valores redondos e o
-- domínio example.invalid. Nunca usar em produção; nunca rodar no banco
-- canônico — este arquivo é aplicado por `tests/demo_review_env.sh` num
-- container descartável.
--
-- É este arquivo que produz os casos que o contrato G13 descreve:
--   * nota com divergência de total (bloqueio de cabeçalho REAL vindo de
--     `header_blockers`, não reimplementado pela tela);
--   * nota sem loja e sem data declarada (dois bloqueios de cabeçalho);
--   * nota apta a consolidar (sem bloqueio, com linha aprovada ainda fora da
--     camada confiável) → CTA habilitado;
--   * linha PENDING com candidatos ambíguos do matcher (par de ids, sem nome);
--   * linha PENDING sem candidato (nenhum produto compatível);
--   * linha PENDING com vínculo proposto pelo matcher (ainda não confirmado);
--   * linha SKIPPED (D1: pular grava e a linha continua devendo decisão);
--   * linha CONFIRMED (aprovada, elegível para consolidação);
--   * linha discarded (fora da revisão, distinta de pendente);
--   * nota DONE (fora da fila → detalhe em leitura, sem decisão);
--   * nota sem linha nenhuma (falha de ingestão) — a view a mostra de propósito.
--
-- Datas fixas: o resultado não depende do dia em que a evidência roda.

BEGIN;

-- O titular é o mesmo do demo da Tela 3 (`demo_store_detail.sql`), e as lojas
-- e produtos também: assim as duas telas falam do mesmo catálogo sintético.
INSERT INTO users (id, name, email) VALUES
  ('00000000-0000-4000-8000-0000000000fe', 'Titular de demonstração', 'titular@example.invalid')
ON CONFLICT (id) DO NOTHING;

-- Duas apresentações reais no catálogo (a tela NÃO cria nenhuma: ela só vincula
-- o que já existe). Fator 1 e unidade reconhecida = elegíveis para consolidação.
INSERT INTO presentations (id, product_id, factor_base, content_kind, sale_unit_recognized) VALUES
  ('7a000000-0000-4000-8000-000000000001',
   '11111111-0000-4000-8000-000000000012', 1, 'UNKNOWN', 'UN'),
  ('7a000000-0000-4000-8000-000000000002',
   '11111111-0000-4000-8000-000000000011', 1, 'UNKNOWN', 'UN')
ON CONFLICT (id) DO NOTHING;

-- ── Nota A: apta a consolidar (sem bloqueio de cabeçalho) ───────────────────
INSERT INTO staging_receipts
  (id, user_id, source, source_ref, store_id, status, issued_at, total_gross, discount_total, amount_paid)
VALUES
  ('90000000-0000-4000-8000-00000000000a',
   '00000000-0000-4000-8000-0000000000fe', 'SEFAZ',
   '35260600000000000191650010000000011000000010',
   'aaaaaaaa-0000-4000-8000-00000000000a', 'IN_REVIEW', '2026-06-15', 30.00, 0, 30.00)
ON CONFLICT (id) DO NOTHING;

INSERT INTO staging_lines
  (id, receipt_id, line_no, description_raw, store_code, sale_unit, quantity,
   unit_price, discount_line, line_total, product_id, presentation_id,
   match_source, match_note, reviewed, discarded, review_state)
VALUES
  -- 1. pendente com dois candidatos compatíveis (ambiguidade real do matcher)
  ('91000000-0000-4000-8000-000000000001',
   '90000000-0000-4000-8000-00000000000a', 1, 'COXA DE FRANGO SWIFT 1KG', '101', 'UN',
   1.000, 10.00, 0, 10.00, NULL, NULL, 'NONE',
   '{"reason": "ambiguous_description", "candidates": [{"presentation_id": "7a000000-0000-4000-8000-000000000001", "product_id": "11111111-0000-4000-8000-000000000012"}, {"presentation_id": "7a000000-0000-4000-8000-000000000002", "product_id": "11111111-0000-4000-8000-000000000011"}]}',
   FALSE, FALSE, 'PENDING'),
  -- 2. pendente sem nenhum candidato
  ('91000000-0000-4000-8000-000000000002',
   '90000000-0000-4000-8000-00000000000a', 2, 'ERVILHA SECA 1KG', NULL, 'UN',
   1.000, 5.00, 0, 5.00, NULL, NULL, 'NONE', '{"reason": "no_match"}',
   FALSE, FALSE, 'PENDING'),
  -- 3. pendente COM vínculo proposto pelo matcher (ninguém confirmou ainda)
  ('91000000-0000-4000-8000-000000000003',
   '90000000-0000-4000-8000-00000000000a', 3, 'LEITE UHT HERC INTEGRAL 1L', '102', 'UN',
   1.000, 9.00, 0, 9.00,
   '11111111-0000-4000-8000-000000000012', '7a000000-0000-4000-8000-000000000001',
   'DESCRIPTION', '{"reason": "description", "confidence": 0.9}',
   FALSE, FALSE, 'PENDING'),
  -- 4. adiada (SKIPPED): pular grava, reviewed continua FALSE
  ('91000000-0000-4000-8000-000000000004',
   '90000000-0000-4000-8000-00000000000a', 4, 'ARROZ BRANCO TIPO 1 5KG', '103', 'UN',
   1.000, 6.00, 0, 6.00, NULL, NULL, 'NONE', '{"reason": "no_match"}',
   FALSE, FALSE, 'SKIPPED'),
  -- 5. descartada: fora da revisão E fora da soma (trigger)
  ('91000000-0000-4000-8000-000000000005',
   '90000000-0000-4000-8000-00000000000a', 5, 'LINHA ILEGIVEL DO CUPOM', NULL, 'UN',
   1.000, 20.00, 0, 20.00, NULL, NULL, 'NONE', NULL,
   FALSE, TRUE, 'PENDING')
ON CONFLICT (id) DO NOTHING;

-- ── Nota B: sem loja e sem data (dois bloqueios de cabeçalho) ───────────────
INSERT INTO staging_receipts
  (id, user_id, source, source_ref, store_id, status, issued_at, total_gross, discount_total, amount_paid)
VALUES
  ('90000000-0000-4000-8000-00000000000b',
   '00000000-0000-4000-8000-0000000000fe', 'OCR',
   'ocr-demo-sem-loja-sem-data', NULL, 'IN_REVIEW', NULL, 20.00, 0, NULL)
ON CONFLICT (id) DO NOTHING;

INSERT INTO staging_lines
  (id, receipt_id, line_no, description_raw, store_code, sale_unit, quantity,
   unit_price, discount_line, line_total, product_id, presentation_id,
   match_source, match_note, reviewed, discarded, review_state)
VALUES
  ('91000000-0000-4000-8000-000000000011',
   '90000000-0000-4000-8000-00000000000b', 1, 'SABAO EM PO 1KG', NULL, 'UN',
   1.000, 10.00, 0, 10.00, NULL, NULL, 'NONE', '{"reason": "no_match"}',
   FALSE, FALSE, 'PENDING'),
  ('91000000-0000-4000-8000-000000000012',
   '90000000-0000-4000-8000-00000000000b', 2, 'LEITE UHT HERC INTEGRAL 1L', NULL, 'UN',
   1.000, 10.00, 0, 10.00,
   '11111111-0000-4000-8000-000000000012', '7a000000-0000-4000-8000-000000000001',
   'MANUAL', 'confirmado em revisao humana (demo)', TRUE, FALSE, 'CONFIRMED')
ON CONFLICT (id) DO NOTHING;

-- ── Nota C: divergência de total não explicada (R$ 1,00 acima da soma) ──────
INSERT INTO staging_receipts
  (id, user_id, source, source_ref, store_id, status, issued_at, total_gross, discount_total, amount_paid)
VALUES
  ('90000000-0000-4000-8000-00000000000c',
   '00000000-0000-4000-8000-0000000000fe', 'QRCODE',
   '35260600000000000191650010000000011000000020',
   'bbbbbbbb-0000-4000-8000-00000000000b', 'IN_REVIEW', '2026-05-01', 50.00, 0, 50.00)
ON CONFLICT (id) DO NOTHING;

INSERT INTO staging_lines
  (id, receipt_id, line_no, description_raw, store_code, sale_unit, quantity,
   unit_price, discount_line, line_total, product_id, presentation_id,
   match_source, match_note, reviewed, discarded, review_state)
VALUES
  ('91000000-0000-4000-8000-000000000021',
   '90000000-0000-4000-8000-00000000000c', 1, 'ARROZ BRANCO TIPO 1 5KG', NULL, 'UN',
   1.000, 20.00, 0, 20.00,
   '11111111-0000-4000-8000-000000000011', '7a000000-0000-4000-8000-000000000002',
   'MANUAL', 'confirmado em revisao humana (demo)', TRUE, FALSE, 'CONFIRMED'),
  ('91000000-0000-4000-8000-000000000022',
   '90000000-0000-4000-8000-00000000000c', 2, 'CAFE TORRADO 500G', NULL, 'UN',
   1.000, 29.00, 0, 29.00, NULL, NULL, 'NONE', '{"reason": "no_match"}',
   FALSE, FALSE, 'PENDING')
ON CONFLICT (id) DO NOTHING;

-- ── Nota D: fora da fila (DONE) — detalhe em leitura, sem decisão ───────────
INSERT INTO staging_receipts
  (id, user_id, source, source_ref, store_id, status, issued_at, total_gross, discount_total, amount_paid)
VALUES
  ('90000000-0000-4000-8000-00000000000d',
   '00000000-0000-4000-8000-0000000000fe', 'MANUAL',
   'manual-demo-consolidada', 'cccccccc-0000-4000-8000-00000000000c', 'DONE', '2026-04-01', 15.00, 0, 15.00)
ON CONFLICT (id) DO NOTHING;

INSERT INTO staging_lines
  (id, receipt_id, line_no, description_raw, store_code, sale_unit, quantity,
   unit_price, discount_line, line_total, product_id, presentation_id,
   match_source, match_note, reviewed, discarded, review_state)
VALUES
  ('91000000-0000-4000-8000-000000000031',
   '90000000-0000-4000-8000-00000000000d', 1, 'LEITE UHT HERC INTEGRAL 1L', NULL, 'UN',
   1.000, 15.00, 0, 15.00,
   '11111111-0000-4000-8000-000000000012', '7a000000-0000-4000-8000-000000000001',
   'MANUAL', 'confirmado em revisao humana (demo)', TRUE, FALSE, 'CONFIRMED')
ON CONFLICT (id) DO NOTHING;

-- ── Nota E: sem linha nenhuma (falha de ingestão) ──────────────────────────
INSERT INTO staging_receipts
  (id, user_id, source, source_ref, store_id, status, issued_at, total_gross, discount_total, amount_paid)
VALUES
  ('90000000-0000-4000-8000-00000000000e',
   '00000000-0000-4000-8000-0000000000fe', 'IMPORT',
   'import-demo-sem-linhas', 'dddddddd-0000-4000-8000-00000000000d', 'PENDING',
   '2026-06-01', NULL, 0, NULL)
ON CONFLICT (id) DO NOTHING;

COMMIT;

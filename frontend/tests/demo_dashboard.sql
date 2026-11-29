-- Dados de demonstração da Tela 1 (Dashboard/homepage) para a evidência de
-- navegador. SINTÉTICO: mesmas lojas, produtos e titular de
-- `demo_store_detail.sql` (ids 90000000-*/11111111-*/aaaaaaaa-*), valores
-- redondos e o domínio example.invalid. Nunca usar em produção; nunca rodar no
-- banco canônico — este arquivo é aplicado por `tests/demo_dashboard_env.sh`
-- num container descartável.
--
-- É este arquivo que produz, com dado real da API, os casos que o card
-- `TASK-FE-003` descreve:
--   * série de gasto com meses SEM compra (zero explícito) e o mês final
--     ancorado na ÚLTIMA compra (2026-10), nunca no mês corrente;
--   * variação de preço nas DUAS bordas da faixa ±10% inclusiva:
--       +10,00 e −10,00 (estável) e +10,01 / −10,01 (alta / queda);
--   * um par (produto, loja) com DUAS unidades na janela → aviso de unidade
--     mista, sem agregar G com UN;
--   * resumo de mercado com linha COMPARABLE (3 lojas, mesma unidade),
--     SINGLE_STORE_OBSERVATION e MIXED_UNITS;
--   * alertas com loja/preço/unidade/data em campos, um alerta de queda em
--     exatamente −10,00% (nasceu no limiar e é estável na faixa) e um alerta
--     SEM observação de preço vinculada (`PRICE_REF_MISSING`);
--   * cobertura com produtos do recorte sem preço na janela.
--
-- Datas fixas: o resultado não depende do dia em que a evidência roda.

BEGIN;

-- ── Compras: histórico de 2026-01 a 2026-10, com meses sem compra ──────────
-- `demo_store_detail.sql` já grava quatro notas (2026-09-10, 2026-10-02,
-- 2026-10-01, 2026-09-20). Aqui entram os meses anteriores; maio e junho de
-- 2026 ficam SEM compra de propósito (zero explícito na série de 6 meses).
INSERT INTO purchase_notes (id, user_id, store_id, access_key, purchase_date, amount_paid) VALUES
  ('33333333-0000-4000-8000-000000000010', '00000000-0000-4000-8000-0000000000fe',
   'aaaaaaaa-0000-4000-8000-00000000000a', NULL, '2026-01-20',  99.90),
  ('33333333-0000-4000-8000-000000000011', '00000000-0000-4000-8000-0000000000fe',
   'bbbbbbbb-0000-4000-8000-00000000000b', NULL, '2026-07-15', 210.00),
  ('33333333-0000-4000-8000-000000000012', '00000000-0000-4000-8000-0000000000fe',
   'aaaaaaaa-0000-4000-8000-00000000000a', NULL, '2026-08-12', 134.45)
ON CONFLICT (id) DO NOTHING;

-- ── Observações de preço: as bordas da faixa ±10% ─────────────────────────
-- A variação é calculada pela view `v_price_movements` (db/023) como
-- round((base_price - prev) / prev * 100, 2). Os pares abaixo dão exatamente:
--   AÇÚCAR/B   10.00 -> 11.00  = +10.00%  (estável: borda inclusiva)
--   MOLHO/A     2.99 ->  2.691 = −10.00%  (estável: borda inclusiva)
--   SAL/B       9.99 -> 10.99  = +10.01%  (alta)
--   FARINHA/C   9.99 ->  8.99  = −10.01%  (queda)
INSERT INTO price_refs (user_id, product_id, store_id, ref_date, base_price, base_unit) VALUES
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-000000000015', 'bbbbbbbb-0000-4000-8000-00000000000b', '2026-09-10', 10.00000000, 'UN'),
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-000000000015', 'bbbbbbbb-0000-4000-8000-00000000000b', '2026-10-05', 11.00000000, 'UN'),
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-000000000019', 'aaaaaaaa-0000-4000-8000-00000000000a', '2026-10-05',  2.69100000, 'UN'),
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-00000000001a', 'bbbbbbbb-0000-4000-8000-00000000000b', '2026-09-15',  9.99000000, 'UN'),
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-00000000001a', 'bbbbbbbb-0000-4000-8000-00000000000b', '2026-10-04', 10.99000000, 'UN'),
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-00000000001b', 'cccccccc-0000-4000-8000-00000000000c', '2026-09-15',  9.99000000, 'UN'),
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-00000000001b', 'cccccccc-0000-4000-8000-00000000000c', '2026-10-03',  8.99000000, 'UN'),
  -- Unidade mista no MESMO par (produto, loja): CAFÉ em Mercado Bom Preço com
  -- G (2026-10-01, do demo da Tela 3) e UN aqui. O par aparece em duas linhas.
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-000000000014', 'aaaaaaaa-0000-4000-8000-00000000000a', '2026-10-02', 18.90000000, 'UN')
ON CONFLICT (user_id, product_id, store_id, ref_date) DO NOTHING;

-- ── Cobertura: um produto do recorte SEM preço na janela ──────────────────
-- A AVEIA tem observação só em 2026-06-10, fora da janela de 30 dias. Ela
-- conta em `products.in_scope` (o acervo do recorte) e NÃO em
-- `products.covered` — é esse par que faz a cobertura ser texto de limite em
-- vez de "tudo coberto".
INSERT INTO products (id, name, category_id, base_unit) VALUES
  ('11111111-0000-4000-8000-00000000001e', 'AVEIA EM FLOCOS 500G',
   '9f1c0000-0000-4000-8000-000000000003', 'UN')
ON CONFLICT (id) DO NOTHING;

INSERT INTO price_refs (user_id, product_id, store_id, ref_date, base_price, base_unit) VALUES
  ('00000000-0000-4000-8000-0000000000fe', '11111111-0000-4000-8000-00000000001e',
   'aaaaaaaa-0000-4000-8000-00000000000a', '2026-06-10', 7.49000000, 'UN')
ON CONFLICT (user_id, product_id, store_id, ref_date) DO NOTHING;

-- ── Alertas: os quatro formatos que a tela precisa distinguir ─────────────
-- `price_ref_id` vem por SELECT da observação certa (nunca de texto livre):
-- é essa referência que dá loja, preço, unidade e data ao alerta.
INSERT INTO price_alerts
  (id, user_id, product_id, price_ref_id, alert_type, var_pct, message, read, created_at, channel, delivered_at)
SELECT
  '55555555-0000-4000-8000-000000000001', '00000000-0000-4000-8000-0000000000fe',
  pr.product_id, pr.id, 'PRICE_DROP', -12.50,
  'O preço do arroz caiu no Mercado Bom Preço.',
  FALSE, TIMESTAMPTZ '2026-10-09 08:30:00-03', 'in_app', TIMESTAMPTZ '2026-10-09 08:30:00-03'
FROM price_refs pr
WHERE pr.user_id = '00000000-0000-4000-8000-0000000000fe'
  AND pr.product_id = '11111111-0000-4000-8000-000000000011'
  AND pr.store_id = 'aaaaaaaa-0000-4000-8000-00000000000a'
  AND pr.ref_date = '2026-10-05'
ON CONFLICT (id) DO NOTHING;

-- Alta em EXATAMENTE +10,00%: o alerta nasceu no limiar e a faixa de ±10,00%
-- inclusiva classifica a variação como estável. Os dois fatos aparecem.
INSERT INTO price_alerts
  (id, user_id, product_id, price_ref_id, alert_type, var_pct, message, read, created_at, channel, delivered_at)
SELECT
  '55555555-0000-4000-8000-000000000002', '00000000-0000-4000-8000-0000000000fe',
  pr.product_id, pr.id, 'PRICE_RISE', 10.00,
  'O açúcar subiu no Supermercado Central.',
  FALSE, TIMESTAMPTZ '2026-10-08 19:10:00-03', 'in_app', TIMESTAMPTZ '2026-10-08 19:10:00-03'
FROM price_refs pr
WHERE pr.user_id = '00000000-0000-4000-8000-0000000000fe'
  AND pr.product_id = '11111111-0000-4000-8000-000000000015'
  AND pr.store_id = 'bbbbbbbb-0000-4000-8000-00000000000b'
  AND pr.ref_date = '2026-10-05'
ON CONFLICT (id) DO NOTHING;

-- Melhor preço, já lido: o alerta continua na lista com `read = true`.
INSERT INTO price_alerts
  (id, user_id, product_id, price_ref_id, alert_type, var_pct, message, read, created_at, channel, delivered_at)
SELECT
  '55555555-0000-4000-8000-000000000003', '00000000-0000-4000-8000-0000000000fe',
  pr.product_id, pr.id, 'BEST_PRICE', 3.00,
  'O leite está no menor preço do recorte.',
  TRUE, TIMESTAMPTZ '2026-10-07 11:00:00-03', 'in_app', TIMESTAMPTZ '2026-10-07 11:00:00-03'
FROM price_refs pr
WHERE pr.user_id = '00000000-0000-4000-8000-0000000000fe'
  AND pr.product_id = '11111111-0000-4000-8000-000000000012'
  AND pr.store_id = 'aaaaaaaa-0000-4000-8000-00000000000a'
  AND pr.ref_date = '2026-10-02'
ON CONFLICT (id) DO NOTHING;

-- Alerta SEM observação de preço vinculada (`PRICE_REF_MISSING`): a mensagem
-- traz números, e a tela NÃO os usa como loja/preço/unidade/data.
INSERT INTO price_alerts
  (id, user_id, product_id, price_ref_id, alert_type, var_pct, message, read, created_at, channel, delivered_at)
VALUES
  ('55555555-0000-4000-8000-000000000004', '00000000-0000-4000-8000-0000000000fe',
   '11111111-0000-4000-8000-000000000013', NULL, 'PRICE_DROP', -15.00,
   'Sabonete por R$ 1,79 na Mercearia da Esquina.',
   FALSE, TIMESTAMPTZ '2026-10-06 07:45:00-03', 'in_app', TIMESTAMPTZ '2026-10-06 07:45:00-03')
ON CONFLICT (id) DO NOTHING;

COMMIT;

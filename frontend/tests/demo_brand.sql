-- Marca de demonstração para a evidência da TASK-FE-BRAND (telas 2 e 3).
-- SINTÉTICO e descartável: só roda no banco do `demo_env.sh`, nunca no canônico.
--
-- Produz, de propósito, os cinco casos que a tela precisa distinguir:
--   * marca com procedência (`derivado` e `informado`);
--   * `sem_marca` — DECISÃO registrada (brand e origem nulos);
--   * `pendente` — ainda não avaliado;
--   * legado: marca com `brand_status`/`brand_origem` nulos;
--   * produto sem marca e sem status — "marca não registrada".
BEGIN;

-- Duas grafias da mesma marca em produtos diferentes: o filtro não diferencia
-- caixa e `GET /brands` deve devolver UMA linha para ela.
UPDATE products SET brand = 'Italac',  brand_origem = 'derivado',  brand_status = 'com_marca'
 WHERE name = 'LEITE UHT INTEGRAL 1L';

UPDATE products SET brand = 'Camil',   brand_origem = 'derivado',  brand_status = 'com_marca'
 WHERE name IN ('ARROZ BRANCO TIPO 1 5KG', 'FEIJÃO CARIOCA 1KG', 'AÇÚCAR REFINADO 1KG');

UPDATE products SET brand = 'Nestlé',  brand_origem = 'informado', brand_status = 'com_marca'
 WHERE name IN ('CAFÉ TORRADO E MOÍDO 500G', 'BISCOITO RECHEADO 130G');

-- Legado: marca herdada, sem procedência registrada (a constraint permite).
UPDATE products SET brand = 'Liza', brand_origem = NULL, brand_status = NULL
 WHERE name = 'ÓLEO DE SOJA 900ML';

-- Decisão: avaliado e sem fabricante.
UPDATE products SET brand = NULL, brand_origem = NULL, brand_status = 'sem_marca'
 WHERE name IN ('SAL REFINADO 1KG', 'FARINHA DE TRIGO 1KG');

-- Não avaliado.
UPDATE products SET brand = NULL, brand_origem = NULL, brand_status = 'pendente'
 WHERE name = 'MACARRÃO ESPAGUETE 500G';

-- Sem marca e sem decisão: o catálogo não registrou nada.
UPDATE products SET brand = NULL, brand_origem = NULL, brand_status = NULL
 WHERE name = 'MOLHO DE TOMATE 340G';

COMMIT;

\echo 'RESULT: brand de demonstração aplicada (5 estados + legado)'

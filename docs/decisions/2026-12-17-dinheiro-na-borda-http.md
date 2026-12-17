# 2026-12-17 — Dinheiro na borda HTTP: Decimal no novo, float legado só de exibição

## Contexto

A varredura de 2026-12-17 (confirmado 15, validado com Opus) encontrou a convenção do `CLAUDE.md`
("Dinheiro e quantidades: `NUMERIC`/`Decimal`, nunca `float`") contradita pelos modelos de
resposta da API: `PriceRef.base_price`, `LastPurchase.unit_price`/`paid_total` e
`ProductPriceStore.price*` são `float` (~31 ocorrências em `api/main.py`). No banco e nos cálculos
o valor é `NUMERIC`; o `float` é só a serialização JSON dessas respostas antigas. As rotas mais
novas (ex.: `MarketSummary`, `tests/test_api_market_summary.py`) já usam `Decimal` no modelo, que o
Pydantic serializa como string no fio ("Decimal como string, nunca float").

## Decisão (Jonas, 2026-12-17 — opção 1: ajustar a regra, sem migrar os modelos legados)

- **Banco e cálculo:** `NUMERIC`/`Decimal` sempre.
- **Resposta nova:** `Decimal` no modelo (string no JSON), como em `MarketSummary`.
- **Campos legados `float`:** exceção histórica documentada; são valores de exibição e **nunca**
  devem ser usados para recomputar nem realimentar cálculo. Migrá-los para `Decimal` mudaria o
  formato no fio (string) e o contrato do BFF sem ganho de correção — não agora.

## Efeito

- `CLAUDE.md` (seção Convenções, item "Dinheiro e quantidades") reescrito com a regra acima.
- Nenhuma mudança de comportamento ou de rota; os testes de contrato existentes continuam valendo.

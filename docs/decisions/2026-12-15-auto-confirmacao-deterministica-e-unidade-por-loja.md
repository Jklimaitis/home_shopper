# Decisão — confirmação determinística, lote de sugestões e unidade opaca por CNPJ

**Status:** **Decidida e implementada** (2026-12-15) — `db/041_store_unit_map.sql`,
`services/consolidation.py`, `services/matcher.py`, `api/main.py`,
`frontend/shell/review_views.py`.
**Decisão de:** Jonas Klimaitis — resposta "Pode começar pelo A então" à opção A
apresentada em 15/12/2026 (destravar o determinístico).
**Registro:** card `t_auto_confirm` não criado; decisão registrada aqui por ser
mudança de regra de negócio sobre a camada de preço.

## O que foi decidido

1. **Confirmação automática na ingestão** apenas para dois vínculos
   determinísticos do matcher:
   - `BARCODE` com `reason = "barcode_declared"` (GTIN declarado pela fonte,
     confiança 1.0; `source_field = "gtin"`);
   - `DESCRIPTION` com `reason = "description"` (frase já mapeada na loja em
     `presentation_sources`, confiança 0.9).
   Ficam **fora**: `gtin_candidate_from_store_code` (código da loja que só
   passou no crivo GS1 — "candidato verossímil, não confirmação") e
   `exact_name` (nome canônico idêntico, 0.8 — proposta do matcher que "nunca
   confirma sozinho"). A linha que a validação de medida recusaria (conflito
   explícito ou aviso de truncamento `C/N`) também não é confirmada sozinha:
   fica `PENDING` com a proposta visível.
   O `match_note` registra `confirmado automaticamente (GTIN declarado)` ou
   `confirmado automaticamente (descricao aprendida da loja)`.

2. **Botão de confirmação em lote** na tela de revisão
   (`POST /staging/receipts/{receipt_id}/confirm-proposals` →
   `POST /review/<id>/confirm-proposals/`): ação explícita do titular que
   confirma, numa transação, as linhas `PENDING`/`SKIPPED` não descartadas que
   **já têm** `product_id` e `presentation_id` propostos pelo matcher. Linha sem
   proposta continua dependendo de busca/curadoria; a validação de medida do
   caminho humano continua valendo (linha recusada fica `PENDING` e é contada
   em `conflict_lines`). Nada é criado no catálogo global.

3. **Mapa de unidade opaca por CNPJ do emissor** (`store_unit_map`, `db/041`):
   `printed_unit` (ex.: `UN9`, `UND9`, `PCT9`) → `recognized_unit`
   (`sale_unit_recognized`). O matcher traduz a unidade da linha e a unidade do
   mapeamento da loja antes de comparar; `staging_lines.sale_unit` e
   `presentation_sources.sale_unit` continuam verbatim. Seed inicial com rótulos
   conferidos em notas reais: Carrefour `UN9→UN`, `KG9→KG`; Atacadão
   `UND9→UN`, `UND8→UN`, `KG9→KG`, `PCT9→PCT`. Rótulos ainda não confirmados
   (`BDJ1`, `BDJ8`, `BDJ9`, `MCO5`, `PTE9` do Atacadão) ficam fora até decisão
   própria — adivinhar unidade contamina o preço-base.

## Por que

- 258 linhas na fila em 15/12 (223 decisões distintas), mas só 14 com vínculo
  proposto; o restante depende de catálogo/mapeamento. A confirmação determinística
  tira do caminho humano o que já tem evidência forte, sem depender de LLM.
- O ADR-0003 §4 já previa rótulos opacos por emissor; sem o mapa, todo item do
  Carrefour/Atacadão caía em `NO_MATCH` mesmo quando o produto existia no catálogo.
- A regra preserva a assimetria de confiança do matcher: fonte declarada e
  mapeamento aprendido são confirmação; candidato por checksum ou nome idêntico
  continua proposta.

## Consequências

- Nota nova com GTIN declarado ou descrição já mapeada na loja nasce com essas
  linhas `CONFIRMED`; consolidação continua sendo etapa separada.
- Linha confirmada em lote pode ser reaberta (`reopen`), como qualquer decisão.
- `frontend` passou a exibir o botão apenas quando há proposta válida; o texto
  "sem ação em massa por confiança" da tela/contrato é substituído pela regra
  acima (ação em lote explícita do titular, só sobre vínculo já proposto).

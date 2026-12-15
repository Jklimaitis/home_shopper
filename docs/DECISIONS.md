# Decisões arquiteturais do home_shopper

Este índice reúne registros de decisões arquiteturais (ADRs). Cada documento explica o
contexto, as alternativas e as consequências de uma escolha relevante. **Status `draft`/`proposed`
não significa que a decisão esteja aceita** — significa que o documento existe para revisão.

## Registros

| Registro | Tema | Status |
|---|---|---|
| [ADR-0001](adr/0001-product-identity-and-presentations.md) | Identidade de produtos e apresentações | **Aceita** (2026-10-01) — direção de domínio; critérios por categoria em [spec](../superpowers/specs/2026-10-01-product-equivalence-by-category.md) |
| [ADR-0002](adr/0002-association-review-and-consolidation.md) | Associação de itens, revisão humana e consolidação | **Implementada** (db/008, db/009) |
| [ADR-0003](adr/0003-units-base-price-and-aggregation.md) | Unidades de comparação, base price e agregação de preços | **Implementada** (db/002, db/003, db/013, db/014) |
| [ADR-0004](adr/0004-shared-catalogue-and-data-isolation.md) | Catálogo compartilhado e isolamento de dados de compra | **Implementada** (db/001–db/006) |
| [ADR-0005](adr/0005-privacy-minimisation-and-erasure.md) | Minimização, retenção e exclusão de dados (LGPD) | **Implementada** (parcialmente, db/010) |
| [ADR-0006](adr/0006-ingestion-idempotency-and-pipeline.md) | Ingestão assíncrona, idempotência e fronteira da compra | **Implementada** (db/001–db/006) |
| [ADR-0007](adr/0007-access-token-30-min-and-local-logout-limit.md) | Access token de 30 minutos e limite do logout local (P10b) | **Aceita** (2026-10-29) — `api/auth.py` e `services/session_expiry.py`; logout local **não** revoga JWT copiado nem outras sessões |

As definições de domínio estão em [CONTEXT.md](../CONTEXT.md). O estado implementado do banco
está documentado no [ERD](ERD.md).

## Decisões de infraestrutura e operação (não são ADRs de domínio)

| Documento | Tema | Status |
|---|---|---|
| [2026-10-05 — qual banco é canônico](decisions/2026-10-05-canonical-database.md) | Dois bancos com dados divergentes (`home_shopper-db` vazio vs `preco-pg`/`precos` com 15 notas); loader e input. Card `TASK-DB-005` | **Aceita** (2026-10-05) — (A) `home_shopper-db` canônico + (c) os 4 inputs faltantes reconstruídos de `precos`; base carregada e verificada 15/573 |
| [2026-10-05 — 8 categorias no escopo: Limpeza e Higiene](decisions/2026-10-05-escopo-8-categorias-limpeza-higiene.md) | Escopo do catálogo: 6 (PRD §6.2.2 / ADR-0001) × 8 (review de domínio de 2026-10-03); atributos das categorias novas. Card `TASK-DEC-D7` | **Aceita** (2026-10-05) — **8 categorias**; `product_type` + `variant` em Limpeza e Higiene; pet segue fora; PRD, ADR-0001, spec e seed alinhados |
| [2026-10-05 — conteúdo, unidade e embalagem da apresentação](decisions/2026-10-05-apresentacoes-conteudo-unidade-embalagem.md) | Segmento 1 das apresentações: `content_kind` + `content_quantity`, `sale_unit` verbatim com camada reconhecida, `container_type`, `multipack_quantity`. Card `t_7a4b0d31` (`TASK-DM-006`) | **Decidida e implementada** (2026-10-05) — `ddl_applied: true`; forma comercial separada do mapeamento em `db/005` |
| [2026-10-05 — forma, mapeamento e GTIN da apresentação](decisions/2026-10-05-apresentacoes-forma-mapeamento-gtin.md) | Segmento 2 (J1–J4): separar forma de mapeamento; GTIN em `presentation_identifiers`; `content_kind` NOT NULL com `DEFAULT 'UNKNOWN'`; unidade reconhecida na forma. Card `t_8f80f8d2` (`TASK-DEC-DM007`) | **Decidida e implementada** (2026-10-05) — `ddl_applied: true`; `products.ean` removido, `presentation_sources` criada |
| [2026-10-05 — implementação do DDL das apresentações](decisions/2026-10-05-ddl-apresentacoes-implementacao.md) | Registro de execução do DDL que realizou os segmentos 1 e 2. Card `t_2c659825` (`TASK-DM-009`) | **Implementada** (2026-10-05) — `ddl_applied: true`; colunas/unicidade/FKs detalhadas na [revisão](../reviews/2026-10-05-presentations-columns-uniqueness-fks.md) |
| [2026-10-05 — escrita no catálogo global](decisions/2026-10-05-escrita-catalogo-global.md) | Quem escreve no catálogo compartilhado: forma 1 (com aprovação) × forma 2 (base/overlay por usuário). Card `t_3c45bfcd` (`TASK-DEC-D3`) | **Aceita** (2026-10-05) — **forma 1**, escrita com aprovação; execução em `db/009`; consequência registrada: com um único usuário o aprovador é o próprio solicitante |
| [2026-10-05 — catálogo após o expurgo LGPD](decisions/2026-10-05-catalogo-apos-purge.md) | Destino do catálogo global quando o titular é excluído: aceitar o órfão × fabricar nota sintética. Decisão D8. Card `t_17526b27` (`TASK-DM-021`) | **Implementada** (2026-10-05) — **aceitar o órfão**; a UI mostra "sem histórico de preço"; `db/011` + teste de prova |
| [2026-10-05 — renumeração das migrações e ordem de integração](decisions/2026-10-05-renumeracao-migracoes-db.md) | Conflito de numeração entre `db/007`–`db/012` dos branches de origem; ordem final de integração. Card `t_21ea9537` (`TASK-DM-026`) | **Histórico — integração mergeada** (PR #4) — a decisão governou a ordem; não é regra ativa |
| [2026-10-06 — o conserto de órfão passa a `db/015`](decisions/2026-10-06-renumeracao-db014-db015.md) | Segunda renumeração do mesmo arquivo (`014` → `015`); a decisão congelada no corpo do card ficou inviável e foi superada. Card `t_01201486` | **Decidida e executada** (2026-10-06) — na branch do PR #6, provada em base descartável. **Ressalva:** o texto do documento diz "nada aplicado no canônico", e isso está **desatualizado** — o `db/015` foi aplicado depois (card `t_fd1b9057`, `done`) |
| [2026-10-29 — gate da CI para o shell Django](decisions/2026-10-29-gate-frontend-shell.md) | Os 8 testes de `frontend/shell/tests.py` não rodavam em nenhum gate. Passo único (`scripts/run_frontend_tests.sh`) chamado pelo `run_tests.sh` e pelo job `frontend-shell` da CI, sem Docker/Postgres. Card `t_a1ac8358` | **Decidida e implementada** (2026-10-29) — `browser_smoke.py` (Playwright/axe) fica **fora** do gate, por decisão separada registrada no documento |
| [2026-12-15 — confirmação determinística, lote de sugestões e unidade opaca por CNPJ](decisions/2026-12-15-auto-confirmacao-deterministica-e-unidade-por-loja.md) | Auto-confirmação na ingestão (GTIN declarado e descrição aprendida da loja), botão de confirmar sugestões do matcher, mapa `printed_unit → recognized_unit` por CNPJ (`db/041`). Decisão de Jonas: "Pode começar pelo A então" | **Decidida e implementada** (2026-12-15) — `db/041`, matcher, consolidação, API `/confirm-proposals` e BFF |

## Leitura por estado, não por número

Os registros 0002 a 0006 misturam situações que valem caminhos de revisão diferentes:

| Tipo | Registros | Significado |
|---|---|---|
| **Aceita** | 0001, 0007 | A direção foi revisada e aceita; o código ainda pode não segui-la |
| **Implementada** | 0002, 0003, 0004, 0006 | Decisão implementada no código e migrações |
| **Implementada (parcial)** | 0005 | Implementada com resíduo conhecido (foto do cupom no disco) |

Um registro retroativo (0003) deve ser lido como "o código fez isto — está certo?": a revisão
pode levar a **mudar o código**, não só o documento. Os demais devem ser lidos como "isto
será feito — está certo?".

## Processo

Discutir a decisão, registrar a proposta, revisar o documento e só então atualizar o status
para aceita. Alterações de implementação e migrações precisam de escopo e validação
próprios. Se uma decisão aceita for substituída, preservar o registro e apontar a decisão
sucessora.

## Revisão de tabelas (2026-10-03)

- [Regras aprovadas de stores, categories e presentations](reviews/2026-10-03-table-review.md)
  com decisões incrementais de domínio; nenhum DDL ou dado foi alterado. As colunas finais
  da apresentação e do mapeamento de origem continuam pendentes.
- [Avaliação do recorte brasileiro do Open Food Facts](research/2026-10-03-openfoodfacts-brazil.md)
  com síntese verificada, sem versionar o dump ou o recorte de produtos.

A aprovação dessas regras não aceita automaticamente outros ADRs, PRDs ou planos locais.

## Integrações externas em avaliação

| Tema | Status | Condição para retomada |
|---|---|---|
| Enriquecimento de alimentos pela API do Open Food Facts | **On Hold** | Retomar apenas após nova decisão do usuário, considerando declaração de uso/autorização do fornecedor e condições da licença. |

A integração não foi implementada. Enquanto estiver **On Hold**, não iniciar a integração,
não enviar solicitação ao fornecedor e não realizar novas consultas de produtos pela API.
Um dump JSONL local foi recebido e analisado; a avaliação offline não autoriza carga automática
no catálogo nem resolve as condições de reutilização. Os artefatos de referência foram
preservados localmente fora do Git; consulte a síntese acima.

## Lacunas conhecidas e registradas

Estas estão documentadas nos ADRs e são candidatas a trabalho, não a esquecimento:

1. **A exclusão LGPD deixa resíduo.** A imagem do cupom vive no disco e o `DELETE FROM users`
   não a apaga. Enquanto não houver expurgo, uma exclusão não é completa. → ADR-0005
2. **O isolamento por `user_id` é disciplina, não restrição.** Nenhuma view nova é impedida de
   omitir o filtro. → ADR-0004
3. **O número mínimo de amostras antes de uma janela gerar alerta não está decidido.** Um alerta
   de queda sobre uma única compra é ficção. A decisão D10 tirou as colunas `min_30d`/`max_30d`
   (a janela virou consulta, `db/016`), então o que existe hoje é a contagem da janela
   (`samples`) e uma regra fixa: abaixo de 2 observações não há variação — NULL, nunca 0. O
   mínimo continua sendo decisão de produto. → ADR-0003
   **Resolvido:** `db/013` adicionou `samples_30d` com CHECK `>= 1`.
4. **Os mapeamentos de unidade não se propagam entre emissores.** Uma filial nova do mesmo
   Atacadão exigiu revisão separada, corretamente. → ADR-0003
5. **`audit_log` retém JSONB e não tem política de expurgo.** → ADR-0005
   **Resolvido:** `db/010` criou `retention_policy` com trigger de expurgo.
6. **O peso drenado é um caso nomeado, não uma classe.** `ERVILHA 1KG` ≠ `ERVILHA 800G`, e nada
   mais: as demais conservas com peso declarado diferente caem na regra de apresentação. Como
   representar esse caso sem criar uma classe artificial ainda está aberto. → ADR-0001

## Próximos temas para discussão

Ainda sem numeração, portanto ainda sem registro:

- Procedimento para um item do catálogo compartilhado que se revela errado.
- A camada de comunicação: como uma queda de preço vira mensagem para o usuário, com
  deduplicação de envio e janela de silêncio.

## Integração da comunicação na main (2026-10-18)

A [spec D5 aprovada](superpowers/specs/2026-10-05-alertas-e-resumo-de-mercado.md)
passa a ter sua primeira fatia integrada: `db/023_comunicacao_alertas.sql`, três
views derivadas com `security_invoker`, serviço de alertas in-app e CLI com dedup
por semana ISO, silêncio de 7 dias por produto/tipo e digest diário. O mínimo de
3 observações para notificar segue a decisão ratificada abaixo; a janela é
calculada em leitura, preservando D10 (`db/016`), sem recriar colunas de 30 dias.
E-mail, cesta e geração de `BEST_PRICE` continuam fora desta fatia.

Autorização: `TASK-DEC-COM-023` (`t_7c555e63`), execução `TASK-COM-023`
(`t_4b155ed6`). [Validação da integração](reviews/2026-10-18-com023-integration.md).
Esta integração no Git não aplica migrações nem faz deploy em produção; ambos
continuam dependentes de autorização separada. A classificação de 2026-10-15
abaixo é histórica, inclusive as referências a implementação ainda não iniciada.

## Decisões de produto ratificadas em 2026-10-17

O registro [produto e ensaio isolado](decisions/2026-10-17-produto-e-ensaio-isolado.md) (`DEC-HS-PRODUTO-ENSAIO-20261017-01` r1) supera as perguntas pendentes sobre os itens 3, 4 e 6 da classificação histórica abaixo: mínimo de **3 observações em 30 dias para notificar / 2 para exibir variação**; **validação dos mapeamentos por loja sem propagação automática**; **peso drenado fora do escopo atual**. O público é amplo e a experiência principal deve ser simples, sem exigir conhecimento técnico.

O mesmo registro autoriza somente **ensaio isolado** de restauração/expurgo com preservação LGPD, não execução nem agendamento em produção. `purge_expired.py` trata payloads/e-mail; a remoção de imagens é feita por `purge_coupon_image.py` — a classificação histórica não deve ser lida como prova de execução de ambos em produção.

## Classificação de lacunas e próximos temas

Classificação produzida em 2026-10-15 pelo Tails, a partir do briefing
`HANDOFF-DEC-REGISTRO-20261015-01`. Cada item classificado como **decisão de produto do
Jonas**, **trabalho de código** ou **já resolvido**, com a evidência que sustenta a
marcação. Item sem evidência suficiente é declarado **lacuna**, não inferido.

### Lacunas conhecidas (6 itens)

| # | Item | Classificação | Evidência |
|---|---|---|---|
| 1 | A exclusão LGPD deixa resíduo (imagem do cupom no disco) | **Já resolvido (mecanismo)** | `db/010_retention_policy.sql` criou `retention_policy` + trigger `tr_retention_policy_target` + `v_retention_due`; `scripts/purge_expired.py` existe (10.133 B); policy registra `staging_receipts.file_path` com ação `DELETE_FILE` |
| 2 | O isolamento por `user_id` é disciplina, não restrição | **Já resolvido** | `db/020_rls_hardening.sql` habilita RLS em todas as tabelas com `user_id` (direto: `staging_receipts`, `purchase_notes`, `price_refs`, `price_alerts`, `user_credentials`, `data_erasure_requests`, `audit_log`; indireto: `staging_lines`, `line_items`), com policies SELECT/INSERT/UPDATE/DELETE usando `app.current_user_id()` |
| 3 | O número mínimo de amostras antes de uma janela gerar alerta não está decidido | **Decisão de produto do Jonas** | `db/013` adicionou `samples_30d` com CHECK `>= 1`; `db/016` removeu a coluna (a janela virou consulta em `v_price_window`). Hoje o sistema usa 2 observações como limiar implícito (NULL abaixo disso). O número mínimo continua sendo decisão de produto |
| 4 | Os mapeamentos de unidade não se propagam entre emissores | **Decisão de produto do Jonas** | Nenhum mecanismo de propagação automática existe. `db/005` separou forma de mapeamento, mas não há propagação entre emissores. Decisão: mapeamento validado para uma loja se aplica a outras do mesmo grupo? |
| 5 | `audit_log` retém JSONB e não tem política de expurgo | **Já resolvido** | `db/010` criou `retention_policy` para `audit_log.before_data` e `audit_log.after_data` (90 dias, ação `ANONYMIZE_PAYLOAD`) + trigger + `v_retention_due` |
| 6 | O peso drenado é um caso nomeado, não uma classe | **Decisão de produto do Jonas** | Nenhuma migration ou decisão trata peso drenado especificamente. `db/005` separou forma de mapeamento, mas não há classe para peso drenado. Decisão: atributo do produto (`drained_weight`) ou regra de apresentação? |

### Próximos temas (2 itens)

| # | Tema | Classificação | Evidência |
|---|---|---|---|
| 1 | Procedimento para um item do catálogo compartilhado que se revela errado | **Já resolvido (mecanismo)** | Decisão D3 (forma 1) define `ADJUSTMENT` com aprovação; `db/009_catalog_write_requests.sql` criou `catalog_write_requests` com `kind = 'ADJUSTMENT'` e `target_id` |
| 2 | A camada de comunicação: como uma queda de preço vira mensagem, com deduplicação e janela de silêncio | **Trabalho de código** | Spec existe e está aprovada (card `t_f8c4b82`, `done`); implementação não iniciada |

### Integrações externas (1 item)

| Tema | Classificação | Evidência |
|---|---|---|
| Enriquecimento de alimentos pela API do Open Food Facts | **Decisão do Jonas (On Hold)** | Decisão registrada em §"Integrações externas em avaliação"; condição de retomada declarada: retomar apenas após nova decisão do usuário, considerando declaração de uso/autorização do fornecedor e condições da licença |

### Perguntas objetivas ao Jonas

1. **Mínimo de amostras para alerta:** "Qual o número mínimo de observações numa janela
   para que um alerta de queda seja gerado? Hoje o sistema usa 2 (NULL abaixo disso)."
2. **Propagação de mapeamentos entre emissores:** "Um mapeamento de unidade validado para
   uma loja do Atacadão deve se aplicar automaticamente a outras filiais do mesmo grupo?"
3. **Peso drenado:** "Peso drenado (ex: `ERVILHA 1KG` ≠ `ERVILHA 800G`) deve ser tratado
   como atributo do produto (`drained_weight`) ou como regra de apresentação?"
4. **Expurgo LGPD em produção:** "O expurgo da imagem do cupom via
   `scripts/purge_expired.py` já foi executado no canônico e está agendado?"

### Recomendação de cards para trabalho de código

| # | Card sugerido | Justificativa |
|---|---|---|
| 1 | `TASK-LGPD-PURGE-EXEC`: Executar `scripts/purge_expired.py` no canônico e agendar execução periódica | Mecanismo existe (`db/010`), script existe, mas execução em produção não verificada |
| 2 | `TASK-COMUNICACAO-IMPL`: Implementar a camada de comunicação (queda → mensagem, deduplicação, janela de silêncio) | Spec aprovada (`t_f8c4b82`), implementação não iniciada |

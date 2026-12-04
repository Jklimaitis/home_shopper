# Plano de Sprints — home_shopper

> **Data:** 2026-10-02
> **Autor:** Sonic (Scrum Master)
> **Status:** Proposta para alinhamento com o time
>
> **Revisão 2026-10-05:** contagens revalidadas por leitura direta do banco (`precos`).
> Notas: 15 · linhas de item: 573 · cadastros de loja: 7 (7 CNPJs distintos). A unidade de
> contagem é o **cadastro de loja** (linha em `stores`), não "rede" — ver nota na seção 1.
>
> **Revisão 2026-10-18 — TASK-FE-SPRINT (`t_48ad56e0`):** planejamento operacional
> do front-end em §6.1. Status: **em curso; não comprometido**, aguardando ranges e datas
> validados pelos owners e a consolidação de produto. O restante do plano é histórico;
> suas declarações de inexistência não substituem os handoffs atuais do board.

---

## 1. Estado atual

| Componente | Status |
|---|---|
| Schema PostgreSQL 16 | **Pronto** — 20 tabelas, 8 views, 67 indexes, 22 triggers, 8 enums |
| ADRs | 0001 aceita; 0002 proposta; 0003–0006 rascunho |
| Dados de teste | 15 notas fiscais reais (573 linhas de item, 7 cadastros de loja) |
| API | **Código HTTP existente** — FE-002 distingue main, branch de comunicação e rotas faltantes; implantação/disponibilidade não comprovadas neste plano |
| Frontend | **Shell entregue, telas não implementadas** — `frontend/` no git (`e67cfff`, 8/8 testes do shell); onda 1 (FE-004→FE-005→FE-006) com range validado pelo owner; Dashboard sem contrato de leitura. Ver §6.1 |
| Worker assíncrono | **Inexistente** |
| Matcher de produtos | **Inexistente** |

> **Vocabulário — "cadastro de loja" ≠ "rede".** A unidade de contagem usada neste
> documento é o **cadastro de loja**: uma linha em `stores`, identificada pelo CNPJ do
> emitente (7 cadastros, 7 CNPJs distintos na revisão de 2026-10-05). **"Rede"** (bandeira
> ou grupo econômico) não é rastreada pelo banco: CNPJs distintos podem pertencer ao mesmo
> grupo, então o número de redes não é derivável de `stores`. Por isso nenhuma contagem
> deste documento é expressa em "redes"; onde antes se lia "6 redes", lê-se "cadastros de
> loja".

---

## 2. Visão geral dos sprints

```
Sprint 1 ──► Sprint 2 ──► Sprint 3 ──► Sprint 4 ──► Sprint 5
Ingestão    Matching     Revisão      Analytics    Produção
```

| Sprint | Objetivo | Entregável |
|---|---|---|
| 1 | Ingestão de notas fiscais | API + parser + worker + banco populado |
| 2 | Matching de produtos | Algoritmo de equivalência funcional |
| 3 | Revisão e consolidação | Tela de revisão + fluxo de confirmação |
| 4 | Analytics e dashboard | Painel de comparação de preços |
| 5 | Refinamento e produção | Performance, testes, LGPD |

---

## 3. Sprint 1 — Fundação de Ingestão

### Objetivo
Permitir que uma nota fiscal (NFC-e) seja enviada, parseada e armazenada no banco de dados, com todos os itens extrasíveis e prontos para matching.

### Entregáveis
1. **API FastAPI** com endpoint `POST /receipts/upload`
2. **Parser de NFC-e** (XML) — extrai cabeçalho + itens
3. **Worker assíncrono** (Celery + Redis) — processa upload fora do ciclo da requisição
4. **Banco populado** com as 15 notas fiscais reais (573 linhas de item, 7 cadastros de loja)

### Critérios de aceite
- [ ] Upload de uma nota real retorna `202 Accepted` com job_id
- [ ] Worker processa a nota e popula `staging_receipts` + `staging_lines`
- [ ] Checksum fecha (divergence_cents = 0) para notas sem desconto
- [ ] Notas com desconto não reportam divergência falsa
- [ ] Reprocessamento da mesma nota não duplica (idempotência)
- [ ] 15 notas reais estão no banco com todos os itens extraídos

### Dependências
- Schema (pronto)
- Knuckles: população do banco

### Riscos
- Parser de NFC-e pode não cobrir todos os formatos (QRCode, SEFAZ, OCR)
- Worker pode falhar silenciosamente

---

## 4. Sprint 2 — Matching de Produtos

### Objetivo
Reconhecer quando duas descrições de cupom referem-se ao mesmo produto canônico, e distinguir quando são produtos diferentes.

### Entregáveis
1. **Normalização textual** — lowercase, remoção de acentos, normalização de espaços
2. **Extração de quantidade + unidade** — regex para `1 kg`, `500 ml`, `12 un`
3. **Extração de marca e tipo de embalagem** — lista de marcas conhecidas + padrões
4. **Busca de candidatos** — `match_key` exato + `pg_trgm` para similaridade
5. **Verificação de atributos por categoria** — regras para laticínios, carnes, mercearia, bebidas, hortifruti, padaria
6. **Decisão** — automático (match único) vs pendente (ambiguidade ou não encontrado)

### Critérios de aceite
- [ ] `LEITE UHT HERC CX 12UN` e `LEITE INTEGRAL HERC 1L` → mesmo produto canônico
- [ ] `LEITE UHT INTEGRAL` e `LEITE UHT DESNATADO` → produtos distintos
- [ ] `COXA FRANGO` e `COXA DE FRANGO SWIFT 1 kg` → equivalentes
- [ ] `CUPIM COMBO` e `CUPIM` → produtos distintos
- [ ] `EXTRATO DE TOMATE` e `MOLHO DE TOMATE` → produtos distintos
- [ ] `COXA FRG` com contexto desconhecido → pendente
- [ ] `LEITE UHT HERC CX 12UN` sem informação de tipo → pendente
- [ ] Sistema nunca força associação apenas para produzir comparação
- [ ] Pendências não bloqueiam outras linhas da mesma nota

### Dependências
- Sprint 1 (staging populado)
- ADR-0001 (aceita)
- ADR-0002 (proposta — precisa ser revisada)

### Riscos
- Algoritmo pode ter falso positivo (associa produtos diferentes)
- Algoritmo pode ter falso negativo (não associa produtos equivalentes)
- Performance da busca por similaridade pode ser lenta

---

## 5. Sprint 3 — Revisão e Consolidação

### Objetivo
Permitir que o usuário revise os itens pendentes, confirme associações e consolide a nota parcialmente (itens resolvidos entram, pendentes ficam para depois).

### Entregáveis
1. **Tela de revisão** — lista de itens pendentes com candidatos sugeridos
2. **Fluxo de confirmação** — resumo da nota com valores originais + interpretações propostas
3. **Consolidação parcial** — itens aprovados entram em `purchase_notes` + `line_items`
4. **Reutilização de associações** — associações confirmadas viram apresentações reutilizáveis

### Critérios de aceite
- [ ] Usuário vê lista de itens pendentes com candidatos e diferenças destacadas
- [ ] Usuário pode selecionar candidato, confirmar que não é nenhum, ou pular
- [ ] Consolidação parcial cria `purchase_notes` + `line_items` apenas para itens resolvidos
- [ ] Itens pendentes permanecem em `staging_lines` para revisão posterior
- [ ] Tela mostra progresso (resolvidos / consolidados / pendentes)
- [ ] Não chama de concluída uma nota com pendências
- [ ] Associações confirmadas são reutilizáveis dentro do escopo válido

### Dependências
- Sprint 2 (matcher funcional)
- ADR-0002 (proposta — precisa ser revisada)

### Riscos
- Tela de revisão pode ser complexa demais para o usuário
- Consolidação parcial pode gerar inconsistências se mal implementada

---

## 6. Sprint 4 — Analytics e Dashboard

> Texto histórico abaixo: a spec do painel de 2026-10-04 §8 declara substituir esta
> seção para o painel e exclui alertas/cesta do MVP. Os cards atuais também pedem quatro
> telas. Essa divergência é de produto, não decisão de cadência: Tails consolida em
> TASK-FE-PRD (`t_daaaa518`). O plano de execução está em §6.1; não tratar a lista
> histórica como autorização para ampliar ou reduzir os cards.

### Objetivo
Mostrar ao usuário a comparação de preços entre lojas, com alertas de queda de preço e cesta equivalente.

### Entregáveis
1. **Painel de comparação** — preço atual por produto em cada loja
2. **Melhor preço** — loja mais barata por produto
3. **Alertas de queda** — notificação quando preço cai
4. **Cesta equivalente** — comparação de cesta entre lojas
5. **Gasto mensal** — inflação pessoal por loja

### Critérios de aceite
- [ ] Dashboard mostra preço atual de cada produto nos 7 cadastros de loja
- [ ] Dashboard indica qual loja tem o melhor preço por produto
- [ ] Alerta de queda é disparado quando preço cai X%
- [ ] Cesta equivalente compara preços entre lojas
- [ ] Gasto mensal mostra total por loja
- [ ] Dashboard indica cobertura incompleta quando há pendências

### Dependências
- Sprint 3 (consolidação funcional)
- ADR-0003 (rascunho — precisa ser revisada)

### Riscos
- Dashboard pode ser lento com muitos dados
- Alertas podem ser falsos positivos (janela com poucas amostras: a variação é NULL
  abaixo de 2 observações, e o número mínimo para alertar segue em aberto — TASK-SPEC-D5)

### 6.1 Sprint operacional do front-end — TASK-FE-SPRINT

- **Revisão:** `2026-10-29T15:28-03:00`, por <@U0C4RPA3LFL> (Sonic), contra a main `66634ae`.
  Substitui o rascunho de 2026-10-18, que ainda dizia "Frontend: Inexistente".
- **Escopo:** as quatro telas de `TASK-FE-001` a `TASK-FE-006` no board `home_shopper`.
  Nenhum card novo de tela; sem duplicatas.
- **Duas ondas, não uma sprint única.** Os gates **de produto** caíram em 2026-10-29
  (`DEC-HS-FRONTEND-20261029-01 r1`); os gates **de rota** não caíram todos.
  - **Onda 1:** FE-004 → FE-005 → FE-006 (as três têm contrato de leitura/escrita na main).
  - **Onda 2:** FE-003 Dashboard, sem nenhuma rota de leitura publicada.
- **Coordenação:** <@U0C4RPA3LFL> (Sonic); escalação: <@U0C4TQYNPPT> (Robotinik).
- **Unidade e fonte da estimativa:** minutos de esforço ativo, um worker, **WIP=1**.
  Validação nominal do owner real (Shadow) em `2026-10-29T15:24:11-03:00`, card `t_2882d968`,
  handoff `validation-handoff-2026-10-29.json`. Nenhum número abaixo foi inventado por Sonic.
- **Fontes:** `PRD.md` §10; `WIREFRAMES.md`; `DEC-HS-FRONTEND-20261029-01 r1` (P01–P10);
  `docs/api/2026-10-29-product-prices-contract.md`, `docs/api/2026-10-29-store-detail-contract.md`,
  `docs/api/2026-10-29-review-write-contract.md`; contrato FE-002 (`t_e7cdd0e7`).
- **Timebox:** a onda 1 soma **195–390 min** de esforço serializado. As datas ISO de cada ticket são
  **hipótese de calendário** derivada do range a partir da âncora `2026-10-29T18:00:00-03:00`;
  não há horas/dia reservadas e não é compromisso de entrega.
- **Correção de registro:** o texto "slot ocupado por FE-001; zero slot adicional" está **obsoleto
  desde `2026-10-18T03:07:56-03:00`**, quando FE-001 foi concluído. O slot de implementação está livre.

#### Tickets — ordem de prioridade P0 → P2

Ordem vigente: **FE-001 → FE-002 (ambos feitos) → FE-004 → FE-005 → FE-006 → FE-003**.
Base: P01 (a primeira experiência é buscar e comparar lojas) e contrato real disponível;
FE-003 é o último porque é a única tela sem rota de leitura.

- **[TASK-FE-001] Esqueleto do front-end** — `t_84ea9ad0`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-18T03:45:00-03:00` — **cumprido** em `2026-10-18T03:07:56-03:00`
  - prioridade: P0
  - depende_de: nenhuma
  - bloqueia: [TASK-FE-004, TASK-FE-005, TASK-FE-006, TASK-FE-003]
  - status: feito | estimativa validada: total 30–60 min, restante **0–0 min**, execução registrada 743 s
  - fato novo de 2026-10-29: `frontend/` está no git (`e67cfff`, merge `0625e42`) e os 8 testes do
    shell passam (Django 5.2.18, verificação de Shadow). O achado anterior de "pacote ausente neste
    host" está resolvido.
  - critério_aceite:
    - Estrutura documentada; shell renderiza `nav-top`, busca e navegação entre as quatro telas.
    - Tokens e componentes do design system consumidos, sem tokens hardcoded fora dele.
    - Screenshots mobile/desktop e README de execução disponíveis.
    - `api/` e `design_system/` sem regressão; placeholders identificados como tais.

- **[TASK-FE-002] Contrato de API das quatro telas** — `t_e7cdd0e7`
  - owner: <@U0C4R1FGC4W>
  - deadline: `2026-10-18T03:01:13-03:00` — **cumprido**
  - prioridade: P0
  - depende_de: nenhuma
  - bloqueia: [TASK-FE-004, TASK-FE-005, TASK-FE-006, TASK-FE-003]
  - status: feito | estimativa restante do contrato: **0–0 min**
  - critério_aceite:
    - Matriz das quatro telas com endpoint/view, estado existe/falta e payload; gaps nomeados.
    - Distinguir main, entrega em branch e disponibilidade no ambiente servido.
    - Somente mapeamento/contrato, nenhuma implementação implícita dos gaps.
    - Contrato entregue ≠ rota implementada: em 2026-10-29 os contratos executáveis são os de `docs/api/`.

- **[TASK-FE-004] Comparação de produto** — `t_3109d3e8`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-29T21:00:00-03:00` (hipótese de calendário; não é promessa de entrega)
  - prioridade: P0 — **primeira tela da onda 1** (P01); execução autorizada por Jonas em 2026-10-29
  - depende_de: nenhuma além da promoção deste plano; FE-001 e FE-002 já estão `done`
  - bloqueia: [TASK-FE-005] (capacidade/WIP)
  - gates_de_inicio:
    - rota de leitura: `GET /products/{product_id}/prices` ✓ (`api/main.py:531`) e
      `GET /products/search` ✓ (`api/main.py:110`)
    - sessão/origem (G12): P10A (sessão BFF server-side) e P10B (token 30 min, logout local) ✓ na main;
      T11 (invalidação entre abas/BFCache) **sem mecanismo** e fora do escopo desta tela
    - lacuna nomeada, **não** bloqueante: G06 — `GET /products` não aceita filtro; descoberta só por texto
  - estimativa: **90–180 min** de esforço, incluindo a espinha BFF **30–60 min**; espera externa 0
  - critério_aceite:
    - Consumo no servidor (BFF), bearer fora do navegador, sem `<script>` novo.
    - Render por `comparison.status`: COMPARISON (todos os empates destacados),
      SINGLE_STORE_OBSERVATION (rótulo "observação", nunca "melhor preço" — P07), NO_FRESH_STORE,
      MIXED_UNITS (sem preço calculado, unidade heterogênea explicada).
    - Preço sempre com `base_unit`; loja sem observação aparece explícita (`coverage = NO_OBSERVATIONS`).
    - `vs_comparator_mean_pct` só com `comparator_store_count` visível e data do comparador (P04).
    - Faixa de estabilidade ±10% inclusiva; seta **e** rótulo textual; ±2% não é herdado (P06).
    - Sem similares, sem "Comprar", sem CSV (P05); nome de loja nunca truncado.
    - Estados vazio/carregando/503/401 distintos; testes novos + 8 existentes verdes; screenshots.

- **[TASK-FE-005] Detalhe da loja** — `t_f0213786`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-29T22:30:00-03:00` (hipótese de calendário)
  - prioridade: P1 — segunda da onda 1 (drill-down da comparação, reusa "vs média")
  - depende_de: [TASK-FE-004]
  - bloqueia: [TASK-FE-006] (capacidade/WIP)
  - gates_de_inicio:
    - `GET /stores/{store_id}/products` ✓ (`api/main.py:1513`) e `GET /stores` ✓ (`api/main.py:265`)
    - **G06 não alcança esta tela**: a rota de loja já aceita `q` e `category_id`
    - pendência de grafo: hoje `t_f0213786` tem pai `t_ac8518ec` (FE-006), que inverte a ordem
      aprovada — ver "Dependências e paralelismo" e o card de religação de arestas
  - estimativa: **45–90 min** de esforço; espera externa 0
  - critério_aceite:
    - Lista de produtos com preço **e** `base_unit` juntos; `ref_date` visível.
    - "vs média" com os quatro insumos (`comparators_count`, `comparators_mean`,
      `latest_comparator_date`, `comparator_store_ids`); quatro nulos → rótulo `no_base_label`,
      **nunca** zero.
    - Rótulo do bloco declara `comparators_scope`/`window_rule`/`mean_rule` da própria resposta.
    - Bloco fiscal/cobertura com recorte próprio (P08), sem herdar `q`/`category_id`;
      `notes_with_access_key` vs `notes_without_access_key` distinguidos.
    - Paginação por `page.matched/returned/has_more`, nunca total inferido pelo tamanho da página.
    - Estados vazio/carregando/503/401; testes de ausência de base e de recorte fiscal; screenshots.

- **[TASK-FE-006] Fila de revisão** — `t_ac8518ec`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-30T00:30:00-03:00` (hipótese de calendário)
  - prioridade: P1 — terceira da onda 1 (fluxo independente, contrato fechado ponta a ponta)
  - depende_de: [TASK-FE-005]
  - bloqueia: [TASK-FE-003] (capacidade/WIP)
  - gates_de_inicio:
    - `GET /staging/receipts` ✓ (`:834`), `GET .../lines` ✓ (`:935`),
      `PATCH .../lines/{line_id}` ✓ (`:1051`), `GET .../consolidation` ✓ (`:1143`),
      `POST .../consolidate` ✓ (`:1165`) — **G13 completo**
    - T11 sem mecanismo, explicitamente **fora** desta tela (fluxo SSR com formulário)
  - estimativa: **60–120 min** de esforço; espera externa 0
  - critério_aceite:
    - Decisão e consolidação por formulário SSR com CSRF, sem `fetch` e sem JS novo.
    - Fila na ordem que o servidor entrega (não reordenar no template); cabeçalho/totais vêm da fila.
    - Confirmação como etapa do detalhe, com resumo e CTA "Consolidar itens aprovados" (P09).
    - Bloqueios lidos de `GET .../consolidation`; CTA só com `complete` e `blockers` vazio; recusa
      do servidor exibida como veio.
    - Sem ação em massa por confiança; `discarded` distinto de pendente.
    - "Pular" grava `SKIPPED` e a linha continua em `lines_to_review` (D1).
    - `progress.consolidated = null` renderizado como desconhecido, nunca zero.
    - Sem promoção ao catálogo global (D3); 401/403/409 distintos; testes + screenshots.

- **[TASK-FE-003] Dashboard (Homepage)** — `t_03452835`
  - owner: <@U0C4VJHMY4C>
  - deadline: **não aprovado** — célula vazia por ausência de contrato de leitura
  - prioridade: P2 — onda 2, última da fila
  - depende_de: [TASK-FE-006, `t_465e0ffd` (G11), `t_a4627aae` (G02), `t_954e23c0` (G03),
    `t_a2d0220e` (MOV), `t_cd38b075` (MKT)] — as cinco rotas estão abertas no board
  - bloqueia: nenhuma
  - estimativa: **não estimável** (célula vazia). Motivo nomeado: não existem `GET /coverage`,
    `GET /price-alerts` (nem `read`), gasto por período, `GET /price-movements` nem
    `GET /market-summary` na main `66634ae`; "recentes" (P03) só existe produto a produto.
    Donos: Knuckles (rotas) e gate de autorização de Jonas (`t_80f18d48`). Range ausente ≠ esforço zero.
  - critério_aceite (válidos quando desbloqueado):
    - Gasto por período com mês inicial = última compra e seletor (P08).
    - Diferença de preço por produto/unidade com datas, **sem** economia média (P02).
    - Variação com faixa ±10% inclusiva, seta e rótulo textual (P06).
    - Alertas com loja, preço, unidade e data (G02); recentes = preços registrados com data (P03).
    - Cobertura como texto de limite em bloco de recorte próprio (P08).
    - Estados vazio/skeleton/erro/401; testes de borda do limiar; screenshots mobile/desktop.

#### Dependências e paralelismo

- **Gates de produto (fechados):** P01–P09 ratificados, P10(a) autorizado e P10(b) implementado.
  Nenhuma tela depende mais de decisão de produto; Sonic não redefine escopo.
- **Gates técnicos por tela**, nomeados como condição de início (não herdados de FE-001):
  - FE-004: G07 ✓ · G12/P10A/P10B ✓ · G06 ✓ (descoberta com filtros e página; contrato de
    2026-10-29, `docs/api/2026-10-29-product-catalog-contract.md`) · T11 fora de escopo
  - FE-005: G10 ✓ · P04 (média simples entre as outras lojas) entregue no payload ✓ · G06 não alcança
  - FE-006: G13 ✓ (leitura, decisão, consolidação) · T11 fora de escopo
  - FE-003: G11 ✗ · G02 ✗ · G03 ✗ · MOV ✗ · MKT ✗ · recorte de recentes (P03) ✗
- **WIP=1 e arestas de capacidade (não funcionais):** FE-004 → FE-005 → FE-006 → FE-003.
  Um card em execução por vez; card em revisão/bloqueio mantém o slot.
- **Conflito de grafo aberto (bloqueante de fluxo):** as arestas gravadas no board ainda codificam a
  ordem de 2026-10-18 — `t_3109d3e8` (FE-004) → `t_03452835` (FE-003) → `t_ac8518ec` (FE-006) →
  `t_f0213786` (FE-005). Com elas, FE-005 só seria promovido depois de FE-003, cujas cinco rotas não
  existem: a onda 1 pararia em FE-004. As arestas novas não podem ser criadas por `kanban_link`
  (ciclo rejeitado) e a remoção não é exposta às ferramentas de worker.
  Ação: card de religação de arestas, dono <@U0C4TQYNPPT>. Até lá, a ordem válida é a deste documento,
  não a do grafo.
- **Paralelismo permitido:** Knuckles nas cinco rotas de FE-003 (onda 2); Tails na documentação;
  Sonic na cadência. Proibido: dois workers de tela ao mesmo tempo ou checkout compartilhado.
- Cada tela consome o shell de FE-001 no próprio worktree (`<repo>/.worktrees/<task-id>`,
  branch `home_shopper/<task-id>-<slug>`). Sonic não executa commit, push, merge nem deploy.

#### Ranges, datas e condição de compromisso

- Ranges validados pelo owner real em `2026-10-29T15:24:11-03:00` (`t_2882d968`):
  FE-004 **90–180 min**, FE-005 **45–90 min**, FE-006 **60–120 min**; onda 1 **195–390 min**.
- FE-001: total previsto 30–60 min, restante 0–0, execução registrada 743 s, deadline cumprido.
- FE-002: 0–0 min (contrato).
- FE-003: **sem range e sem deadline técnico**; a célula fica vazia por ausência de contrato de leitura.
- As datas ISO por ticket são hipótese aritmética a partir de `2026-10-29T18:00:00-03:00`;
  não houve reserva de horas/dia nem compromisso de prazo. A espera externa está separada do esforço
  e é 0 na onda 1, porque as rotas já estão na main.
- Consequência para o critério de aceite 4 do card de planejamento: **3 de 4 células preenchidas**
  com validação nominal; FE-003 vazia. O critério **não** é declarado atendido integralmente e o plano
  não promete entrega do Dashboard.

#### Riscos e responsáveis

- **R1 — grafo não corresponde à ordem aprovada (fluxo).** FE-005 preso atrás de FE-003, que não tem
  rota: a onda 1 entrega uma tela e para. Dono: <@U0C4TQYNPPT>. Mitigação: religar as arestas antes do
  fim de FE-004.
- **R2 — instância servida desatualizada.** A API em container é de 2026-10-27, com 12 paths e nenhuma
  rota nova; evidência de dado real exige rebuild/redeploy **não autorizado**. Dono: <@U0C4TQYNPPT>.
  Mitigação: evidência por execução local do build de `66634ae`, declarada como tal.
- **R3 — duas asserções do shell incompatíveis com tela integrada:** `assertNotContains("R$")` e
  `test_no_database_apps_or_api_coupling` (DATABASES dummy; proíbe `requests`/`httpx`/`psycopg2`).
  Implementação: <@U0C4VJHMY4C>; coordenação da mudança no shell: Sonic/Robotinik.
  Mitigação: ajustar as asserções no worktree da tela, com justificativa, mantendo os 8 testes verdes.
- **R4 — espinha BFF embutida em FE-004 (30–60 de 90–180 min).** Decisão de fluxo: manter embutida na
  onda 1 — separar agora adicionaria um gate à frente. Se estourar 60 min, vira card próprio.
- **R5 — G12/T11.** Sessão BFF (P10A) e token/logout (P10B) existem; T11 (limpar apresentação entre
  abas/BFCache/offline) segue **sem mecanismo** e fora dos ranges das três telas. Risco residual aceito
  explicitamente; não declarar T11 resolvido nem bloquear tela por ele.
- **R6 — FE-003 sem contrato de leitura.** Cinco rotas + recorte de recentes. Risco de o plano ser lido
  como "4 telas prontas": 3 têm range, 1 tem célula vazia. Donos: Knuckles (rotas), Jonas (gate).
- **R7 — G06 fechado (era: parcial).** `GET /products` **filtra e pagina** desde o contrato de
  2026-10-29 (`q`, `category_id`, `brand`, `brand_status`, `sort`, `limit`, `offset`; 24 testes em
  `tests/test_api_products_catalog.py`). Registro histórico do risco: naquele momento a descoberta
  era só por texto e era proibido simular filtro em template sobre lista truncada. Continua valendo
  a proibição de simular filtro no template — hoje simplesmente não é preciso.
- **R8 — produto aplicado (não reabrir):** sem economia média (P02); sem similares/Comprar/CSV (P05);
  ±10% inclusivo (P06); "melhor preço" só com >1 loja fresca e todos os empates destacados (P07);
  média simples entre as outras lojas, 30 dias, com nº de comparadores e data (P04); cobertura como
  limite em bloco de recorte próprio (P08); consolidação com bloqueios reais (P09).
  Se a implementação exigir mudar isso, para e escala — Sonic não redefine regra de negócio.
- **R9 — colisão de base comum.** Quatro telas, um owner, mesmo shell/base. Worktree por card;
  arquivo compartilhado tocado por duas frentes exige comentário `hotspot:` no card antes de empilhar.

#### Cadência mínima e aceite de entrega

- **Uma linha por dia útil por card em execução:** `feito | em curso | bloqueio | risco` + evidência +
  próximo passo + owner do bloqueio. Sonic consolida em `#operacao`, na thread onde já participa.
- **Checkpoints:** ao fim de cada tela e consolidado diário às 18h `America/Sao_Paulo`.
  Se o deadline-hipótese estourar, o card é comentado no mesmo dia com o motivo — não há reajuste silencioso.
- **Bloqueio sem dono** escala a <@U0C4TQYNPPT> no mesmo dia; bloqueio com dono fica registrado no card.
- **Review por tela:** teste demonstrável + screenshots mobile/desktop + distinção explícita entre dado
  real, placeholder e mock + critérios conferidos um a um. Sem deploy por Sonic.
- **Retrospectiva ao fim da onda 1** no mesmo fio: manter, corrigir, ação com dono.
- **Mínimo de cerimônia:** este documento + comentários de card + um consolidado diário. Sem daily.

---

## 7. Sprint 5 — Refinamento e Produção

### Objetivo
Preparar o sistema para uso real: performance, testes de integração, ADRs pendentes e LGPD.

### Entregáveis
1. **Performance** — cache de associações, índices otimizados, processamento assíncrono
2. **Testes de integração** — fluxo completo (upload → matching → revisão → consolidação → dashboard)
3. **ADRs pendentes** — revisar e aceitar 0002, 0003, 0004, 0005, 0006
4. **LGPD** — expurgo de imagens de cupom, retenção de dados, expurgo de auditoria
5. **Documentação** — README atualizado, guia de deploy

### Critérios de aceite
- [ ] Upload de nota com 56 linhas processa em < 30s
- [ ] Dashboard carrega em < 2s com 573 linhas de item
- [ ] Testes de integração cobrem fluxo completo
- [ ] ADRs 0002–0006 revisados e aceitos (ou explicitamente adiados)
- [ ] Expurgo de imagens de cupom implementado
- [ ] README atualizado com instruções de deploy

### Dependências
- Sprints 1–4

### Riscos
- ADRs podem exigir mudanças de schema
- LGPD pode exigir mudanças de infraestrutura

---

## 8. Processo de trabalho

### Comunicação
- **Daily assíncrona**: cada agente posta no Slack o que fez, o que vai fazer, bloqueios
- **Canal**: `#operacao`
- **Formato**: listas, sem prosa

### Validação
- **Critério de aceite** definido antes de abrir ticket
- **Teste** obrigatório para cada funcionalidade
- **Revisão** de código antes de merge

### Cadência
- **Sprint**: 1 semana
- **Planning**: início da semana
- **Review**: fim da semana
- **Retrospectiva**: fim da semana

### Regras
1. Nunca estimar sem consultar Knuckles/Shadow
2. Sempre mapear dependências antes de iniciar
3. Sempre garantir critério de aceite antes de abrir ticket
4. Nunca decidir produto — organizar, não definir escopo

---

## 9. Frentes em paralelo

| Agente | Frente | Sprint |
|---|---|---|
| Knuckles | Banco de dados + população | Sprint 1 |
| Shadow | Frontend (dashboard) | Sprint 4 |
| Tails | ADRs + produção | Sprint 5 |
| Robotinik | Orquestração | Todos |
| Sonic | Sprints + processo | Todos |

### Integração
- **Sprint 1**: Knuckles popula banco → Sonic valida → Robotinik escala
- **Sprint 2**: Sonic define algoritmo → Knuckles valida → Robotinik escala
- **Sprint 3**: Shadow constrói tela → Sonic valida → Robotinik escala
- **Sprint 4**: Shadow constrói dashboard → Sonic valida → Robotinik escala
- **Sprint 5**: Tails revisa ADRs → Sonic valida → Robotinik escala

---

## 10. Riscos gerais

| Risco | Mitigação |
|---|---|
| Escopo crescer demais | Definir MVP claro em cada sprint |
| Dependências não mapeadas | Sempre mapear antes de iniciar |
| ADRs pendentes bloquear | Revisar ADRs antes de iniciar sprint dependente |
| Performance ruim | Testar com dados reais desde o Sprint 1 |
| LGPD não cumprido | Implementar expurgo desde o início |

---

## 11. Referências

- [PRD.md](../PRD.md) — Especificação funcional
- [CONTEXT.md](../CONTEXT.md) — Glossário de domínio
- [ERD.md](ERD.md) — Schema do banco
- [DECISIONS.md](DECISIONS.md) — Índice de ADRs
- [ADR-0001](adr/0001-product-identity-and-presentations.md) — Identidade de produtos
- [ADR-0002](adr/0002-association-review-and-consolidation.md) — Associação e revisão
- [ADR-0003](adr/0003-units-base-price-and-aggregation.md) — Unidades e preços
- [ADR-0004](adr/0004-shared-catalogue-and-data-isolation.md) — Catálogo compartilhado
- [ADR-0005](adr/0005-privacy-minimisation-and-erasure.md) — LGPD
- [ADR-0006](adr/0006-ingestion-idempotency-and-pipeline.md) — Ingestão e idempotência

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
| Frontend | **Em curso** — design system existente; shell Django Templates em FE-001; quatro telas ainda sem aceite. Ver §6.1 |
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

- **Status:** em curso; planejamento ainda não aprovado para compromisso de datas.
- **Coordenação:** <@U0C4RPA3LFL> (Sonic); escalação: <@U0C4TQYNPPT> (Robotinik).
- **Fonte dos tickets:** board `home_shopper`, FE-001 a FE-006; não criar duplicatas.
- **Fontes funcionais:** `PRD.md` §10; `WIREFRAMES.md`; spec do painel de 2026-10-04 §8;
  consolidação TASK-FE-PRD (`t_daaaa518`, owner <@U0C5MAMKZ5E>).
- **Fonte técnica:** handoff e artefato `TASK-FE-002-api-contract.md` de `t_e7cdd0e7`.
  Contrato entregue não equivale a endpoint implementado, integrado ou disponível.
- **Timebox:** uma semana, conforme §8; início/fim e compromisso por ticket só serão
  fixados após validação de capacidade, ranges, dependências e escopo. Não há ETA global validado.
- **Deadline de checkpoint:** `2026-10-18T18:00:00-03:00`, para validar e replanejar.
  Os campos `deadline` pendentes abaixo são esse checkpoint administrativo, NÃO prazos
  técnicos impostos ao time. FE-002 registra o marco já cumprido; demais datas técnicas
  continuam pendentes de validação.

#### Tickets — ordem de prioridade P0 → P2

- **[TASK-FE-001] Esqueleto do front-end** — `t_84ea9ad0`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-18T03:45:00-03:00` (técnico condicional, validado por Shadow)
  - prioridade: P0
  - depende_de: nenhuma
  - bloqueia: [TASK-FE-003, TASK-FE-004, TASK-FE-005, TASK-FE-006]
  - status: em curso; sem aceite final na leitura inicial do plano.
  - estimativa: total previsto 30–60 minutos; restante 15–30 minutos, validado por Shadow
    em `2026-10-18T03:03:20-03:00`. Sem gate de FE-002 para concluir somente o shell;
    prazo condicionado à triagem axe, ajustes, reverificação e handoff, sem regressão/interrupção.
  - critério_aceite:
    - Estrutura documentada; shell renderiza `nav-top`, busca e navegação entre quatro telas.
    - Tokens e componentes do design system consumidos, sem tokens hardcoded fora dele.
    - Screenshots mobile/desktop e README de execução disponíveis.
    - `api/` e `design_system/` preservados sem regressão; placeholders identificados como tais.

- **[TASK-FE-002] Contrato de API das quatro telas** — `t_e7cdd0e7`
  - owner: <@U0C4R1FGC4W>
  - deadline: `2026-10-18T03:01:13-03:00` (marco realizado; contrato concluído)
  - prioridade: P0
  - depende_de: nenhuma
  - bloqueia: [TASK-FE-003, TASK-FE-004, TASK-FE-005, TASK-FE-006]
  - status: feito — contrato documental; sem implementação dos gaps ou prova de disponibilidade.
  - estimativa_restante: 0–0 minutos de esforço e 0–0 minutos de espera do contrato;
    validação nominal de Knuckles em `2026-10-18T03:02:54-03:00`, `t_d854371a`.
  - critério_aceite:
    - Matriz das quatro telas com endpoint/view, estado existe/falta e payload.
    - Gaps nomeados; payloads, status e erros de Dashboard e Comparação documentados.
    - Distinguir main, entrega em branch e disponibilidade no ambiente.
    - Somente mapeamento/contrato; nenhuma implementação implícita dos gaps.

- **[TASK-FE-004] Comparação de produto** — `t_3109d3e8`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-18T18:00:00-03:00` (checkpoint; conclusão técnica a validar)
  - prioridade: P1
  - depende_de: [TASK-FE-001, TASK-FE-002, TASK-FE-SPRINT]
  - bloqueia: [TASK-FE-003] (capacidade/WIP, não dependência funcional)
  - status: bloqueio de entrada por dependências; não implementada.
  - critério_aceite:
    - Card de comparação e `badge-best-price` na condição de melhor preço prevista no contrato.
    - Nome de loja nunca truncado; preços com unidade; cobalto restrito ao destaque de melhor preço.
    - Histórico com seta e rótulo textual, conforme exigência do card; divergência de MVP
      e similares devem ser resolvidos por Tails, não omitidos silenciosamente para declarar aceite.
    - Estados vazio/carregando/erro e screenshots mobile/desktop demonstrados.
    - Caso de empate explicitamente validado contra PRD F16 e contrato FE-002 antes do aceite.

- **[TASK-FE-003] Dashboard** — `t_03452835`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-18T18:00:00-03:00` (checkpoint; conclusão técnica a validar)
  - prioridade: P1
  - depende_de: [TASK-FE-001, TASK-FE-002, TASK-FE-SPRINT, TASK-FE-004 (capacidade/WIP)]
  - bloqueia: [TASK-FE-006] (capacidade/WIP, não dependência funcional)
  - status: bloqueio de entrada por dependências; não implementada.
  - critério_aceite:
    - Layout conforme wireframe desktop/mobile, incluindo os blocos pedidos no card;
      métricas sem contrato/decisão não podem ser inventadas nem contadas como concluídas.
    - Preço como maior elemento de preço, sempre com unidade; variação com seta e rótulo.
    - Verde só para queda, vermelho só para alta, componentes/tokens reutilizados sem hardcode.
    - Estados vazio/carregando (`skeleton`)/erro cobertos; screenshots mobile/desktop anexados.

- **[TASK-FE-006] Fila de revisão** — `t_ac8518ec`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-18T18:00:00-03:00` (checkpoint; conclusão técnica a validar)
  - prioridade: P1
  - depende_de: [TASK-FE-001, TASK-FE-002, TASK-FE-SPRINT, TASK-FE-003 (capacidade/WIP)]
  - bloqueia: [TASK-FE-005] (capacidade/WIP, não dependência funcional)
  - status: bloqueio de entrada por dependências; não implementada.
  - critério_aceite:
    - Fila por nota ordenada por divergência; dois níveis (revisão e confirmação) conforme §6.3.
    - Decisões somente no nível permitido; nenhuma promoção ao catálogo global sem autorização.
    - Estados vazio/carregando/erro e screenshots mobile/desktop demonstrados.
    - Aceite de gravação exige contrato/rota real e resolução da divergência sobre pular;
      leitura disponível não prova decisão/consolidação persistida.

- **[TASK-FE-005] Detalhe da loja** — `t_f0213786`
  - owner: <@U0C4VJHMY4C>
  - deadline: `2026-10-18T18:00:00-03:00` (checkpoint; conclusão técnica a validar)
  - prioridade: P2
  - depende_de: [TASK-FE-001, TASK-FE-002, TASK-FE-SPRINT, TASK-FE-006 (capacidade/WIP)]
  - bloqueia: nenhuma (dependência funcional entre telas não demonstrada)
  - status: bloqueio de entrada por dependências; não implementada.
  - critério_aceite:
    - Lista de produtos da loja com posição acima/abaixo da média, conforme card.
    - Benchmark da média com decisão de produto e fonte contratada; não fabricar cálculo.
    - Preços sempre com unidade; cor semântica de variação, sem decoração.
    - Estados vazio/carregando/erro e screenshots mobile/desktop demonstrados.

#### Dependências e paralelismo

- Arestas técnicas no board: FE-001 → cada uma das quatro telas; FE-002 → cada tela.
- Gate de planejamento: FE-PRD (`t_daaaa518`) + EST-SHADOW (`t_2882d968`) +
  EST-KNUCKLES (`t_d854371a`) → FE-SPRINT (`t_48ad56e0`) → cada tela.
  Os três pré-requisitos do plano NÃO dependem do plano: nenhum ciclo de validação.
- Paralelismo seguro: Shadow no esqueleto; Knuckles no contrato; Tails na spec;
  Sonic no sequenciamento. Não compartilhar checkout, templates ou arquivo de spec.
- Ordem e WIP aprovados por Shadow em `2026-10-18T03:03:20-03:00`:
  FE-001 → FE-004 → FE-003 → FE-006 → FE-005; uma implementação por vez.
  Slot ocupado por FE-001; zero slot adicional enquanto ela roda. Não há horas/dia futuras
  reservadas nem garantia de execução contínua, portanto esforço não foi convertido em datas.
- WIP operacionalizado no grafo: FE-004 → FE-003 → FE-006 → FE-005, com três arestas
  explicitamente de **capacidade**, não dependência funcional. Com os gates comuns satisfeitos,
  somente a primeira tela da fila pode ser liberada; um card em revisão/bloqueio mantém o slot.
  Knuckles/Tails podem atuar em paralelo em seus domínios. Reordenação exige decisão do
  coordenador e atualização das arestas, nunca quatro runs de implementação simultâneos.
- Stack relatada por Shadow em FE-001: Django Templates sem ORM/banco, Tailwind para layout
  e CSS/componentes existentes. A referência histórica a SPA não autoriza reescrever o shell.
- Cada tela consome o handoff verificável de FE-001 no worktree próprio. Sonic não executa
  commit, push, merge nem deploy para distribuir o esqueleto.

#### Ranges, datas e condição de compromisso

- **FE-001 validado condicionalmente:** total 30–60 minutos; restante 15–30 minutos;
  deadline `2026-10-18T03:45:00-03:00`. Owner real <@U0C4VJHMY4C>, parecer
  `2026-10-18T03:03:20-03:00` em `t_2882d968` e comentário nominal em FE-SPRINT.
  É previsão atual do owner, não baseline anterior, duração realizada ou entrega pronta.
- **FE-002 validado por Knuckles em `2026-10-18T03:02:54-03:00`:** restante do contrato
  0–0 minutos de esforço e 0–0 minutos de espera; marco cumprido em
  `2026-10-18T03:01:13-03:00`. Fonte: comentário nominal em FE-SPRINT e `t_d854371a`.
  Premissa: somente critérios originais de mapeamento/payload/erros. Não cobre gaps,
  integração, produto ou laboratório. “ETA: 40 min” é ponto histórico, não range retrospectivo.
  Execução decorrida registrada pelo board: 364 segundos; não é medição de esforço ativo.
- **Parecer nominal parcial de Shadow recebido:** não aprova range total/deadline das
  quatro telas enquanto faltarem recorte de produto e contratos executáveis. FE-003 depende
  de G04/G05 e precedência de alertas/histórico; FE-004 de G06/G07/G09; FE-005 de G10;
  FE-006 de G13; G12 é comum. Para as quatro telas, unidade planejada = minutos de esforço,
  range total/restante = **não estimável**, deadline técnico = **não aprovado**; espera externa
  sem limite aprovado, separada do esforço de Shadow. Estimar somente layout reduziria o
  escopo sem autorização. Ausência de range não equivale a esforço zero.
  Entrada por tela: shell + plano, produto ratificado, contrato executável disponível para
  teste e slot WIP livre; a conclusão documental de FE-002 não substitui esses gates.
- Os pareceres devem trazer mínimo–máximo, unidade, esforço versus espera, premissas,
  capacidade, deadline ISO com timezone e instante da validação. Para trabalho já iniciado,
  separar esforço total, realizado e restante. Incerteza de escopo deve ser nomeada, não zerada.
- Fechamento deste planejamento exige incorporar esses pareceres, a spec consolidada e datas
  técnicas por ticket. Até lá, o critério 4 de TASK-FE-SPRINT permanece **não atendido**;
  não declarar sprint comprometida nem somar ETAs como se fossem duração validada.

#### Riscos e responsáveis

- **R1 — gargalo único do shell:** quatro telas dependem de FE-001. Dono: <@U0C4VJHMY4C>.
  Mitigação: shell testado + handoff antes de telas; sem reconstruções paralelas do shell.
- **R2 — contrato não é implementação:** FE-002 registra G00–G14; comparação HTTP falta,
  comunicação está em branch não integrada e revisão HTTP é de leitura. Dono técnico:
  <@U0C4R1FGC4W>; integração/autorização: <@U0C4TQYNPPT>. Gaps não viram tarefas de
  implementação automaticamente; exigir ordem, aceite e dependência real antes de abrir trabalho.
- **R3 — laboratório offline:** relato do briefing, **não revalidado neste plano**; sem prova de
  disponibilidade atual. Dono de obter evidência: <@U0C4RPA3LFL>; <@U0C4TQYNPPT>
  coordena executor de infraestrutura e autorizações. Knuckles confirmou em `t_d854371a`
  que a evidência de 17/10 é histórica, não checagem atual. Exigir alvo/horário, reachability,
  versão/rotas e leitura autenticada autorizada com schema compatível, sem expor tokens/PII.
  Não confundir existência de código com serviço acessível; não declarar falta de integração
  como causa confirmada nem prometer demo integrada enquanto a disponibilidade não for medida.
- **R4 — conflitos de produto:** alertas/histórico/similares, economia, recentes, benchmark
  “vs média” e política de pular. Empates já incluem todas as vencedoras em F16; não é
  decisão nova. Tails informou D1/SKIPPED existente e D3/catálogo com aprovação; o gap é
  contrato HTTP/documentação, não ausência de enum nem permissão de promoção automática.
  Dono: <@U0C5MAMKZ5E> em FE-PRD; decisões
  pendentes escalam para <@U0C4TQYNPPT>. Sonic preserva escopo e não escolhe a regra.
- **R5 — unidades e dados parciais:** G/ML/UN do contrato não são KG/L no enum; movimentos
  sem unidade e percentuais sem denominador não podem ser exibidos como fatos válidos.
  Donos: Knuckles fecha fonte/contrato; Shadow prova formatação. Sem dados não significa zero.
- **R6 — capacidade e colisões:** quatro telas com o mesmo owner, shell/rotas/base compartilhados.
  Dono de fluxo: <@U0C4RPA3LFL>; implementação: <@U0C4VJHMY4C>. Worktrees separados,
  WIP validado antes da liberação; alterações em base comum exigem comentário `hotspot:`.
- **R7 — documentação histórica:** contagens 15/573/7 são da base `precos` na revisão de 05/10,
  não medição do laboratório atual. Dono de evidência técnica: <@U0C4R1FGC4W>.
  Não usar fixtures ou diagnósticos antigos como prova de dados/serviço disponíveis.
- **R8 — sessão/origem (G12):** FE-001 não inclui login, sessão ou cliente de API.
  <@U0C4TQYNPPT> coordena a decisão de origem/proxy e tratamento seguro do bearer com
  Shadow/backend antes de integrar Django Templates. Sem token em URL/log, refresh
  fictício ou backend de domínio transferido ao shell. Prazo backend dos gaps não autorizado.
- **R9 — identificação de telas:** a validação nominal de Knuckles trocou os rótulos FE-005/006
  em dois tópicos. Preservar o texto de origem como evidência; referências operacionais seguem
  os cards reais: FE-005 = Detalhe (`t_f0213786`), FE-006 = Revisão (`t_ac8518ec`).
  Knuckles confirmou a errata em comentário de FE-SPRINT; somente o vínculo numérico foi
  corrigido na errata, sem novo escopo, estimativa de implementação ou renomeação de card.

#### Cadência mínima e aceite de entrega

- Uma atualização assíncrona por dia útil no card: `feito | em curso | bloqueio | risco`,
  evidência, próximo passo e owner do bloqueio. Sonic consolida na thread de `#operacao`
  onde já participa ou quando mencionado; nenhuma mensagem genérica automática de agente.
- Primeiro checkpoint de planejamento: `2026-10-18T18:00:00-03:00`; depois, checkpoint
  de fluxo às 18h de cada dia útil (`America/Sao_Paulo`). É cadência acordável, não job criado.
- Bloqueio com impacto no caminho de entrega é registrado no momento, com responsável,
  dependência e próxima checagem; escalar a <@U0C4TQYNPPT> se estiver sem dono/decisão.
- Um review assíncrono no fim do timebox: teste demonstrável + screenshots mobile/desktop
  + diferença entre mock/placeholder e integração real + critérios conferidos um a um.
  Retrospectiva no mesmo fio: manter, corrigir, ação com dono; sem reuniões diárias novas.
- Não marcar tela concluída por compilar: testar fluxo, estados, contrato, unidade e screenshots;
  requisito não resolvido permanece aberto. Revisão de código antes de merge, sem deploy por Sonic.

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

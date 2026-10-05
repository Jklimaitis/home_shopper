---
title: Parecer técnico — PRD.md v2.0
project: home_shopper
status: parecer — não autoriza implementação, migração, alteração de schema, alteração de ADR nem commit
author: Knuckles (backend / arquitetura / dados)
created: 2026-10-05
task: TASK-PRD-VAL-001
veredito: "§13.1 ratificar · §13.2 ratificar com condição · 3 lacunas novas · 4 contradições a resolver"
---

# Parecer técnico — `PRD.md` v2.0

**Escopo.** Arquitetura, schema e dados. Verifica as seções que decidem arquitetura (§3, §4, §5,
§6.1–§6.4, §11, §12, §13) contra o schema real e contra as ADRs 0001–0006. Não julga interface,
tokens nem telas — isso é o parecer de UX (`docs/reviews/2026-10-05-prd-v2-ux-validation.md`).

**Objeto.** A frase "Validação pendente: Knuckles (técnico)" (`PRD.md` linha 6). Este documento é a
metade técnica dessa frase.

**Método.** Leitura direta de `PRD.md`, `docs/adr/0001`–`0006`, `db/001_schema.sql`–`004_indexes_views.sql`,
`docs/ERD.md`, `docs/SPRINTS.md`, `docs/DECISIONS.md`, `README.md`, `.github/workflows/ci.yml`,
`tests/smoke_test.sql`. Contagens conferidas por consulta ao banco vivo no container `preco-pg`
(`postgres:16-alpine`, banco `precos`) — não por inferência do documento.

**Hashes e estado (verificados nesta rodada, 2026-10-05T01:45-03:00).**

| Arquivo | sha256 / estado |
|---|---|
| `PRD.md` | `3b64c8f77511acaa2fa46f8f7b433422d14b5a8e635ad2b5252bef24adce63fe` — confere com o card |
| `docs/SPRINTS.md` | `f46d2b02…` — **modificado no working tree, não commitado** (revisão 2026-10-05 do Sonic) |
| `docker-compose.yml` | **passou a existir** no working tree, não commitado |
| `db/*.sql` | sem alteração no working tree |

> **Hotspot.** `PRD.md`, `SPRINTS.md` e `docker-compose.yml` estão sendo editados em paralelo por
> outros agentes (todos não commitados). Este parecer é um retrato de 2026-10-05T01:45; onde o
> working tree já corrigiu um item do PRD, o item está anotado como **já endereçado (uncommitted)**.

**Contagens do banco vivo (evidência, não documento).**

| Métrica | Valor real | PRD v2.0 diz |
|---|---|---|
| `purchase_notes` | **15** | 15 (§1.4.4, herdado de Robotinik) |
| `line_items` | **573** | 573 só citando a spec; §1.4.4 fala em 467 |
| `stores` / CNPJs distintos | **7 / 7** | 5 emissores (§1.4.4) |
| `purchase_notes.access_key IS NOT NULL` | **13** | 13 ✓ |
| `products` / `presentations` | 384 / 393 | não citado |
| `price_refs` / `categories` | 0 / 0 | §1.4.3 "price_refs vazia" ✓ |
| `staging_receipts` / `staging_lines` | **0 / 0** | — |
| Tabelas / views / indexes / enums | **14 / 5 / 48 / 4** | 14/5/48/4 ✓ |
| Triggers | **14** por `information_schema.triggers` · **7** por `pg_trigger` | 14 ✓ conforme a convenção da CI |

---

## 1. Resumo executivo — as duas posições que o card pede

| Seção | Objeto | Posição explícita |
|---|---|---|
| **§13.1** | Stack da aplicação: FastAPI | **RATIFICAR** FastAPI, com 3 condições de implementação (abaixo). |
| **§13.2** | Fila: Celery + Redis + Beat | **RATIFICAR a tecnologia**; a **política de retry permanece EM ABERTO** — ratificar o broker não ratifica o comportamento. |

Nenhuma das duas posições foi tomada por omissão: §13.1 não tinha ADR nem aval, §13.2 a ADR-0006
deixou a tecnologia explicitamente aberta. As duas passam a estar decididas por este parecer, e as
condições abaixo são requisitos, não sugestões.

---

## 2. §13.1 Stack da aplicação — RATIFICAR FastAPI

**O que o PRD afirma.** FastAPI (Python) como framework da API; assíncrono; Pydantic para contrato;
marcado `PROPOSTA` porque só aparece em `README.md` (linha 132) e `docs/SPRINTS.md`, nunca em ADR nem
no PRD v1.0.

**Concordo.** Ratifico. O projeto é **schema-first**: a fonte de verdade do modelo é `db/*.sql`,
aplicado em ordem por um loader, com 48 indexes, 7 triggers e constraints nomeadas — não há apps
Django, ORM, nem migrations. Nesse desenho, o peso do Django (ORM-autoridade, `makemigrations`) cria
**duas fontes de verdade** para o schema, que é exatamente o que o `docker-compose.yml` recém-criado
se recusa a fazer (não monta `db/` em `docker-entrypoint-initdb.d` para não ter duas aplicações).
FastAPI + Pydantic + driver/SQL Core sobre esse schema é o encaixe honesto: o upload é
naturalmente assíncrono e delegado a worker, e o contrato de entrada ganha validação de tipo.

**Condições de implementação (não opcionais, senão a ratificação não se sustenta):**

1. **`db/*.sql` continua sendo a única fonte do schema.** Nenhuma ferramenta de migração com
   autogenerate assume autoridade. O schema é aplicado pelo loader em ordem; migrações futuras são
   arquivos numerados novos, não um estado paralelo.
2. **O filtro por `user_id` tem um único caminho de acesso.** §13.4 e a ADR-0004 registram que o
   isolamento é disciplina, não restrição de banco. Em FastAPI, isso vira uma *dependency* de sessão
   que injeta o `user_id` e não um parâmetro que cada rota lembra de passar. Sem isso, a única
   mitigação é teste, e teste novo que ninguém escreve não protege nada.
3. **Sem ORM de escrita.** Leitura pode usar SQL Core; escrita em `line_items`/`purchase_notes`
   (onde os triggers de `base_price`, checksum e auditoria mandam) sai por SQL explícito. O trigger
   `tr_line_items_base_price` recusa linha sem apresentação (`ERRCODE 23514`) — a aplicação precisa
   tratar essa recusa como estado de negócio, não como 500.

**Trade-off assumido por mim.** Sem as baterias do Django, eu passo a ser dono de sessão,
autenticação, migração e admin. Isso é custo real e é meu, não do Tails. Aceito porque o schema já é
o produto nesta fase (§13.3 diz exatamente isso).

**Discordo de uma coisa só:** o PRD cita a stack como pendente "do aval do Knuckles" em três lugares
(§3.1, §5, §13.1) como se a pendência fosse um documento. Com esta ratificação, o próximo passo é
registrar a decisão onde ela é durável (ADR própria ou status no PRD). Uma stack ratificada só em
parecer de agente volta a ficar órfã na próxima reconstrução de PRD.

---

## 3. §13.2 Processamento assíncrono e fila — RATIFICAR Celery + Redis, com o retry EM ABERTO

**O que o PRD afirma.** Celery + Redis como broker, Celery Beat para o job de agregação; a ADR-0006
§"O que este documento não decide" deixa a tecnologia em aberto e a política de retry indefinida.

**Concordo com a tecnologia.** Ratifico Celery + Redis + Beat para o MVP. Justificativa técnica, não
de gosto: como a **idempotência é garantida no banco** — `uq_staging_receipts_source` (camada 1) e
`uq_purchase_notes_access_key` (camada 2), ambas já existentes e conferidas — o sistema tolera
entrega *at-least-once*. É isso que torna aceitável o dead-letter mais fraco do Redis-as-broker que
o próprio PRD cita como trade-off. Trocar por RabbitMQ, arq ou Dramatiq hoje seria movimento lateral
sem ganho proporcional ao volume. O Beat cobre o job de agregação porque agregação é decisão de
negócio periódica, não reação a evento (ADR-0003 §5).

**Condições de implementação:**

1. **Broker e result backend são configuração, não literal.** URL de broker/backend por variável de
   ambiente (`REDIS_URL`). A ADR-0006 quer a tecnologia trocável sem tocar schema; isso só é verdade
   se a escolha não estiver cravada no código.
2. **O worker é o único escritor da camada de staging no ciclo do job.** A rota devolve `202` e não
   toca em `staging_lines`. Isso é a regra "upload concluído ≠ nota aprovada" virando invariante de
   processo.
3. **O contrato do job de agregação está incompleto e não pode ser implementado como está.** Ver
   achado **A-1**: `min_30d`, `max_30d` e `var_pct_30d` não têm produtor em lugar nenhum. Ratificar
   o Beat sem fechar esse contrato entregaria uma task que roda de hora em hora e não preenche
   metade das colunas de `price_refs`.

**O que permanece EM ABERTO (não ratificado por este parecer):** a **política de retry** — número de
tentativas, backoff, quando desistir e notificar (ADR-0006 §"não decide"). Ratificar o broker não diz
nada sobre retry. Isso é trabalho antes de o Sprint 1 fechar, e é decisão minha com o Tails — não
pode ser resolvido por omissão nem por default do Celery.

---

## 4. Verificação por seção (§13.3 – §13.12)

Legenda: **C** = concorda · **D** = discorda · **FE** = falta evidência / aberto.

| Seção | Veredito | Base |
|---|---|---|
| §13.3 Banco PostgreSQL 16 | **C** | Container vivo é `postgres:16-alpine`; `pgcrypto` e `pg_trgm` criados em `db/001`. NUMERIC exato, enum nativo, triggers, constraints nomeadas — tudo conferido em `pg_constraint` (22 `c`, 21 `f`, 14 `p`, 10 `u`). |
| §13.4 Isolamento de compra | **C** | `products/stores/categories/presentations` sem `user_id`; 5 tabelas de negócio com `user_id NOT NULL`; `audit_log`/`data_erasure_requests` com `user_id` sem FK. Conferido no banco. A ressalva "disciplina, não restrição" é correta e continua o risco nº 1. |
| §13.5 Unidade-base e `base_price` | **C** | Enum `base_unit` = exatamente `UN, G, ML` (verificado); `KG`/`L` ausentes. Trigger `tr_line_items_base_price` deriva e recusa linha sem apresentação. **Nota de precisão:** o PRD/ADR-0003 citam "`ck_base_unit`" — não existe constraint com esse nome no banco; quem restringe é o **tipo enum**. É asserção de teste (R5), não constraint. Inofensivo, mas não é um `ck_`. |
| §13.6 Agregação de preços | **C com lacuna** | `v_price_aggregation` faz `sum(base_price*quantity)/nullif(sum(quantity),0)` — ponderada, correta. A lacuna "min_30d/max_30d sem mínimo de amostras" é real **e maior do que o PRD diz**: além de não ter mínimo de amostras, não tem *produtor*. Ver **A-1**. |
| §13.7 Estados de revisão | **FE** | "Nunca revisada" e "revisada sem correspondência" colapsam em `product_id IS NULL, match_source='NONE'`; "adiada" não é representável; `discarded` não serve (o trigger `compute_receipt_divergence` a exclui da soma). Diagnóstico correto; nenhuma das 3 saídas escolhida. **É bloqueio de fato para a tela de revisão** (Sprint 3). Concordo que segue aberto. |
| §13.8 Consolidação parcial | **D parcial** | A *política* está certa; o **mecanismo no schema não a sustenta**. Ver **A-2**: não há marcador ligando `staging_lines` consolidada a `line_items`, e `purchase_notes.staging_receipt_id` não tem UNIQUE. |
| §13.9 Escrita no catálogo global | **FE / bloqueio** | Sem autorização definida (ADR-0002 §"Pontos pendentes", ADR-0004 §"O que não decide"). Bloqueia a promoção a associação reutilizável. Concordo que está aberto. Ver contradição **C-2**. |
| §13.10 Imagem de cupom no disco | **C** | `staging_receipts.file_path TEXT`, nenhum `BYTEA` no schema. O trade-off ("o banco não sabe que o arquivo existe") é honesto. |
| §13.11 Dados pessoais e guard | **C** | `scripts/guard_dados_sensiveis.py` executa limpo hoje: `guard: OK — 41 arquivo(s) verificado(s)`. Roda em pre-commit e na CI (`ci.yml` job `guard`). CNPJ liberado, chave e CPF bloqueados — alinhado à ADR-0005 §5. |
| §13.12 Lacunas | **C, com 2 itens já resolvidos no working tree** | Itens 1 e 2 (contagem divergente, `docker-compose.yml` ausente) **já estão endereçados** no working tree não commitado: SPRINTS.md revisado para 15/573/7 e `docker-compose.yml` criado. O PRD os lista como abertos porque o PRD não foi atualizado. |

Seções estruturais fora de §13, conferidas por completude:

- **§4.1 Modelo de dados** — **C**: o ER bate com o banco (14 tabelas, 5 views, 48 indexes, 4 enums).
  O número "14 triggers" é reproduzível por `information_schema.triggers` (expande cada evento:
  `AFTER INSERT OR UPDATE OR DELETE` conta 3). Por `pg_trigger` são **7**. Não é erro — é convenção de
  contagem; vale registrar qual é a oficial para não virar "documento mente" em auditoria futura.
- **§7 Fluxos** — **C**: batem com o pipeline da ADR-0006.
- **§8 (IA) e §9 (billing)** — **C**: "não se aplica" é correto; não há LLM, embeddings nem cobrança no
  código. Registrar o vazio explicitamente (§3.0, §8, §9) é melhor que omitir.
- **§11 API** — **C quanto à forma**; contrato é meu (§13.1) e será fechado com o PRD como proposta. O
  ponto não-negociável de §11.4 (toda rota de revisão filtra `user_id`) está correto e é a condição 2 de §13.1.
- **§12 Roadmap** — **C na dependência, D num critério**: o Sprint 4 pede "Índice em
  `price_refs (product_id, store_id, ref_date)`" — **esse índice já existe** (`idx_price_refs_lookup`
  sobre `(user_id, product_id, store_id, ref_date DESC)`, e `idx_price_refs_user_product`). Critério
  já satisfeito não deveria estar numa checklist de sprint.

---

## 5. Contradições entre PRD v2.0 e as ADRs 0001–0006

| # | Contradição | Onde | Gravidade |
|---|---|---|---|
| **C-1** | PRD §6.2.4 passo 4 e §6.2.3 tratam "a decisão é registrada e **pode virar associação reutilizável**" como fluxo vigente; ADR-0002 §"Pontos pendentes" e ADR-0004 §"O que não decide" dizem que essa promoção **não está autorizada**. O PRD §6.2.5 e §12 trazem o aviso (`§13.9`), mas o fluxo numerado e o SPRINTS Sprint-3 entregável 4 ("Associações confirmadas viram apresentações reutilizáveis") afirmam o contrário do aviso. | §6.2.3, §6.2.4, §6.2.5, §12 × ADR-0002/0004 | alta — implementar o Sprint 3 "como escrito" escreve no catálogo global sem autorização |
| **C-2** | PRD §6.4 (`F11`, `F12`) e §13.8 tomam a **ADR-0002 (proposta)** como regra operativa ("Fonte: ADR-0002 §Consolidação parcial recomendada"). A ADR-0002 declara-se `proposed` e "permanece proposta até a revisão". Tratar proposta como norma é decisão por omissão. | §6.4, §13.8 × ADR-0002 status | média — a política é boa, mas implementar antes da aceitação é ratificar por trás |
| **C-3** | `synonyms.scope`: PRD §4.2 e Anexo C.2 dizem "**Padrão é local**"; o schema define `scope NULL = global` (`db/001` comentário + `uk_synonyms_term_scope NULLS NOT DISTINCT`). O valor default do banco é o oposto do default declarado no PRD. | §4.2, Anexo C.2 × `db/001_schema.sql` | média — dois "defaults" incompatíveis para o mesmo campo; gera sinônimo global sem intenção |
| **C-4** | PRD §13.5 afirma "trigger **recusa** linha sem apresentação resolvida"; verdadeiro para `line_items`. Mas em `staging_lines` a FK composta `(presentation_id, product_id)` é `ON DELETE SET NULL` — *staging* aceita `presentation_id` nulo por desenho (é onde o matcher erra). O PRD não distingue as duas camadas, e lido ao pé da letra sugere uma garantia que só existe na camada confiável. | §13.5, §4.6 × `db/002` | baixa — risco de leitura errada, não de bug |

Fora esses quatro, as demais citações PRD→ADR conferem: §13.4↔ADR-0004 §1, §13.5↔ADR-0003 §1–§3,
§13.6↔ADR-0003 §5, §13.10↔ADR-0004 §4 / ADR-0005 §2, §13.11↔ADR-0005 §1 e §5, §6.2.1 r.1–8↔ADR-0001.

---

## 6. Achados novos — lacunas que o PRD §13.12 não lista

**A-1 — `price_refs.min_30d` / `max_30d` / `var_pct_30d` não têm produtor. (falta evidência)**
As três colunas existem (`db/002`) e são lidas por `v_current_prices` (`db/004`), mas **nada as
calcula**: `v_price_aggregation` produz `weighted_price`, `price_min`, `price_max` e `purchase_count`,
e agrupa por `purchase_date` — não há window function de 30 dias, não há trigger, não há view. O
comentário do schema diz que a alimentação é `INSERT ... SELECT FROM v_price_aggregation ON CONFLICT
DO UPDATE`, que também não preenche as três colunas. Resultado: `v_current_prices` devolve
`min_30d/max_30d/var_pct_30d` sempre `NULL`, e o painel (F15–F17, spec 2026-10-04 §4.2) exibe
variação e "melhor preço" sobre campos vazios. Isto não é só o "mínimo de amostras" que §13.12 nº3
aponta — é a ausência do cálculo. Deve virar lacuna própria e contrato explícito do job de agregação.

**A-2 — consolidação parcial não tem marcador no schema. (falta evidência)**
`F11`/`F12` e ADR-0006 §4 exigem: pendentes ficam em `staging_lines`, resolvidos entram na **mesma**
`purchase_notes`, sem duplicar cabeçalho nem recontar o total. O schema não sustenta isso hoje:
(a) `staging_lines` **não tem** coluna ligando a linha ao `line_items` gerado nem flag de
"consolidada" — `reviewed`/`discarded`/`match_source` não distinguem "aprovada e ainda em staging" de
"aprovada e já consolidada", então o Sprints 3 ("incluir os restantes depois") não sabe o que falta;
(b) `purchase_notes.staging_receipt_id` **não tem índice único** — confirmado: só `pk`, `idx_*_user_date`,
`idx_*_store_date` e `uq_purchase_notes_access_key`. A camada 2 de idempotência (`uq_purchase_notes_access_key`)
só protege as **13 de 15** notas que têm `access_key`; as 2 sem chave não têm barreira de banco contra
uma segunda consolidação do mesmo staging. Precisa de decisão de schema (coluna de vínculo e/ou
`UNIQUE` parcial em `staging_receipt_id`) antes do Sprint 3 — e isso é migração, ou seja, **não
autorizado por este parecer**.

**A-3 — a spec do painel (2026-10-04) é internamente inconsistente.** §1.1 diz "573 linhas de 15
notas"; §6.3 e §9 itens 13 dizem "480 itens e 6 lojas". O banco diz 573 linhas e 7 cadastros de loja.
O PRD §1.4.4 cita só a metade que lhe convém. Ao alinhar contagens, o alvo é o banco (15/573/7).

**A-4 — os itens 1 e 2 de §13.12 estão resolvidos no working tree, não no PRD.** SPRINTS.md já lê
15/573/7 e `docker-compose.yml` já existe (ambos uncommitted). O PRD v2.0 continua descrevendo os dois
como abertos. Não é erro do PRD no momento em que foi escrito — é defasagem; a rodada de validação
precisa reconciliar, não reabrir.

---

## 7. Condições para o PRD v2.0 avançar

Ratifico §13.1 e §13.2. O documento **não está pronto para virar norma de implementação** enquanto
estes pontos não forem fechados — cada um é uma decisão explícita, nenhuma pode ser herdada por
omissão:

1. **Registrar a ratificação da stack** em local durável (ADR ou status no PRD), não só neste parecer.
2. **Fechar a política de retry** (§13.2) antes do Sprint 1.
3. **Escrever o contrato do job de agregação**, incluindo quem produz `min_30d/max_30d/var_pct_30d`
   (**A-1**) e a janela de defasagem que a ADR-0003 deixa aberta.
4. **Decidir o schema da consolidação parcial** (**A-2**): vínculo `staging_lines`↔`line_items` e
   unicidade de `staging_receipt_id`. Migração — fora do escopo deste parecer.
5. **Resolver C-1 e C-2**: alinhar §6.2.4/§6.2.5/§6.4 e o Sprint 3 ao estado real das ADRs 0002/0004,
   ou aceitar as ADRs primeiro.
6. **Resolver C-3** (`synonyms.scope` default: local declarado × global no banco).
7. **Reconciliar as contagens** para 15 notas / 573 linhas / 7 cadastros de loja em PRD, SPRINTS e
   spec do painel (**A-3**, **A-4**).

---

## 8. O que este parecer não faz

Não autoriza commit, push, migração, alteração de schema, alteração de ADR nem execução de loader.
Não ratifica ADR-0002/0003/0004/0005/0006 — continuei tratando 0003 como registro retroativo a
revisar e 0002/0004/0005/0006 como proposta. Não fecha o contrato da API (§11) além do que §13.1
declara. Não decide §13.7 nem §13.9 — ambos permanecem bloqueios abertos, agora nomeados aqui além
de no PRD.

*Documento produzido por Knuckles em 2026-10-05. Parecer técnico sobre `PRD.md` v2.0; nenhuma linha
autoriza implementação.*

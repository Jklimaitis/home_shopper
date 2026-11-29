---
title: Correção de apresentação no catálogo — solicitação ADJUSTMENT e aplicação após aprovação
project: home_shopper
status: proposed
implementation_status: blocked_on_go
created: 2026-10-29
card: t_4491cdf2
base_lida: main @ 1bc19d2 (8709bc1 + 3 commits de frontend/guard)
---

# Especificação: correção de apresentação por `ADJUSTMENT` + aplicação após aprovação

## Estado do documento

Especificação, **não autorização**. Nada aqui foi implementado: sem código, sem
migração, sem rota, sem tocar `api/`, `services/`, `db/`, `frontend/`. A
implementação exige **go do Jonas** em card próprio.

Este documento fecha as sete perguntas de `t_4491cdf2` com **resposta**, não com
pergunta devolvida. O único ponto que volta ao Jonas é o **go** (§9); nenhuma
decisão de produto desta spec fica em aberto por falta de dono.

Base lida nesta rodada: `main` @ `1bc19d2` — que é `8709bc1` (a base do card)
mais três commits de frontend e um do guard. Nenhuma linha citada abaixo veio de
resumo de card: todas foram conferidas na fonte nesta rodada (§2).

---

## 1. Problema e recorte

Uma nota fica presa em `IN_REVIEW` com `pending_lines = 0`, `complete = false` e
uma linha `CONFIRMED` que `line_eligibility` recusa porque **a apresentação no
catálogo** não tem unidade reconhecida ou não tem fator positivo. A decisão da
linha está certa; o dado de catálogo está incompleto.

`t_58f911cf` decidiu: **(B) corrigir a apresentação por rota administrativa com
aprovação é o único caminho**; reabrir a linha foi rejeitado. A D3 já ratificou o
instrumento (`ADJUSTMENT` com `target_id`, aprovação com revisor e motivo), mas
ele **não existe em código**.

Cobertura desta spec: **abrir a solicitação a partir da linha inelegível** e
**aplicar o `payload` aprovado ao catálogo**. Nada além disso.

---

## 2. Estado do código medido nesta rodada

Conferido por leitura de arquivo em `1bc19d2`, não por relato.

| # | Fato | Onde |
|---|---|---|
| 1 | A inelegibilidade de catálogo é exatamente `sale_unit_recognized IS NULL` ou `factor_base <= 0` (além de "apresentação não encontrada") | `services/consolidation.py:232-242` (`_ELIGIBILITY_SQL`), `:271-276` |
| 2 | Motivos verbatim expostos pela mesma função | `services/consolidation.py:273-274` ("unidade de venda não reconhecida na apresentação"), `:275-276` ("fator de conversão não positivo"), `:271-272` ("apresentação não encontrada para o produto") |
| 3 | `ineligible_lines[]` **não existe na `main`** — vem de `t_847e0473` (em execução, worktree `.worktrees/t_847e0473/services/consolidation.py:590-597`) | `grep -rn ineligible services api` na `main` → 0 ocorrências |
| 4 | `complete` da leitura = cobertura: `note_id is not None and pending == 0 and confirmed == consolidated` | `services/consolidation.py:412` |
| 5 | `complete`/`DONE` da escrita ainda são `undecided == 0` | `services/consolidation.py:616`, `:630` |
| 6 | A elegibilidade é recalculada **dentro** da transação da consolidação | `services/consolidation.py:485-487` |
| 7 | Sem linha elegível: nada é escrito e a rota responde 409 "Nenhuma linha aprovada para consolidar" | `services/consolidation.py:488-506`; `api/main.py:1192-1204` |
| 8 | Linha `CONFIRMED` já gravada não duplica (`ON CONFLICT (note_id, line_no)`) | `services/consolidation.py:582-592` |
| 9 | Decidir linha só é permitido com recibo em `PENDING`/`IN_REVIEW`; linha já decidida → 409 | `api/main.py:1046`, `:1077-1081`, `:1093-1097` |
| 10 | A única escrita de catálogo na API é `/products` (POST/PUT/DELETE), todas sob `require_catalog_admin` | `api/main.py:148`, `:179`, `:221` |
| 11 | Não existe rota de apresentação nem de `catalog_write_requests` | lista de rotas de `api/main.py` (nenhuma ocorrência de `presentations` ou `catalog`) |
| 12 | **Nenhum código lê `status='APPROVED'`** — aprovar hoje não altera o catálogo | `grep -rn "APPROVED" --include=*.py services api scripts` → **0** |
| 13 | O único produtor de solicitação é o `NO_MATCH`, com `kind` fixo em `PRODUCT` | `services/catalog_requests.py:37`, `:46-131` |
| 14 | Payload do produtor existente: `name`, `sale_unit`, `staging_line_id`, `staging_receipt_id`, `store_name`; idempotência por índice único parcial | `services/catalog_requests.py:106-112`, `:123-125`; `db/022_catalog_request_line_idempotency.sql:58-60` |
| 15 | Tabela `catalog_write_requests` com 4 kinds, `ADJUSTMENT` exigindo `target_id`, decisão exigindo revisor+data, `payload` sem PII | `db/009_catalog_write_requests.sql:51`, `:83`, `:106-113`, `:138-143`, `:171` |
| 16 | `CATALOG_ADMIN_USER_IDS` → `CATALOG_ADMIN_IDS`; `require_catalog_admin` responde 403 opaco | `api/auth.py:29-39`, `:147-151` |
| 17 | Vocabulário fechado de unidade reconhecida (12 valores) | `db/005_presentations_form_model.sql:58-59` |
| 18 | `presentations` **não tem coluna de descrição** — `description_raw`/`description_norm`/`sale_unit`/`store_id` foram movidos para `presentation_sources` | `db/005_presentations_form_model.sql:255-265`, tabela em `:64-104` |
| 19 | Unicidade da forma: `(product_id, sale_unit_recognized, content_kind, content_quantity, content_unit, container_type, multipack_quantity)` | `db/005_presentations_form_model.sql:276-278` |
| 20 | Acoplamento de conteúdo: `content_quantity` não nula **se e somente se** `content_kind='FIXED'`; multipack > 1 | `db/005_presentations_form_model.sql:280-285` |
| 21 | `factor_base` NOT NULL e `> 0` na base | `db/001_schema.sql:209`, `:245` |
| 22 | Trigger de auditoria da apresentação já existe e cobre os campos corrigíveis | `db/005_presentations_form_model.sql:321-343` (lista em `:323-331`) |
| 23 | `audit_log` aceita INSERT do próprio ator (`user_id = app.current_user_id()`) | `db/020_rls_hardening.sql:251-254` |
| 24 | `presentations`, `presentation_sources` e `catalog_write_requests` **não têm RLS** (catálogo global) | `db/020_rls_hardening.sql:14-22` |
| 25 | A conexão carrega o ator em `app.user_id` | `api/database.py:47-49` |
| 26 | `base_price` histórico só é recalculado em escrita de `line_items` — corrigir `factor_base` **não** reescreve histórico | `db/003_triggers.sql:125-127`; `db/005_presentations_form_model.sql:207-210` |
| 27 | Tela 4 já tem CTA e texto de completude, ambos derivados do resumo do servidor | `frontend/shell/review_queue.py:361-364`, `:382`, `:392-398` |
| 28 | `v_review_queue` só lista recibo `PENDING`/`IN_REVIEW` | `db/004_indexes_views.sql:189`, `:213` |

Três consequências diretas que este levantamento impõe ao desenho:

- **A "descrição" citada no card não é campo da apresentação.** Desde `db/005`
  ela vive em `presentation_sources`, por loja. Corrigir a forma e corrigir o
  texto da loja são operações diferentes (§3.1).
- **Aprovar não aplica nada hoje** (linha 12). O consumidor é o coração desta
  spec, não um detalhe.
- **`ineligible_lines` ainda não está na `main`** (linha 3). A Tela 4 de §6
  depende de `t_847e0473`; esta spec não altera o formato que está em voo, só
  acrescenta.

---

## 3. As sete respostas

### 3.1 Payload de `ADJUSTMENT` de apresentação

**Corrigíveis por esta rota (7 campos, todos de `presentations`):**

| Campo | Tipo | Regra de domínio na aplicação |
|---|---|---|
| `sale_unit_recognized` | enum `sale_unit_recognized` | pertence aos 12 valores (`db/005:58-59`); `null` é valor legítimo (volta para revisão) |
| `factor_base` | número > 0 | `ck_presentations_factor` (`db/001:245`) |
| `content_kind` | enum `content_kind` | `FIXED`/`VARIABLE`/`UNKNOWN` (`db/005:47`) |
| `content_quantity` | número ou `null` | não nula ⟺ `content_kind='FIXED'` (`db/005:280-282`) |
| `content_unit` | enum `base_unit` ou `null` | idem acima |
| `container_type` | enum `container_type` ou `null` | `cx`/`pc`/`pct`/`sc`/`lt`/`un` (`db/005:50`) |
| `multipack_quantity` | inteiro ou `null` | `> 1` quando presente (`db/005:284-285`) |

**Não corrigíveis por esta rota, e por quê:**

- `presentations.product_id` — trocar o produto da apresentação é trocar a
  **identidade** do item comprado. Não é correção de apresentação; exigiria
  re-decidir a linha (rejeitado em `t_58f911cf` §2) e mexer em `line_items`
  históricos. Fora.
- `presentations.id` e `created_at` — imutáveis por definição.
- `presentation_sources.*` (`description_raw`, `description_search`, `sale_unit`,
  `store_id`) — **não são a forma**, são o mapeamento por loja (`db/005:62-104`),
  com unicidade `(store_id, match_key)` (`:93-94`) e `match_key` gerado. Corrigir
  o texto de uma loja é outra operação, com outra chave de conflito; misturá-la
  aqui faria um `ADJUSTMENT` de forma poder falhar por colisão de texto de loja.
  Fora desta rota (§7).
- `products.*` (nome, categoria) — nível acima da apresentação. Fora.
- `presentation_identifiers.gtin` — identidade global, não forma. Fora.

**Forma JSONB.** `payload` carrega **só o que vai virar catálogo** (é o que a
`CHECK` de PII protege, `db/009:138-143`) mais a evidência da linha:

```json
{
  "changes": {
    "sale_unit_recognized": { "from": null, "to": "KG" },
    "factor_base":           { "from": 1,    "to": 1000 }
  },
  "evidence": {
    "staging_line_id": "…",
    "staging_receipt_id": "…",
    "store_id": "…",
    "sale_unit_raw": "KG",
    "line_sale_unit": "KG",
    "eligibility_reason": "unidade de venda não reconhecida na apresentação"
  }
}
```

Regras do payload:

1. `changes` obrigatório, com **≥ 1** campo dos sete acima. Campo fora da lista
   → 422 (não é "ignorado em silêncio": payload parcial aplicado pela metade é
   pior que payload recusado).
2. Cada entrada exige **`from` e `to`**. `from` é o **valor observado na
   abertura** — é o guarda de concorrência de §3.3. Ausência de qualquer um dos
   dois → 422.
3. `from != to`. Correção que não muda nada → 422.
4. Números como número JSON (`1000`), não como texto.
5. `evidence` é **preenchida pelo servidor**, nunca aceita do cliente. Ela não
   é aplicada ao catálogo; existe para o aprovador decidir.
6. `description_raw` do recibo **não entra** no payload: é texto livre vindo do
   documento fiscal, e o `payload` é o que se publica no catálogo compartilhado
   (`db/009:119-143`) e está sob a `CHECK` de PII. A descrição fica onde está,
   referenciada por `staging_line_id` (minimização, ADR-0005).
7. O motivo humano da solicitação vai em `justification` (coluna própria,
   `db/009:67`), montado pelo servidor como no produtor existente
   (`services/catalog_requests.py:113-116`): motivo + linha + recibo + loja.
   Não é coberto pela `CHECK` de PII do `payload`, então não se copia texto
   livre de terceiro para ele.

`target_id` é obrigatório e igual a `presentations.id` — exigência que o banco já
impõe para `ADJUSTMENT` (`db/009:112-113`).

### 3.2 Quem abre

**O dono da nota, a partir da linha inelegível.** A rota é ancorada na linha, não
no catálogo:

```
POST /staging/receipts/{receipt_id}/lines/{line_id}/presentation-adjustment
```

Por quê não "só o administrador": o caso medido é o dono da nota parado sem
saída. Exigir que ele peça a outra pessoa transforma um bloqueio de produto em
bloqueio operacional — e hoje o administrador é o próprio Jonas (PRD §9: o
usuário do produto é o autor; não é SaaS, `PRD.md:1161`), então "só o
administrador" seria o mesmo usuário por outro caminho.

Por quê não aceitar `presentation_id` no corpo: o alvo é **derivado** da linha
(`staging_lines.presentation_id`, `db/002_schema.sql:86`). Deixar o cliente
nomear o alvo permitiria pedir correção de uma apresentação de outro produto; o
vínculo coerente já é garantido pela FK composta `(presentation_id, product_id)`
(`db/002_schema.sql:100-104`).

**Evidência que a solicitação carrega** (toda derivada no servidor):

| Campo | Origem | Por que |
|---|---|---|
| `staging_line_id`, `staging_receipt_id` | a própria linha | proveniência do pedido |
| `store_id` | recibo | a unidade reconhecida pode ser um problema de mapeamento daquela loja |
| `sale_unit_raw` | `presentation_sources.sale_unit` da apresentação para a loja do recibo; `store_id IS NULL` como fallback | é o rótulo verbatim que a loja usa (`db/005:70`) — a evidência de "como a loja escreve" |
| `line_sale_unit` | `staging_lines.sale_unit` | é o rótulo que **esta** nota cobrou (`db/002:78-79`). Divergir de `sale_unit_raw` é informação para o aprovador, não erro |
| `eligibility_reason` | string verbatim de `line_eligibility` | o motivo que o titular vê na Tela 4 é o mesmo que o aprovador lê; uma string só |

**Portão da abertura** — a rota só abre solicitação quando **todas** valem:

| Condição | Falha |
|---|---|
| recibo pertence ao titular autenticado | 403 opaco, mesmo corpo da escrita existente (`api/main.py:1048`, `:1076`) |
| recibo em `PENDING`/`IN_REVIEW` | 409 "Nota fora da revisão (status X)" — mesma trava do `PATCH` (`api/main.py:1046`, `:1077-1081`) |
| linha existe nesta nota | 404 (`api/main.py:1083-1085`) |
| linha não descartada | 409 (`api/main.py:1088-1092`) |
| `review_state = 'CONFIRMED'` | 409 "Só linha aprovada pode pedir correção de apresentação" |
| linha tem `product_id` e `presentation_id` | 409 "vínculo incompleto…" |
| a apresentação existe e é dela que vem a inelegibilidade (`sale_unit_recognized IS NULL` **ou** `factor_base <= 0`) | 409 com o motivo verbatim — **sem** casar string contra `eligibility_reason` |

A última linha é deliberada: o portão lê o **dado** (`presentations`), não
compara texto de mensagem. Se a linha é inelegível por outro motivo
(`quantity <= 0`, preço negativo, total negativo — `services/consolidation.py:277-284`),
uma correção de apresentação não resolve nada e a rota recusa.

Linha **elegível** não abre solicitação (409): não há nota bloqueada a
destravar. Corrigir valor de catálogo que ainda assim é elegível é qualidade de
catálogo, não destrave, e fica fora deste recorte (§7).

### 3.3 Fluxo de aprovação

**Quem decide:** administrador de catálogo — `require_catalog_admin`
(`api/auth.py:147-151`). O solicitante é o dono da nota (§3.2). Aprovador e
solicitante podem ser a mesma pessoa: com um usuário real o portão é cerimonial,
e isso já está declarado por escrito (`db/009:33-38`; PRD §9). Proibir
autoaprovação bloquearia o único usuário existente e não compraria segurança
nenhuma — compraria um beco novo.

**Transições** (as únicas aceitas):

```
OPEN ──approve──▶ APPROVED     (aplica o payload; §3.4)
OPEN ──reject───▶ REJECTED     (exige review_note)
APPROVED / REJECTED ──qualquer──▶ 409 "Solicitação já decidida (STATUS)"
```

Não existe `OPEN → OPEN`, nem desfazer decisão. O banco já modela exatamente
esses três estados e a exigência de revisor+data (`db/009:85-86`, `:106-108`);
esta spec não acrescenta estado.

**`review_note`:**
- `REJECTED`: **obrigatório**, 1–1000 caracteres, não vazio após `strip` (mesma
  classe de regra que `ck_staging_lines_no_match` já impõe à recusa de linha:
  recusa sem motivo é indistinguível de "não revisada").
- `APPROVED`: opcional. Quando presente, é gravado — não é descartado.

**Payload obsoleto (edição concorrente).** No momento da decisão, dentro da
transação:

1. `SELECT … FROM catalog_write_requests WHERE id = %s FOR UPDATE` — e
   `status` tem de ser `OPEN` (senão 409).
2. `SELECT <campos corrigíveis> FROM presentations WHERE id = target_id FOR UPDATE`
   — alvo inexistente → 409 "apresentação alvo não existe mais" (a linha fica
   `OPEN` para o aprovador recusar com motivo; o sistema não decide por ele).
3. Cada `changes.<campo>.from` é comparado com o valor atual. **Qualquer
   divergência → 409**, com `stale_fields` listando campo, `payload.from` e
   `current`. Nada é escrito; a solicitação continua `OPEN`.
4. Só então valida-se `to` contra o domínio (enums, `factor_base > 0`,
   acoplamento `content_*`, `multipack > 1`).

**Por que `from` e não `updated_at`.** `presentations.updated_at` muda em
qualquer alteração da forma (`db/005:309-311`), então um timestamp só diria "mudou
algo"; o valor por campo diz **qual** campo derivou e permite que o 409 seja
acionável sem uma segunda leitura. É a leitura direta de ADR-0002, "detectar
edições concorrentes para evitar perda silenciosa de alterações"
(`docs/adr/0002-association-review-and-consolidation.md:59`), sem coluna nova e
sem versionamento: o próprio `payload` carrega a versão observada.

**Validação tardia é obrigatória, não redundante.** As mesmas checagens do banco
são aplicadas na aplicação porque entre abrir e aprovar pode passar tempo: o
`to` de hoje pode violar `uk_presentations_form` amanhã. Aplicar as mesmas
validações da consolidação é o que a ADR exige de correção
(`docs/adr/0002-…:56`).

**Colisão com forma existente.** Se `to` fizer a apresentação coincidir com
outra já existente para o mesmo produto, `uk_presentations_form`
(`db/005:276-278`) recusa. Isso **não** é bug: é o catálogo dizendo que a
"correção" é na verdade juntar duas formas. Resposta: **409** com o id da
apresentação conflitante e a instrução de re-decidir a linha para ela — fundir
apresentações não é operação desta rota (§7).

### 3.4 Aplicação

**Na aprovação, uma transação, com commit único.** Ordem exata:

```
BEGIN
  SELECT … FROM catalog_write_requests WHERE id = %s FOR UPDATE   -- status OPEN?
  SELECT <campos> FROM presentations WHERE id = target_id FOR UPDATE
  -- comparação de `from` + validação de `to` (409 sem escrever)
  UPDATE presentations SET <campos de changes.to>, updated_at = now() WHERE id = target_id
  UPDATE catalog_write_requests
     SET status='APPROVED', reviewed_by=%s, reviewed_by_email=%s,
         review_note=%s, decided_at=now()
   WHERE id = %s
COMMIT
```

- **Um único ponto de aplicação**: esta transação. Nenhum job, nenhum endpoint
  de leitura aplica payload.
- **Falha em qualquer passo = rollback total.** Não existe estado
  "aprovada mas não aplicada": `ck_catalog_write_requests_decided`
  (`db/009:106-108`) exige revisor e data em `APPROVED`, e o `UPDATE` do catálogo
  está na mesma transação. É por isso que **nenhuma migração nova é
  necessária** — o status `APPROVED` significa "decidida **e** aplicada".
- **Rastro: dois registros, ambos obrigatórios.**
  1. `catalog_write_requests` — quem pediu (`requested_by`,
     `requested_by_email`), quem decidiu (`reviewed_by`, `reviewed_by_email`),
     quando (`decided_at`), por quê (`justification`, `review_note`) e o
     `payload` aplicado.
  2. `audit_log` — **recebe linha, e sem código novo**: o trigger
     `tr_presentations_audit` já dispara em `UPDATE` quando qualquer um dos sete
     campos muda (`db/005:321-343`, lista em `:323-331`), gravando
     `before_data`/`after_data` com `app.user_id` do ator (`:334`).
     `sale_unit_recognized` e `factor_base` estão nessa lista (`:330`, `:324`).
     A policy de `audit_log` aceita o INSERT porque o ator da conexão é o
     aprovador (`db/020:251-254`; `api/database.py:47-49`).
- **RLS não atrapalha:** `presentations`, `presentation_sources` e
  `catalog_write_requests` estão fora do RLS por serem catálogo global
  (`db/020:14-22`). Um administrador pode aprovar solicitação aberta por outro
  titular porque a aprovação **não lê `staging_lines`** (que é RLS,
  `db/020:67-68`): a evidência já foi congelada no `payload` na abertura.
- **Consequência histórica declarada:** corrigir `factor_base` **não reescreve**
  `line_items.base_price` já gravado. `base_price` é história congelada
  (`db/005:207-210`) e o trigger que o recalcula só roda em escrita de
  `line_items` (`db/003:125-127`). A correção vale para o que for gravado
  depois. Isso é a regra do repositório, não um efeito colateral a "consertar".

### 3.5 Efeito colateral na nota

A aprovação **muda o catálogo e mais nada**. A linha continua `CONFIRMED`; nada
é escrito em `purchase_notes`/`line_items` (decisão já fechada: aprovar não
consolida).

Sequência visível ao titular:

1. **Antes da aprovação** — `GET .../lines` e `GET .../consolidation` mostram a
   linha em `ineligible_lines[]` com o motivo verbatim; `pending_lines = 0`,
   `complete = false`; CTA desabilitado.
2. **Aprovada, sem novo `POST`** — na próxima leitura, `line_eligibility` é
   recalculada e a linha **sai** de `ineligible_lines[]` e passa a
   `eligible_lines[]` (`services/consolidation.py:485-487` é a mesma regra que a
   leitura usa). `confirmed_lines` não muda, `consolidated_line_count` não muda,
   **`complete` continua `false`** — porque `confirmed > consolidated`
   (`:412`). Com `blockers` vazio, o CTA "Consolidar itens aprovados" fica
   habilitado (`frontend/shell/review_queue.py:361-364`).
3. **Depois do `POST .../consolidate`** — a linha entra na mesma nota por
   `ON CONFLICT (note_id, line_no)` (`services/consolidation.py:582-592`), sem
   duplicar e sem recontar o total pago; `complete` vira `true` e `status` vira
   `DONE` (após `t_847e0473`).

**Texto que orienta o próximo passo.** Na Tela 4, no lugar do motivo da linha
inelegível, quando existe solicitação ligada à linha:

| Estado da solicitação | Texto |
|---|---|
| `OPEN` | "Correção da apresentação solicitada em {data} — aguardando aprovação do catálogo." |
| `APPROVED` | "A apresentação foi corrigida no catálogo. Consolide novamente para incorporar esta linha à nota." |
| `REJECTED` | "Correção recusada: {review_note}" + o motivo verbatim original |

E o texto de completude já existente não muda: `complete=false` continua
significando cobertura incompleta (`frontend/shell/review_queue.py:392-398`).

**Contrato para isso não altera o que está em voo.** `ineligible_lines[]` é de
`t_847e0473`. Esta spec acrescenta, **aditivo e opcional**, um campo por item:

```json
"ineligible_lines": [
  {
    "staging_line_id": "…",
    "reason": "unidade de venda não reconhecida na apresentação",
    "adjustment_request": {
      "id": "…", "status": "OPEN", "created_at": "2026-10-29T20:00:00Z"
    }
  }
]
```

`adjustment_request` é `null` quando não há solicitação. O campo só pode ser
implementado **depois** que `t_847e0473` aterrissar (o formato de
`ineligible_lines[]` é dele); a renderização é card de front-end (§7).

### 3.6 `PRESENTATION` (criação)

**Fora deste recorte.** Criar uma apresentação nova não destrava a linha medida:
a linha já está vinculada a uma apresentação existente, e apontá-la para outra é
**re-decidir a linha**, caminho já rejeitado em `t_58f911cf` §2 — o que falta é
unidade reconhecida na apresentação que a linha já usa, não uma forma nova no
catálogo.

### 3.7 Autorização e escopo

**`require_catalog_admin` basta.** Não há escopo separado "aprovar ≠ escrever
`/products`" nesta onda, por três razões:

1. A D3 define **um** papel: "somente responsável/administrador cria produto,
   apresentação e sinônimo COMPARTILHADO"
   (`docs/decisions/2026-10-05-escrita-catalogo-global.md:16-21`). Aprovar
   `ADJUSTMENT` é escrever no catálogo compartilhado — mesma autoridade, mesma
   lista.
2. Com um usuário real (`PRD.md:1161`), uma segunda lista de ambiente seria
   cerimônia sem pessoa distinta do outro lado.
3. O que o desenho precisa garantir — **solicitante não publica sozinho** — já é
   garantido por: escrita só em rota `require_catalog_admin`, aprovação exigindo
   revisor+data (`db/009:106-108`), e o `OPEN` não aplicando nada.

**Gatilho de revisita, escrito:** quando existir um curador de catálogo que deva
aprovar sem poder criar produto, isso vira `CATALOG_APPROVER_USER_IDS` e uma
dependência a mais nas rotas de §4. Não antes — inventar o papel hoje criaria uma
lista de ambiente que ninguém preenche.

---

## 4. Contrato HTTP proposto

Mesmo padrão de `docs/api/2026-10-29-review-write-contract.md`: JWT `type=access`,
401 sem token, 403 opaco na borda do titular, 422 para corpo inválido, 409 para
conflito de estado, transação fechada antes do 2xx.

### 4.1 `POST /staging/receipts/{receipt_id}/lines/{line_id}/presentation-adjustment`

Titular dono da nota. Abre a solicitação `ADJUSTMENT` da apresentação da linha.

```json
{
  "changes": {
    "sale_unit_recognized": { "from": null, "to": "KG" },
    "factor_base": { "from": 1, "to": 1000 }
  },
  "justification": "rótulo KG no recibo; apresentação sem unidade reconhecida"
}
```

| Campo | Obrigatório | Regra |
|---|---|---|
| `changes` | sim | ≥ 1 campo de §3.1; cada um com `from` e `to`; `from != to` |
| `justification` | não | 1–1000 caracteres; sem PII; o servidor prefixa motivo+linha+recibo+loja |

**201** corpo:

```json
{
  "id": "…",
  "kind": "ADJUSTMENT",
  "status": "OPEN",
  "target_id": "…",
  "payload": { "changes": {…}, "evidence": {…} },
  "justification": "…",
  "requested_by": "…",
  "requested_by_email": "…",
  "created_at": "2026-10-29T20:00:00Z",
  "reviewed_by": null, "reviewed_by_email": null,
  "review_note": null, "decided_at": null,
  "created_by_replay": false
}
```

**200** quando já existe solicitação aberta para a mesma linha e o mesmo alvo:
mesmo corpo, `created_by_replay: true`. Replay não altera o `payload` existente —
convergir para o que já está na fila é a regra de `services/catalog_requests.py:133-158`;
trocar o pedido em silêncio seria reescrever a evidência de outro momento.

| Erro | Quando |
|---|---|
| 401 | sem/inválido token |
| 403 | nota não é do titular (corpo opaco) |
| 404 | linha não existe nesta nota |
| 409 | nota fora da revisão · linha descartada · linha não `CONFIRMED` · vínculo incompleto · apresentação ausente · linha não inelegível por unidade/fator · já existe solicitação `OPEN` para o alvo com `payload` diferente |
| 422 | `changes` vazio · campo fora da lista · falta `from` ou `to` · `from == to` · enum/valor inválido |

### 4.2 `GET /catalog/write-requests`

Administrador de catálogo. Lista da fila (a fila que `v_catalog_write_queue`
agrega, `db/009:171-179`, mas com **linhas**, não contagens).

Query: `status` (`OPEN` padrão), `kind` (`ADJUSTMENT` padrão), `limit` (1–100,
padrão 50), `cursor` (opcional, mesma forma das outras listas paginadas).

```json
{
  "items": [ { …corpo de §4.1… } ],
  "next_cursor": null
}
```

Ordenação: `created_at ASC` dentro de `OPEN` (mais antiga primeiro — fila).

| Erro | Quando |
|---|---|
| 401 | sem/inválido token |
| 403 | fora de `CATALOG_ADMIN_USER_IDS` (`api/auth.py:147-151`, corpo já existente) |
| 422 | `status`/`kind` fora do enum do banco |

### 4.3 `GET /catalog/write-requests/{request_id}`

Administrador. Uma solicitação com `payload` e estado. Existe para a tela de
decisão reler o item depois de um 409 de §4.4 sem varrer a lista.

| Erro | Quando |
|---|---|
| 401 / 403 | idem §4.2 |
| 404 | id desconhecido |

### 4.4 `PATCH /catalog/write-requests/{request_id}`

Administrador. Decide — e, no `APPROVED`, **aplica** (§3.4).

```json
{ "decision": "APPROVED", "review_note": "rótulo KG confirmado na nota" }
{ "decision": "REJECTED", "review_note": "fator não corresponde ao rótulo: 1 CX = 12 UN" }
```

| Campo | Obrigatório em | Regra |
|---|---|---|
| `decision` | todas | `APPROVED` \| `REJECTED` |
| `review_note` | `REJECTED` | 1–1000, não vazio após `strip` |
| `review_note` | `APPROVED` (opcional) | idem quando presente |

**200** — solicitação decidida (e, se `APPROVED`, aplicada):

```json
{
  "id": "…", "kind": "ADJUSTMENT", "status": "APPROVED",
  "target_id": "…", "payload": {…}, "justification": "…",
  "requested_by": "…", "requested_by_email": "…",
  "reviewed_by": "…", "reviewed_by_email": "…",
  "review_note": "…", "decided_at": "2026-10-29T20:10:00Z",
  "applied": {
    "presentation_id": "…",
    "changes": { "sale_unit_recognized": "KG", "factor_base": 1000 }
  }
}
```

`applied` só existe em `APPROVED`; em `REJECTED` é `null`.

| Erro | Quando |
|---|---|
| 401 | sem/inválido token |
| 403 | fora de `CATALOG_ADMIN_USER_IDS` |
| 404 | id desconhecido |
| 409 | já decidida · `kind` sem aplicação nesta versão (`PRODUCT`/`PRESENTATION`/`SYNONYM`) · alvo não existe mais · payload obsoleto (`stale_fields`) · `to` viola domínio · colisão com `uk_presentations_form` |
| 422 | `decision` desconhecida · `REJECTED` sem `review_note` · `review_note` > 1000 |

Corpo do 409 de payload obsoleto (o que a tela mostra como "o dado mudou"):

```json
{
  "detail": {
    "message": "Payload obsoleto: o catálogo mudou desde a abertura",
    "stale_fields": [
      { "field": "factor_base", "payload_from": 1, "current": 1000 }
    ],
    "request_status": "OPEN"
  }
}
```

Corpo do 409 de colisão:

```json
{
  "detail": {
    "message": "A correção tornaria esta apresentação idêntica a outra já existente",
    "conflicting_presentation_id": "…",
    "next_step": "re-decidir a linha para a apresentação existente; fundir formas não é esta rota"
  }
}
```

`kind` sem aplicação nesta versão responde 409 (não 501): é conflito com o que
esta versão aceita decidir, e a solicitação continua válida e `OPEN` — não é
"não implementado" no sentido de erro do servidor. Fica registrado como escolha
de contrato, não como herança.

---

## 5. Modelo de dados: o que já existe e o que falta

**Já existe e cobre o caso** (nenhuma coluna nova):

- `catalog_write_requests` com `kind='ADJUSTMENT'`, `target_id` obrigatório,
  `payload` JSONB, `justification`, `status` de três estados, rastro de decisão
  (`db/009:51-144`).
- Índice de fila `(status, kind)` e índice parcial em `OPEN` (`db/009:206-211`).
- `presentations` com todos os sete campos corrigíveis e suas `CHECK`s
  (`db/005:128-139`, `:276-285`).
- Trigger de auditoria da apresentação (`db/005:321-343`).

**Achado — uma migração será necessária, e não é coluna.** A idempotência de
§4.1 ("replay converge, não duplica") hoje só pode ser regra de banco com um
índice único parcial novo:

```sql
CREATE UNIQUE INDEX uq_catalog_write_requests_adjustment_line
    ON catalog_write_requests (target_id, (payload->>'staging_line_id'))
    WHERE kind = 'ADJUSTMENT' AND status = 'OPEN';
```

Sem ele, a garantia fica em Python (`SELECT` antes do `INSERT`), que é
exatamente a convenção que `db/022:14-22` recusa: duas execuções concorrentes
leem "não existe" e ambas inserem. O índice precisa de `status = 'OPEN'` no
predicado porque duas correções sucessivas do mesmo alvo são legítimas (a
primeira decidida, a segunda aberta depois).

Isto **não** é implementado aqui. É o único ponto em que esta spec diverge da
expectativa do card ("nenhuma migração nova é necessária — `db/009` cobre o
caso"): `db/009` cobre o **modelo**, não a **idempotência do replay**. Fica como
item declarado do card de implementação, que precisa de `db/026`.

---

## 6. O que a Tela 4 faz (resumo para o card de front-end)

Não é implementado aqui e não altera o que está em voo.

1. Cada item de `ineligible_lines[]` ganha `adjustment_request` (§3.5, aditivo).
2. Com `adjustment_request = null` **e** motivo de unidade/fator: mostrar a ação
   "Solicitar correção da apresentação" (abre §4.1). Sem esse motivo, não
   mostrar a ação — a linha é inelegível por dado da compra, não de catálogo.
3. Com `OPEN`: texto de espera de §3.5; ação desabilitada.
4. Com `APPROVED`: texto de "consolide novamente" e o CTA existente
   (`review_queue.py:382`) habilitado pelo mesmo predicado de hoje.
5. Com `REJECTED`: `review_note` exibida; ação reabilitada (nova solicitação).
6. A tela **não** chama a API de aprovação e **não** exibe a fila do
   administrador: aprovação é da superfície administrativa.

---

## 7. O que fica fora

1. **`PRESENTATION` (criação de apresentação)** — §3.6.
2. **Correção de `presentation_sources`** (texto da loja, rótulo verbatim) e de
   `products` — outro alvo, outra chave de unicidade (§3.1).
3. **Re-decidir linha já decidida** ("voltar para pendente") — rejeitado em
   `t_58f911cf` §2.
4. **Fundir duas apresentações** — o 409 de colisão devolve o id existente; a
   fusão é operação própria, não desta rota.
5. **Rota administrativa livre de `ADJUSTMENT`** (corrigir apresentação sem
   linha por trás) — não é a lacuna medida; fica declarada para quando existir
   caso.
6. **Rota para os outros três `kind`s** (`PRODUCT`, `PRESENTATION`, `SYNONYM`) —
   a leitura lista, a decisão recusa com 409 (§4.4).
7. **Auto-consolidação ao aprovar** — proibida (decisão fechada em
   `t_58f911cf` §3.4).
8. **Reescrever `line_items.base_price` histórico** — proibido por
   `db/005:207-210` (§3.4).
9. **Relaxar `line_eligibility`** ou traduzir rótulo por grafia
   (`db/005:52-57`) — o `sale_unit_recognized` só muda por decisão humana com
   revisor e motivo.
10. **Notificar o titular** da decisão (alerta/e-mail) — o produto já tem canal
    de alertas (`db/023`), mas o gatilho de "solicitação decidida" é decisão
    própria; a Tela 4 mostra o estado na próxima leitura.
11. **Tela administrativa de fila** — contrato em §4.2/§4.3 existe para ela; a
    tela é card de front-end.
12. **Qualquer implementação** — este card não autoriza (§0).

---

## 8. Critérios de aceite da implementação (para o card da próxima onda)

PASS/FAIL, binários. Nenhum é satisfeito por este documento.

| # | Critério |
|---|---|
| 1 | `POST …/presentation-adjustment` em linha `CONFIRMED` inelegível por unidade cria **uma** `catalog_write_requests` `kind='ADJUSTMENT'`, `status='OPEN'`, `target_id` = `staging_lines.presentation_id`: PASS só se o alvo for derivado da linha (tentar enviar `presentation_id` no corpo deve ser ignorado ou recusado — decidir no card e testar). |
| 2 | Replay do mesmo `POST` devolve 200 com `created_by_replay=true` e **nenhuma** linha nova: PASS com `count(*)` igual antes/depois, **inclusive sob duas conexões concorrentes** (prova do índice de §5). |
| 3 | Linha inelegível por motivo não-catalógico (`quantity = 0`) → 409 e **nenhuma** solicitação criada. |
| 4 | `PATCH … {decision: APPROVED}` aplica os campos em `presentations`, grava `reviewed_by`, `reviewed_by_email` e `decided_at`, e **deixa a solicitação `APPROVED` só se a aplicação também ocorreu** — provocar falha no `UPDATE` de `presentations` e verificar que a solicitação continua `OPEN`. |
| 5 | Aprovar grava **uma** linha em `audit_log` para `presentations` com `before_data`/`after_data` e `user_id` do aprovador — verificável por contagem antes/depois. |
| 6 | Payload obsoleto (alterar `factor_base` por fora depois da abertura) → 409 com `stale_fields` correto, **nada** escrito em `presentations` nem na solicitação. |
| 7 | `to` que colide com `uk_presentations_form` → 409 com `conflicting_presentation_id`; catálogo inalterado. |
| 8 | `REJECTED` sem `review_note` → 422; com `review_note` → 200 e o texto persistido. |
| 9 | Aprovar **não** escreve em `purchase_notes`/`line_items` e **não** muda `staging_receipts.status` (contadores iguais antes/depois). |
| 10 | Depois da aprovação, `GET …/consolidation` remove a linha de `ineligible_lines` e mantém `complete=false`; o `POST …/consolidate` seguinte incorpora a linha, `complete=true`, `line_items` sem duplicata e `amount_paid` inalterado. |
| 11 | 401/403/404/409/422 das quatro rotas cobertos por teste, cada um afirmando que **nada foi escrito** no caminho de erro. |
| 12 | `scripts/guard_dados_sensiveis.py` OK; `git diff --stat` sem `frontend/`, `design_system/`; migração nova apenas a de §5. |

---

## 9. O que depende do Jonas

Um item, e é o único:

**Go de implementação.** A especificação não decide prazo (cadência é do Sonic)
nem tamanho de onda. Autorizado o go, a implementação precisa de três frentes
naturais — `db/026` (índice de §5), serviço + rotas (§3–§4) e tela (§6) — que
devem ser cards separados, com `t_847e0473` como dependência da parte de tela.

Nenhuma escolha de produto acima está pendente de dono:

| Escolha | Quem decidiu | Onde está a razão |
|---|---|---|
| Quem abre a solicitação | esta spec, dentro do já decidido em `t_58f911cf` | §3.2 |
| Quem aprova | `t_58f911cf` (fechado) + `require_catalog_admin` | §3.3 |
| Sete campos corrigíveis, `product_id` fora | esta spec | §3.1 |
| Aplicar na aprovação, mesma transação | esta spec | §3.4 |
| Aprovar não consolida | `t_58f911cf` §3.4 (fechado) | §3.5 |
| `PRESENTATION` fora | esta spec | §3.6 |
| Escopo separado de aprovação | não nesta onda, com gatilho escrito | §3.7 |
| Índice único novo (migração) | achado desta spec | §5 |

---

## 10. Fontes lidas nesta rodada

- `services/consolidation.py` (integral), `services/catalog_requests.py`
  (integral), `api/auth.py` (integral), `api/database.py` (integral),
  `api/main.py` (rotas e trechos de staging/revisão, 750–1210).
- `db/001_schema.sql` (`presentations`, `staging_lines`), `db/002_schema.sql`
  (`staging_lines`), `db/003_triggers.sql` (trigger de `base_price`),
  `db/004_indexes_views.sql` (`v_review_queue`), `db/005_presentations_form_model.sql`
  (integral), `db/009_catalog_write_requests.sql` (integral),
  `db/020_rls_hardening.sql` (cabeçalho, policies de `audit_log`),
  `db/022_catalog_request_line_idempotency.sql` (integral).
- `docs/api/2026-10-29-review-write-contract.md` (integral),
  `docs/decisions/2026-10-05-escrita-catalogo-global.md` (integral),
  `docs/decisions/2026-10-05-apresentacoes-conteudo-unidade-embalagem.md`
  (decisões 1–4), `docs/adr/0002-association-review-and-consolidation.md`
  §"Consolidação parcial" e §"Correção após a consolidação".
- `DECISAO-t_58f911cf.md`, `DECISAO-t_1f42b3b9.md`, card `t_847e0473`.
- `frontend/shell/review_queue.py` (bloco de consolidação), `PRD.md` §9,
  `scripts/guard_dados_sensiveis.py` (docstring), `main` @ `1bc19d2`.

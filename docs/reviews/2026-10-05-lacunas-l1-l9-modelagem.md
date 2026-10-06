# Modelagem das lacunas L1–L9 — classificação e proposta

**Status:** **PROPOSTA TÉCNICA — não aplicada, não mergeada** (`ddl_applied: false`)
**Autor:** Knuckles (backend / arquitetura) · **card:** `t_d135c52e` (`TASK-DM-013`)
**Data:** 2026-10-05
**Branch:** `home_shopper/t_d135c52e-task-dm-013-modelar-as-tabelas-estrutura`
**Insumo:** inventário de lacunas L1–L9 levantado por Robotinik no corpo do card
**Artefatos desta proposta:**
`db/007_category_attributes_and_category_rules.sql` (DDL),
`seeds/2026-10-05-categories-and-attributes.sql` (dado),
`docs/ERD.md` (correção de contagem e do diagrama).

---

## 0. O que este documento é, e o que não é

O card pede: para cada lacuna L1–L9, decidir **SIM** (é tabela/coluna — propor DDL),
**NÃO** (não é tabela — é dado, seed, job ou view) ou **DEPENDE DE DECISÃO** (política
de produto), com uma linha de justificativa.

**É** um parecer técnico com DDL de proposta em branch. **Não é** migração: nada foi
aplicado ao banco canônico `home_shopper-db`, nada foi mergeado, `db/001`–`db/006`
seguem intocados. A aplicação depende de "go" explícito do Jonas.

**Achado central do trabalho:** das nove lacunas, **uma** é uma tabela que falta (L1).
Quatro são **dado / job / comportamento** — a estrutura já existe e o que falta é
carregar, rodar ou decidir (L3, L4, L5, L6, L8). Três **dependem de decisão de produto**
e não podem virar DDL antes dela (L2, L7, L9). Tratar as nove como "tabelas faltando"
produziria DDL que o produto não pediu.

---

## 1. Estado medido (2026-10-05, banco canônico `home_shopper-db`)

Leitura direta por `psql` no container `home_shopper-db`, base `home_shopper`, schema
`public`:

| Métrica | Valor | Fonte da medição |
|---|---|---|
| Tabelas | **16** | `pg_tables` |
| Views | **5** | `pg_views` |
| Índices | **53** | `pg_indexes` |
| Triggers | **11** | `pg_trigger` (não-internos) |
| Enums | **7** | `pg_type` (`typtype='e'`) |

Reproduzido por fora: aplicar `db/001`…`db/006` em ordem num banco limpo devolve a
**mesma** lista de tabelas e a **mesma** lista de 53 índices. O DDL do repositório bate
com o canônico.

Dados: 15 notas / 573 `line_items` / 384 `products` / 384 `presentations` / 393
`presentation_sources` / 129 `presentation_identifiers` / 7 `stores` / 1 `user`.
Zeradas: `categories` (0), `synonyms` (0), `price_refs` (0), `price_alerts` (0),
`staging_receipts` (0), `staging_lines` (0). **384 de 384 produtos com
`category_id IS NULL`.**

---

## 2. Classificação das lacunas L1–L9

| # | Lacuna | Veredito | Justificativa (uma linha) |
|---|---|---|---|
| **L1** | `category_attributes` + `product_attributes` (atributos por categoria) | **SIM** | As duas tabelas não existem e são exigidas pela spec **aceita** de equivalência por categoria (3 estados por atributo, crit. #13); o desenho está em `db/007`. |
| **L2** | Estados de revisão "não é nenhum" / "pulada" | **DEPENDE DE DECISÃO** | Três saídas de **modelagem** propostas e nenhuma escolhida (spec UX §6); é decisão do Jonas e está explicitamente fora deste card. |
| **L3** | `categories` vazia (as 8 do escopo, após D7) | **NÃO** — é **dado/seed** | A tabela existe com `parent_id`; o que falta são as 8 linhas → `seeds/2026-10-05-categories-and-attributes.sql`. |
| **L3b** | Regras de `categories` aprovadas em 2026-10-03, nunca aplicadas | **SIM** | Unicidade normalizada, CHECK não-vazio, índice de `parent_id` e `RESTRICT` no lugar de `SET NULL` são **estrutura** aprovada e não aplicada → `db/007`. |
| **L4** | `synonyms` vazia | **NÃO** — é **dado/conteúdo** | A tabela existe (termo→termo, com escopo); carregar alias é curadoria, e a ADR-0002 §4 proíbe promover um mapeamento de emissor a regra global. |
| **L5** | `price_refs` / `price_alerts` vazias | **NÃO** — é **job** | As duas tabelas existem com chave e FKs; falta o processo batch que agrega `line_items` → `price_refs` (PRD §6.5, ADR-0003 §5), não schema. |
| **L6** | `staging_receipts` / `staging_lines` zeradas | **NÃO** — é **fluxo/ETL** | Tabelas e índices existem (F01–F05, ADR-0006); o que nunca foi exercitado é o caminho de ingestão (API/worker), não a estrutura. |
| **L7** | Retenção/expurgo (audit_log, e-mail, imagem) | **DEPENDE DE DECISÃO** | Os **prazos** são explicitamente não decididos (ADR-0005 §"O que este documento não decide"); sem prazo não há DDL que se fixe. |
| **L8** | Mapeamento de unidade não se propaga entre emissores | **NÃO** — é **comportamento já decidido** | A estrutura existe (`presentation_sources.store_id`, com `NULL` = grafia global) e a não-propagação é ratificada na ADR-0003; o que resta é a decisão de escrita no catálogo global (§13.9). |
| **L9** | Camada de comunicação (queda → mensagem, dedup, silêncio) | **DEPENDE DE DECISÃO** | Não existe especificação nenhuma (§13.12 #15, DECISIONS.md); a chave de dedup e a janela de silêncio são política, e `price_alerts` já é o registro de entrega. |

**Resumo:** SIM = 2 (L1, L3b) · NÃO = 5 (L3, L4, L5, L6, L8) · DEPENDE DE DECISÃO = 3
(L2, L7, L9).

---

## 3. L1 — SIM: `category_attributes` + `product_attributes`

**Fonte:** `docs/superpowers/specs/2026-10-01-product-equivalence-by-category.md`
(status `accepted`), seção "Semântica de três estados por atributo" e critérios #12/#13;
ADR-0001 L101; PRD §4.3/§6.2.2; alvo TASK-TESTE-04-A.

### 3.1 Por que uma tabela (e por que duas)

A spec fixa três estados por atributo — **conhecido**, **desconhecido** e **não se
aplica** — e o critério de aceite #13 exige que sejam distinguíveis. A regra arbitrada é
*"desconhecido = ausência de linha, não linha vazia"*. Só que ausência de linha, sozinha,
não distingue **desconhecido** de **não se aplica**: a diferença é se o atributo **está
declarado para a categoria**. Logo:

- `category_attributes` é a **lista autoritativa** (categoria × atributo). Sem ela, dois
  dos três estados são os mesmos bytes.
- `product_attributes` é o **valor conhecido** (uma linha = um valor). Ausência de linha é
  o estado desconhecido/não-aplicável, lido contra a lista.

### 3.2 Colunas, chaves e FKs

`category_attributes`: `id` PK · `category_id` FK→`categories` (CASCADE) ·
`attribute TEXT` (CHECK `^[a-z][a-z0-9_]*$`) · `value_kind` (`TEXT`/`BOOLEAN`, para a
UI de revisão saber renderizar) · `created_at`. **`uk_category_attributes_category_attribute
UNIQUE (category_id, attribute)`** — uma declaração por atributo por categoria.

`product_attributes`: `id` PK · `product_id` · `category_id` · `attribute` ·
`value_text` · `value_boolean` · `created_at`/`updated_at`. Constraints:

- **`uk_product_attributes_product_attribute UNIQUE (product_id, attribute)`** — um valor
  por produto por atributo.
- **`ck_product_attributes_exactly_one_value CHECK ((value_text IS NULL) <> (value_boolean IS NULL))`**
  — XOR exato: nem linha vazia (os dois NULL), nem dois valores para um fato.
- **FK composta `fk_product_attributes_product (product_id, category_id) → products(id, category_id)`**
  — mantém `category_id` **igual** ao do produto. Exige
  `uk_products_id_category UNIQUE (id, category_id)` em `products` (alvo da FK).
  `ON UPDATE RESTRICT`: reclassificar um produto pode invalidar seus atributos, então a
  reclassificação é forçada a ser explícita em vez de propagar um valor sem sentido.
- **FK composta `fk_product_attributes_category_attribute (category_id, attribute) → category_attributes(category_id, attribute)`**
  — é o que torna **impossível** gravar valor para atributo que a categoria não declarou.
  `ON DELETE CASCADE`: remover a declaração remove os valores que dependiam dela.

**Decisões de desenho justificadas:**

- `brand` **não** entra em `category_attributes` (spec R5: a marca vive em
  `products.brand`; um segundo lugar seria uma segunda fonte de verdade).
- `is_required` **não** existe (ruling do Robotinik, 6ª rodada: aplicabilidade = o
  atributo existir para a categoria).
- `category_id` em `product_attributes` é **denormalizado de propósito** — é a única forma
  de o banco garantir "o atributo é declarado para a categoria do produto". A FK composta
  para `products` o mantém igual, então não é segunda fonte de verdade.
- Consequência aceita: produto com `category_id NULL` não pode ter atributos. Correto —
  sem categoria não há lista autoritativa, nada está declarado.
- `value_kind` é **metadado declarado**, não um segundo valor. O XOR garante *exatamente
  uma* coluna preenchida; garantir que ela **casa** com o `value_kind` exigiria trigger e
  não foi feito (lacuna declarada, não escondida).

### 3.3 Verificação executada (não é promessa)

`db/007` foi aplicado num banco descartável, com o seed, e submetido a 15 asserções
(transação revertida, nada persistido):

- **positivas:** atributo declarado aceito (texto e booleano); nome que difere só por
  **acento** não colide; remover a declaração faz cascata no valor.
- **negativas (recusadas pelo banco):** atributo não declarado para a categoria; linha
  vazia (dois NULL); dois valores ao mesmo tempo; valor duplicado para o mesmo par;
  `category_id` divergente do produto; produto inexistente; `DELETE` de categoria com
  produto; `DELETE` de categoria com filha; categoria como pai de si mesma; nome
  duplicado ignorando caixa/espaços; nome em branco.

Resultado: **15/15 PASS**, 0 FAIL, 0 ERROR.

---

## 4. L3 — NÃO: o seed das oito categorias

**Fonte:** PRD §6.2.2; ADR-0001 §"Escopo ratificado" item 1 (emendado em 2026-10-05).

Oito categorias de topo — **Laticínios, Carnes, Mercearia, Bebidas, Hortifruti,
Padaria, Limpeza, Higiene** — com `parent_id NULL` (são todas raiz). As parentéticas do §6.2.2
(`(leite, iogurte, queijo)`, `(enlatados, massas, etc.)`) são **exemplos ilustrativos**,
não filhas obrigatórias: semeá-las inventaria nomes no namespace global de `categories` e
as deixaria sem atributo declarado (todo atributo leria "não se aplica"). A hierarquia
fica disponível (`categories.parent_id`) e sem uso até haver motivo com lastro.

**Por que o seed NÃO está em `db/`:** a CI aplica `db/*.sql` em ordem e depois roda
`tests/smoke_test.sql`, que insere **uma** categoria e a relê com a subconsulta escalar
`(SELECT id FROM categories)`. Com linhas semeadas, a subconsulta devolve mais de uma
linha e o teste **erra**. Confirmado na prática:

```
psql:<stdin>:30: ERROR:  more than one row returned by a subquery used as an expression
```

Seed é **dado**, não schema; por isso vive em `seeds/` e é aplicado à mão depois do go.
O seed é **idempotente** (casa pelo nome normalizado) e **se autoverifica**: um bloco `DO`
levanta exceção se as 8 categorias ou as **14** declarações não estiverem presentes.
Aplicado duas vezes no banco de teste: sem mudança.

**Escopo reduzido por D2 (2026-10-05):** `flavor` saiu dos atributos de categoria nesta
primeira entrega — a lista caiu de **14 para 10** declarações (Laticínios, Mercearia,
Bebidas e Padaria perderam uma cada), **sem tocar o DDL de `db/007`**. `flavor` continua
listado no PRD §4.3; ampliar a lista depois é **dado** (`INSERT INTO category_attributes`),
não migração. Revisão registrada em TASK-DM-014.

**Escopo ampliado por D7 (2026-10-05):** Jonas decidiu oito categorias — **Limpeza** e
**Higiene** entram, com `product_type` e `variant` declarados em cada uma (card
`t_0d928c8c`; registro em
`docs/decisions/2026-10-05-escopo-8-categorias-limpeza-higiene.md`). O seed vai a
**8 categorias e 14 declarações**, ainda `PROPOSAL` e ainda fora do canônico.

---

## 5. L3b — SIM: as regras de `categories` aprovadas em 2026-10-03

**Fonte:** `docs/reviews/2026-10-03-table-review.md`, seção "categories" — regras
**aprovadas pelo Jonas**, com o próprio documento registrando que **não foram aplicadas**.

Não é uma das L1–L9 do inventário; entra porque é estrutura aprovada e ausente. Proposta
em `db/007`:

| Regra aprovada | O que o DDL faz |
|---|---|
| Unicidade ignora caixa e espaços nas pontas, **preserva acentos** | troca `uk_categories_name` por `uq_categories_name_norm` sobre `lower(btrim(name))` |
| Impedir nome vazio, em CHECK nomeado | `ck_categories_name_not_blank` |
| Impedir autorreferência | `ck_categories_parent_not_self` |
| Indexar `parent_id` | `idx_categories_parent` |
| Bloquear exclusão com produtos/subcategorias vinculados | `fk_categories_parent` e `fk_products_category` de `SET NULL` → `RESTRICT` |

O `RESTRICT` em `fk_products_category` também **fecha uma interação**: com `SET NULL`,
apagar uma categoria tentaria anular `products.category_id` enquanto
`product_attributes` ainda referenciava o par `(id, category_id)` — falha dependente de
ordem. `RESTRICT` recusa a exclusão antes.

**Fica aberto (declarado):** ciclo de vários níveis (A→B→A) **não** é expressável em
CHECK; a regra aprovada pede um mecanismo que é **trigger**, não tabela — fora do escopo
deste card.

---

## 6. DEPENDE DE DECISÃO — L2, L7, L9

### L2 — "não é nenhum" e "pulada"

Três saídas de modelagem, nenhuma escolhida (spec UX §6):

1. valor novo no enum `match_source` para "revisado sem correspondência" — resolve (a),
   não resolve (b), sem coluna nova;
2. coluna própria de decisão de revisão com os três estados explícitos — resolve os dois,
   ao custo de migração;
3. manter como está e usar `match_note` como registro informal — **não** resolve (b),
   porque pular não grava.

`discarded` não serve para nenhum dos dois: o trigger `compute_receipt_divergence()` a
exclui da soma, então usá-la mudaria o total da nota. **Decisão do Jonas**; fora deste
card.

### L7 — retenção e expurgo

Três buracos, todos com o **prazo** em aberto (ADR-0005 §"O que este documento não
decide", §"Pontos pendentes"):

- `audit_log` acumula `before_data`/`after_data` sem política de expurgo;
- `data_erasure_requests.email` sobrevive ao `DELETE` **sem prazo de retenção**;
- a imagem do cupom no disco **não** é apagada pelo `DELETE FROM users` (F20, prioridade
  máxima da ADR-0005).

**Esboço do que a decisão implicaria (não aplicado, não escolhido):**

```sql
-- Só se a decisão for "o registro carrega o próprio prazo":
-- ALTER TABLE data_erasure_requests ADD COLUMN retention_until     DATE;
-- ALTER TABLE data_erasure_requests ADD COLUMN email_expunged_at   TIMESTAMPTZ;
-- ALTER TABLE data_erasure_requests ADD COLUMN files_removed       INTEGER NOT NULL DEFAULT 0;
-- (F20: "o registro em data_erasure_requests reflete o arquivo removido")
```

O expurgo de `audit_log` não precisa de coluna (`occurred_at` já existe): é **job +
política**. Nada disso se fixa antes de os prazos serem decididos.

### L9 — camada de comunicação

O diferencial técnico do produto (PRD §1.3: queda de preço → mensagem certa, **uma única
vez**) não tem especificação nem estrutura de dedup/janela de silêncio (§13.12 #15;
`DECISIONS.md` §"Próximos temas"). `price_alerts` já é o registro da entrega
(`user_id`, `product_id`, `price_ref_id`, `alert_type`, `read`, `created_at`), mas não
carrega chave de dedup nem janela. O painel (spec 2026-10-04 §10.5) põe alertas **fora do
MVP**. **Esboço do que a decisão implicaria (não aplicado):**

```sql
-- Só se a decisão for "uma entrega por (usuário, produto, tipo, janela)":
-- ALTER TABLE price_alerts ADD COLUMN dedup_key TEXT;
-- ALTER TABLE price_alerts ADD COLUMN sent_at   TIMESTAMPTZ;
-- CREATE UNIQUE INDEX uq_price_alerts_dedup
--     ON price_alerts (user_id, dedup_key) WHERE dedup_key IS NOT NULL;
```

---

## 7. NÃO — o que já existe e o que realmente falta

| # | Estrutura já existente | O que falta (não é tabela) |
|---|---|---|
| L3 | `categories` com `parent_id`, `uk_categories_name` | as 8 linhas → seed |
| L4 | `synonyms` (`term`, `expands_to`, `scope`, `uk_synonyms_term_scope`, `idx_synonyms_expands`) | carregar alias com escopo (curadoria); ADR-0002 §4 veda regra global automática |
| L5 | `price_refs` (chave por usuário×produto×loja×dia) e `price_alerts`; `v_price_aggregation` ponderada | o job batch `line_items` → `price_refs`; e o **mínimo de amostras** para `min_30d`/`max_30d` (decisão, ADR-0003) |
| L6 | `staging_receipts`/`staging_lines` com índices de idempotência e fila de revisão | o fluxo de ingestão assíncrona (F01–F05, ADR-0006): API, worker, retry |
| L8 | `presentation_sources.store_id`, com `NULL` = grafia global | a decisão de quando promover um mapeamento a global — é a mesma decisão de escrita no catálogo global (§13.9), fora deste card |

---

## 8. Correção do `docs/ERD.md`

O arquivo afirmava **"14 tabelas / 48 indexes / 4 enums"**. Corrigido para os números
medidos no canônico em 2026-10-05: **16 tabelas / 5 views / 53 indexes / 11 triggers /
7 enums**, com a data da medição e o método registrados no cabeçalho.

Além da contagem, o diagrama estava **desatualizado em relação ao DDL** e foi reescrito
para bater com `db/001`–`db/006`:

- `presentations` deixou de ser "descrição + loja + conversão": agora é a **forma
  comercial** (`content_kind`, `content_quantity`, `content_unit`, `container_type`,
  `multipack_quantity`, `sale_unit_recognized`), sem `description_*`, `match_key` nem
  `store_id`;
- entraram `presentation_sources` (mapeamento por loja) e `presentation_identifiers`
  (N GTINs por apresentação, com procedência);
- `products.ean` **não existe mais** (saiu em `db/005`, J2);
- as relações `stores → presentations` viraram `stores → presentation_sources`, e
  `line_items → presentation_identifiers` (FK composta de procedência) foi adicionada;
- a seção "As três decisões" foi reescrita: a decisão nº 1 antiga ("presentations funde
  alias e conversão") foi **superada por `db/005`** e agora descreve a separação
  forma/mapeamento/identificador.

**Não** alterei `PRD.md`: §1.4.1, §4.1 e a spec do painel §1.1 ainda repetem
"14 tabelas / 48 índices / 4 enums". Documento de produto é do Tails — fica registrado
como pendência de encaminhamento.

---

## 9. Validação executada (comandos e resultado)

Em banco descartável (container `postgres:16-alpine` efêmero; **o canônico não foi
tocado**):

```
db/001…db/006 aplicados        → 16 tabelas / 5 views / 53 índices / 7 enums / 11 triggers
lista de tabelas e de índices  → idêntica à do canônico (diff vazio)
db/007 aplicado                → 18 tabelas / 59 índices / 7 enums
seeds/… aplicado (2×)          → 8 categorias + 14 declarações; idempotente
tests/smoke_test.sql           → 0 FAIL / 0 ERROR, 39 PASS, 8 blocos "RESULT: PASS"
                                 (a CI exige ≥5 blocos e ≥20 PASS)
"every constraint is named"    → <none> fora de pk_/uk_/ck_/fk_
15 asserções de db/007         → 15 PASS
canônico após tudo             → 16 / 53 / 7, categories = 0, products = 384 (intocado)
```

---

## 10. O que este documento e os artefatos NÃO fazem

- **Nenhum DDL aplicado ao canônico.** `home_shopper-db` segue em 16/53/7 com
  `categories = 0`.
- Nenhum `commit`/`push`/merge. O branch do card fica pronto para auditoria.
- Não altera `db/001`–`db/006`, `PRD.md`, `docs/DECISIONS.md` nem o design system.
- Não decide L2, L7 nem L9 — apenas registra as opções e o que cada uma implicaria.
- Não decide o ciclo de vários níveis em `categories` (exige trigger).

**Encaminhamento sugerido (roteamento é do Robotinik — não criei cards):**

- L2 → decisão do **Jonas** (card de produto próprio).
- L7 → decisão do **Jonas** (prazos de retenção) → depois card de implementação
  (job de expurgo + colunas de registro).
- L9 → especificação da camada de comunicação (Tails) antes de qualquer estrutura.
- PRD §1.4.1/§4.1 e spec do painel §1.1 (contagem 14/48/4) → **Tails**.
- `docs/DECISIONS.md` (linkar esta proposta) → **coordenador**.

---

## 11. Fontes

- `PRD.md` §1.3, §1.4.1–§1.4.4, §4.1–§4.6, §6.2.2, §6.5, §13.5–§13.7, §13.9, §13.12
- `docs/adr/0001-product-identity-and-presentations.md` (L101), 0002, 0003, 0004, 0005, 0006
- `docs/superpowers/specs/2026-10-01-product-equivalence-by-category.md`
- `docs/superpowers/specs/2026-10-01-review-screen-ux.md` §5, §6
- `docs/superpowers/specs/2026-10-04-price-comparison-dashboard-prd.md`
- `docs/decisions/2026-10-05-apresentacoes-conteudo-unidade-embalagem.md`
- `docs/reviews/2026-10-03-table-review.md`, `2026-10-05-presentations-columns-uniqueness-fks.md`,
  `2026-10-05-prd-v2-ux-validation.md` §7
- `docs/DECISIONS.md`
- `db/001_schema.sql` … `db/006_presentation_identifier_review_provenance.sql`
- `tests/smoke_test.sql`, `.github/workflows/ci.yml`

Nenhum dado de compra real, chave de acesso ou CPF consta neste documento.

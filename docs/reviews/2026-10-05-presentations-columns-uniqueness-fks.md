# Revisão — segmento 2: colunas, unicidade e FKs de presentations/products

**Status:** **PROPOSTA TÉCNICA** (`ddl_applied: false` na data desta revisão) · **implementada em
2026-10-05** por `db/005` (`ddl_applied: true`) — ver a nota de atualização abaixo
**Decisão de:** **Jonas** (dono da decisão) · **revisão técnica:** knuckles
**Data:** 2026-10-05
**Card:** `t_0d7430c1` (`TASK-DM-007`)
**Referência:**
[`docs/reviews/2026-10-03-table-review.md`](2026-10-03-table-review.md) (Pontos A/B/C e
"Próximo ponto da revisão"),
[`docs/decisions/2026-10-05-apresentacoes-conteudo-unidade-embalagem.md`](../decisions/2026-10-05-apresentacoes-conteudo-unidade-embalagem.md)
(4 decisões do segmento 1), [`docs/adr/0001`](../adr/0001-product-identity-and-presentations.md),
[`CONTEXT.md`](../../CONTEXT.md), [`db/001_schema.sql`](../../db/001_schema.sql)

> **Nota de atualização (2026-12-06).** O `ddl_applied: false` acima é o estado na data da
> proposta, não o estado atual. O DDL do `TASK-DM-009` aplicou o desenho em
> [`db/005_presentations_form_model.sql`](../../db/005_presentations_form_model.sql):
> `presentation_sources` (mapeamento por loja), `presentation_identifiers` (N GTINs por
> apresentação), `uk_presentations_form`, `products.ean` removido e `ck_presentations_sale_unit`
> revisto. A execução está registrada como implementada em
> [`docs/decisions/2026-10-05-ddl-apresentacoes-implementacao.md`](../decisions/2026-10-05-ddl-apresentacoes-implementacao.md)
> e em `docs/DECISIONS.md`. O corpo do parecer abaixo fica como está: é o raciocínio que
> produziu o desenho.

---

## 0. Escopo e o que este documento NÃO faz

Fecha, **como proposta**, as três perguntas que o segmento 1 deixou abertas: **colunas finais**,
**unicidade** e **FKs** de `presentations`/`products`, mais a **política de correção que preserve
a interpretação das compras históricas** (o "Depois" do próximo ponto da revisão).

**Não faz:** DDL, migração, alteração de `db/`, aceitação de ADR, commit ou push. Não altera
dado. A implementação é card próprio e depende de "go" explícito do Jonas. Nenhum dado de compra
real, chave de acesso ou CPF é transcrito aqui.

## 1. Estado verificado (2026-10-05, leitura direta do `home_shopper-db` canônico)

Confirmado por `psql` no container `home_shopper-db` (base `home_shopper`):

| Verificação | Resultado |
|---|---|
| `presentations` — colunas | **9**: `id`, `product_id`, `sale_unit`, `factor_base`, `description_raw`, `description_norm`, `match_key`, `store_id`, `created_at` |
| `presentations` — linhas | **393** |
| `products` — linhas | **384** |
| `line_items` — linhas | **573** |
| `presentations.store_id IS NULL` | **0** — as 393 são *store-scoped*; a linha "global" (NULL) **não existe hoje** |
| `products.ean IS NOT NULL` | **0** |
| `sale_unit` distintos | **11**: `UN`(243), `KG`(74), `Un`(33), `PC`(14), `pc`(10), `Kg`(7), `BJ`(4), `Gf`(4), `Am`(2), `Gl`(1), `La`(1) |
| Linhas violando `^[A-Za-z]{1,4}$` | **0** — a constraint legada ainda *passa* porque nenhum rótulo bruto real chegou à tabela; ela quebra na **próxima** descrição (`CX 10`, `c/N`, `FRASCO`) |
| `products` com >1 apresentação | **8** (um deles com 3) |
| Trigger em `presentations` | **nenhum** — correções de `factor_base` não são auditadas |
| `ck_presentations_sale_unit` / `ck_staging_lines_sale_unit` | o **mesmo** regex `^[A-Za-z]{1,4}$` nas duas tabelas |
| `uq_products_ean` | índice único parcial `WHERE ean IS NOT NULL` sobre `products.ean` |

## 2. Achado central: `presentations` funde duas coisas diferentes

O corpo do card trata "colunas, unicidade e FKs de `presentations`" como um ajuste aditivo.
A leitura do schema mostra que **não é**: a tabela guarda, na mesma linha, **(i) a forma comercial**
canônica (`product_id`, `factor_base`, unidade) e **(ii) o texto de origem da loja**
(`description_raw`, `description_norm`, `match_key`, `store_id`, `sale_unit` verbatim).

A **chave de unicidade atual prova o ponto**: `uk_presentations_product_key_store` é
`UNIQUE NULLS NOT DISTINCT (product_id, match_key, store_id)` — a chave é a **palavra**
(`match_key`), não a forma comercial. Consequência direta: quando uma loja nova escreve outra
descrição para a mesma forma, nasce **outra linha** com o mesmo `factor_base` — que é exatamente
o que o **Ponto A aprovado** proíbe: *"não duplicar a forma comercial apenas porque a descrição
mudou"*.

O argumento antigo a favor da fusão (ERD, "decisão 1": *"separar alias de fator duplicaria o dado
e deixaria os dois divergirem"*) **não se sustenta no modelo separado**: no desenho proposto o
`factor_base` vive **só** na forma; o mapeamento **não tem fator**. Não há dado duplicado nem
segundo lugar para divergir — a separação **remove** a duplicação em vez de criá-la.

**Recomendação (D-M1):** separar a forma comercial do texto de origem.

- `presentations` → **forma comercial** (canônica, independente de loja): conteúdo, embalagem,
  multipack, fator e unidade reconhecida.
- nova tabela **`presentation_sources`** → **mapeamento de origem**: a identificação que *uma*
  loja imprime (texto + unidade verbatim) apontando para a forma confirmada.

Isso é decisão de domínio (a ADR-0001 já a lista como aberta: *"se descrições e aliases por loja
devem ficar separados da apresentação comercial"*) — **precisa da aceitação do Jonas**. A
alternativa mínima (não separar e apenas acrescentar colunas) é registrada no §3.5.

## 3. Colunas finais propostas

### 3.1 `presentations` — a forma comercial

| Coluna | Tipo | Origem | Notas |
|---|---|---|---|
| `id` | UUID PK | existe | — |
| `product_id` | UUID NOT NULL | existe | FK produto |
| `content_kind` | enum `FIXED`/`VARIABLE`/`UNKNOWN` NOT NULL | decisão 1 | novo |
| `content_quantity` | NUMERIC NULL | decisões 1 e 3 | **coluna única** (ver §3.4) |
| `content_unit` | enum `base_unit` NULL | decisão 3 | reusa `UN`/`G`/`ML` |
| `container_type` | enum `cx`/`pc`/`pct`/`sc`/`lt`/`un` NULL | decisão 3 | novo |
| `multipack_quantity` | INT NULL | decisão 4 | agrupamento comercial; não é recipiente |
| `sale_unit_recognized` | enum controlado NULL | decisão 2 | camada reconhecida |
| `factor_base` | NUMERIC(14,6) NOT NULL | existe | `> 0` |
| `created_at` / `updated_at` | TIMESTAMPTZ | parcial | `updated_at` novo |

**Saem de `presentations`** (vão para o mapeamento): `description_raw`, `description_norm`,
`match_key`, `sale_unit` verbatim, `store_id`. `ck_presentations_sale_unit` (regex legada) é
**removida**; a unidade passa a ser o enum `sale_unit_recognized`, a validação do rótulo bruto
migra para o mapeamento (§3.2).

### 3.2 `presentation_sources` — o mapeamento de origem (nova)

| Coluna | Tipo | Notas |
|---|---|---|
| `id` | UUID PK | |
| `presentation_id` | UUID NOT NULL | FK → `presentations(id)` |
| `store_id` | UUID NULL | NULL = grafia global; hoje **nenhuma** linha global existe |
| `sale_unit` | TEXT NOT NULL | **verbatim** da nota; CHECK: apenas não-vazio |
| `description_raw` | TEXT NOT NULL | verbatim, sem substituições (Ponto C) |
| `description_search` | TEXT NOT NULL | representação **derivada única** de busca (Ponto C) |
| `match_key` | TEXT GENERATED STORED | chave de casamento (deriva de `description_search`) |
| `match_source` | enum `match_source` | rastro da confirmação (reusa o enum existente) |
| `reviewed` | BOOLEAN NOT NULL DEFAULT FALSE | a associação foi confirmada por humano |
| `created_at` / `updated_at` | TIMESTAMPTZ | |

**Ponto C resolvido por redução, não por soma:** hoje há **duas** versões derivadas
(`description_norm` e o `match_key` gerado dela). A proposta mantém **uma** representação de
busca (`description_search`) e **uma** chave derivada dela (`match_key`) — finalidades distintas,
sem a terceira cópia. `description_search` continua **não** sendo chave única global (Ponto C,
última linha), e a evidência (`description_raw`) preserva acentos.

### 3.3 `products` — sem coluna nova; `ean` sai

`products` mantém o que tem (`name`, `category_id`, `brand`, `base_unit`). O único ponto de
coluna é o `ean` — ver §3.4. Nenhum atributo de conteúdo/embalagem sobe para `products`: eles
são da apresentação (ADR-0001, regra 3).

### 3.4 GTIN: a lacuna nova, e onde ele passa a viver

**Problema.** O adicional aprovado (Open Food Facts) é **chaveado por GTIN**, mas não existe onde
gravar o GTIN por item comercial. `products.ean` é coluna **única no nível do produto** e está
`NULL` nas 384 linhas. A ADR-0001 §8 e o `CONTEXT.md` já dizem a regra: *"EAN é identificador do
item comercial... Apresentações de um mesmo produto podem ter identificadores diferentes"*. Ou
seja: **o GTIN pertence à apresentação, não ao produto** — e o `ean` único atual é o nível errado.

**Recomendação (D-M2):** criar **`presentation_identifiers`** (`id`, `presentation_id` FK,
`gtin` TEXT, `created_at`), com:

- `uk_presentation_identifiers_gtin` — **único global** sobre `gtin` (um GTIN identifica *um*
  item comercial; é global, diferente do código interno de loja);
- `ck_presentation_identifiers_gtin` — formato `^[0-9]{8,14}$` (GTIN-8/12/13/14). O dígito
  verificador **não** é expressável em regex: fica na validação de carga/revisão — o recorte
  brasileiro do Open Food Facts já mostrou **333 códigos** reprovando formato/DV, então a
  validação importa;
- **remover `products.ean`** e o índice `uq_products_ean` (coluna no nível errado, 0 linhas
  preenchidas). A tabela aceita N identificadores por apresentação, o caso que a coluna única não
  resolve.

Isso entrega o "onde gravar o resultado" que faltava para o caminho aprovado do Open Food Facts.
Continua valendo o teto verificado: **43,3%** entre linhas com código (202/467); as 106 linhas
reconstruídas são **código perdido**, nunca "sem código".

### 3.5 Alternativa mínima (se o Jonas não aceitar a separação)

Manter a tabela fundida e apenas somar colunas, aceitando explicitamente o custo: a mesma forma
comercial duplicada por loja, `factor_base` repetido em cada linha, e a unicidade continuando
ancorada na palavra (`match_key`) em vez da forma. **Não recomendado** — contraria o Ponto A.

## 4. Unicidade proposta

| Tabela | Chave | Definição |
|---|---|---|
| `presentations` | `uk_presentations_form` | `UNIQUE NULLS NOT DISTINCT (product_id, sale_unit_recognized, content_kind, content_quantity, content_unit, container_type, multipack_quantity)` |
| `presentations` | `uk_presentations_id_product` | **mantida** — alvo da FK composta de `line_items`/`staging_lines` |
| `presentation_sources` | `uk_presentation_sources_store_key` | `UNIQUE NULLS NOT DISTINCT (store_id, match_key)` |
| `presentation_identifiers` | `uk_presentation_identifiers_gtin` | `UNIQUE (gtin)` |

Racional:

- A chave da forma **não inclui `store_id`** — a forma é independente de loja. `NULLS NOT
  DISTINCT` (PostgreSQL 15+, já usado em `uk_products_name_brand`) trata `content_quantity NULL`
  como valor, para que `UNKNOWN`/`VARIABLE` não gerem linhas duplicadas.
- A chave do mapeamento é `(store_id, match_key)`: **uma grafia por loja aponta para uma única
  forma**. Várias grafias → mesma forma é permitido (é o objetivo do Ponto A). `store_id NULL`
  permanece como "grafia global", hoje não usada.
- GTIN é único **globalmente**, por isso a unicidade é só sobre `gtin`, não `(presentation_id,
  gtin)`.

## 5. FKs e integridade referencial

| Constraint | Alvo | ON DELETE |
|---|---|---|
| `fk_presentations_product` | `products(id)` | **CASCADE** (forma sem produto não existe) |
| `fk_presentation_sources_presentation` | `presentations(id)` | **CASCADE** |
| `fk_presentation_sources_store` | `stores(id)` | **CASCADE** |
| `fk_presentation_identifiers_presentation` | `presentations(id)` | **CASCADE** |
| `fk_line_items_presentation` (composta) | `presentations(id, product_id)` | **RESTRICT** (mantida) |
| `fk_staging_lines_presentation` (composta) | `presentations(id, product_id)` | **SET NULL** (mantida) |

**Ganho de coerência:** no modelo atual, `fk_presentations_store ... ON DELETE CASCADE` faz a
**forma comercial** morrer junto com a loja — mas o projeto compara **entre** lojas. No modelo
separado a loja é dona apenas do **mapeamento**; a forma (e o preço convertido) sobrevive. A FK
composta de `line_items`/`staging_lines` **não muda** — a forma continua sendo o alvo e o
`factor_base` continua sendo o único lugar com a conversão, então `compute_base_price` fica
intacto.

## 6. Política de correção que preserve a interpretação histórica

Fatos verificados que delimitam a política:

1. `line_items.base_price` é **armazenado**, calculado no insert por `tr_line_items_base_price` a
   partir de `presentations.factor_base`. **Não** há recomputação em massa.
2. Corrigir `presentations.factor_base` **não** toca em `line_items` — o histórico fica congelado
   com a interpretação da época. Isso é o comportamento desejado.
3. **Lacuna:** `presentations` **não tem trigger de auditoria** (confirmado: nenhum trigger). Uma
   correção de fator é, hoje, **invisível** — o histórico diverge do fator atual sem rastro.

**Proposta:**

- **Nunca** recomputar `base_price` histórico em massa (reescreveria a interpretação passada).
  Correção vale **para frente**.
- Tornar **auditável** a mudança de `factor_base`/`content_*`/`container_type` da forma: ou
  estender `write_audit_entry` a `presentations` (só para esses campos), ou tornar o fator
  **imutável** e corrigir criando uma **nova forma** — as linhas antigas continuam na forma
  antiga, as novas apontam para a nova. A escolha entre as duas é técnica e fica para o card de
  implementação; a exigência é: **correção de fator deixa rastro**.
- Corrigir um **mapeamento** errado (linha foi para a forma errada) é re-apontar a linha e
  recomputar **aquela** linha, explicitamente e auditado — nunca um `UPDATE` silencioso em massa.
- Registrado o limite: as linhas já carregadas foram inseridas **direto na camada confiável**
  (`staging_*` zerado), sem revisão prévia. A política vale igualmente para elas; nenhuma
  reescrita retroativa é autorizada por este documento.

## 7. Decisões que dependem do Jonas

| # | Questão | Opções | Recomendação técnica |
|---|---|---|---|
| **J1** | Separar forma comercial do mapeamento (D-M1) | (A) separar; (B) manter fundida | **(A)** — é o que o Ponto A aprovado exige; (B) fica registrada em §3.5 |
| **J2** | Onde vive o GTIN (D-M2) | (A) tabela `presentation_identifiers` + remover `products.ean`; (B) `presentations.ean` único; (C) manter em `products` | **(A)** — GTIN é do item comercial, admite N por apresentação |
| **J3** | `content_kind` NOT NULL sobre 393 linhas populadas | (a) `DEFAULT 'UNKNOWN'` + NOT NULL de uma vez; (b) backfill por parsing antes de NOT NULL; (c) duas etapas | **(a)** + funil de revisão: `UNKNOWN` é valor honesto para "ainda não interpretado"; (b) viola "não inventar"; (c) equivale a (a) com refinamento posterior |
| **J4** | Unidade reconhecida na forma, verbatim no mapeamento | (A) `sale_unit_recognized` na forma; (B) no mapeamento | **(A)** — a forma tem **uma** semântica de venda; o rótulo muda por loja |

**Ponto 2 do corpo do card (coerência de `content_quantity`), resolvido tecnicamente:** a decisão
1 e a decisão 3 não criam duas colunas. Existe **uma** dupla `content_quantity` + `content_unit`
(§3.4), com `content_unit` reusando o enum `base_unit`; `ck_presentations_content` amarra
"quantidade não nula **se e somente se** `content_kind = 'FIXED'`". `container_type` (recipiente)
e `multipack_quantity` (agrupamento) são **ortogonais** — não duplicam `content_quantity`.

## 8. Achados fora do escopo estrito deste card (registrados, não decididos)

1. **`staging_lines.ck_staging_lines_sale_unit` tem o mesmo regex legada `^[A-Za-z]{1,4}$`.**
   Como a extração conservadora de multipack (decisão 4) lê rótulos como `CX 10` e `c/N`, o
   **capture** rejeitará a linha antes da revisão — hoje `staging_lines` está vazia, então o
   problema ainda não apareceu. A mesma revisão da constraint precisa alcançar `staging_lines`.
   (`docs/reviews/2026-10-03` Ponto B: *"sem transformar uma tabela fiscal em validação
   universal"*.)
2. **Material, tampa e selo** não entram como colunas — `container_type` cobre a parte exigível;
   a proposta de UX não é contrato de colunas (Ponto próximo, §"Material...").
3. **Atualizar `docs/DECISIONS.md`** com o link deste documento é decisão do coordenador — este
   card toca **um único arquivo**.

## 9. Convenções que a implementação terá de respeitar

`snake_case` minúsculo, identificadores em inglês, tabelas no plural; **toda constraint
nomeada** (`pk_`/`fk_`/`uk_`/`ck_` — a CI falha se não seguir); dinheiro `NUMERIC`; `base_unit` só
`UN`/`G`/`ML`; nome de loja em ASCII; descrição de produto verbatim; 3NF; `user_id` em toda tabela
de negócio, **ausente** do catálogo. Este documento **não aplica nada disso**.

## 10. Esboço ilustrativo (NÃO aplicado — não executar)

```sql
-- ILUSTRATIVO. NÃO APLICADO. Depende de J1..J4 e de "go" explícito.
-- enum content_kind AS ENUM ('FIXED','VARIABLE','UNKNOWN');
-- enum container_type AS ENUM ('cx','pc','pct','sc','lt','un');
-- enum sale_unit_recognized AS ENUM (...);   -- vocabulário controlado, a definir

ALTER TABLE presentations
  ADD COLUMN content_kind          content_kind           NOT NULL DEFAULT 'UNKNOWN',
  ADD COLUMN content_quantity      NUMERIC,
  ADD COLUMN content_unit          base_unit,
  ADD COLUMN container_type        container_type,
  ADD COLUMN multipack_quantity    INTEGER,
  ADD COLUMN sale_unit_recognized  sale_unit_recognized,
  ADD CONSTRAINT ck_presentations_content CHECK (
        (content_kind = 'FIXED' AND content_quantity IS NOT NULL)
     OR (content_kind <> 'FIXED' AND content_quantity IS NULL)),
  ADD CONSTRAINT ck_presentations_multipack CHECK (
        multipack_quantity IS NULL OR multipack_quantity > 1);
-- + presentation_sources, presentation_identifiers; -- remover products.ean; -- remover
--   ck_presentations_sale_unit e mover o CHECK "não-vazio" para presentation_sources.sale_unit.
```

## 11. Limites deste registro

Só documentação. Nenhum DDL, migração ou alteração de dado foi executado; `db/` está intocado;
nenhum commit. A implementação é card próprio e depende do "go" do Jonas e das decisões J1–J4.
Nenhum dado pessoal, chave de acesso ou CPF consta aqui.

# Integração do conserto do presentation órfão como `db/014` (TASK-DM-028)

**Status:** branch pronto e provado; **PR [#6](https://github.com/Jklimaitis/home_shopper/pull/6)
aberto contra a `main`**. O merge não é do implementador. O
[#5](https://github.com/Jklimaitis/home_shopper/pull/5), aberto antes do merge do #4 e com base no
branch já mergeado dele, foi fechado em favor do #6 — mesmo conteúdo.
**Card:** `t_81b0f365` (`TASK-DM-028`), board `home_shopper`
**Branch:** `home_shopper/t_81b0f365-renumerar-db014-presentation-requires-product` (head `d44ef1d`;
o branch de dispatcher, `home_shopper/t_81b0f365-task-dm-028-renumerar-db-009-do-conserto`, ficou
no ponto pré-rebase)
**Base:** `main` em `19015a2`. O card começou sobre o branch do **PR #4**
(`home_shopper/t_21ea9537-task-dm-026-integrar-as-7-migracoes-renu`, head `b6689af`), porque a
cadeia `007`–`013` precisava estar presente para a prova; o **PR #4 foi mergeado na `main` em
2026-10-06 03:26Z**, durante o card, e o branch foi rebaseado para a `main` com o mesmo conteúdo
(mesmo tree object `c358ea44`). A dependência do #4 está satisfeita.
**Origem trazida:** `wt/t_29d45427` `c391e9c` (`feat: forbid a presentation link without its product`)
**Data:** 2026-10-06

> **NOTA DE RENUMERAÇÃO (2026-10-06, depois deste relatório).** O PR #8 mergeou o
> `db/014_price_variation_columns.sql` na `main` (`661e9ba`, 04:44Z) **enquanto o PR #6
> estava aberto**, e `014` passou a estar ocupado. O arquivo deste relatório foi
> renumerado `db/014_staging_presentation_requires_product.sql` →
> **`db/015_staging_presentation_requires_product.sql`** (só o número: cabeçalho
> `part 14` → `part 15`, o parágrafo de numeração e as duas mensagens de runtime). Todas
> as menções a `db/014` abaixo são **históricas** e referem-se a este mesmo arquivo, que
> hoje é `db/015`; o `db/014` vigente é a migração de variação de preço. Decisão e prova:
> [`docs/decisions/2026-10-06-renumeracao-db014-db015.md`](../decisions/2026-10-06-renumeracao-db014-db015.md).

---

## 1. O que o branch carrega

Um cherry-pick de `c391e9c`, com dois ajustes de integração:

| # | Arquivo | O que mudou |
|---|---|---|
| 1 | `db/014_staging_presentation_requires_product.sql` (hoje `db/015_staging_presentation_requires_product.sql`, ver a nota acima) | **novo**; é o `db/009_staging_presentation_requires_product.sql` de `wt/t_29d45427`, renumerado. DDL byte a byte idêntico fora dos rótulos |
| 2 | `tests/smoke_test.sql` | **+132 linhas**: o bloco do conserto, renumera de `N5` para `N7` |
| 3 | `docs/decisions/2026-10-05-renumeracao-migracoes-db.md` | o hotspot `db/009` passa a registrado como resolvido |
| 4 | `docs/operations/2026-10-05-integracao-migracoes-dm026.md` | idem, apontando para este documento |

O `db/008_review_state.sql` **não** foi trazido: é byte a byte idêntico nos dois branches
(`md5 c53fdfd871760ff209701f787a13261c` conferido de novo no momento do cherry-pick), e o
PR #4 já o publica.

## 2. Os dois conflitos que a renomeação sozinha não resolvia

1. **Nome da migração.** `wt/t_29d45427` publicava `db/009_staging_presentation_requires_product.sql`;
   o PR #4 usa `db/009` para `catalog_write_requests.sql` e vai até `013`. O conserto passou a
   `db/014`. Referências internas ao próprio número atualizadas: cabeçalho (`part 9` → `part 14`),
   o parágrafo que justifica a numeração e as duas mensagens de runtime
   (`RAISE EXCEPTION` da guarda e `RAISE NOTICE` da limpeza). Nenhuma referência órfã a `db/009`
   resta no arquivo — a única menção é a que explica a colisão resolvida.
2. **Rótulo `N5` duplicado no `tests/smoke_test.sql`.** Os dois branches inserem um bloco na
   mesma âncora (depois do `N4`, antes do `N2`): o PR #4 com o intake de escrita no catálogo e o
   conserto com o link de apresentação. O cherry-pick conflita em `tests/smoke_test.sql`; o
   arquivo foi reconstruído como **PR #4 + inserção pura** (o `diff` contra o PR #4 é só
   `987a988,1119`) com o bloco do conserto em **`N7`** — `N4`/`N5`/`N6` já estavam tomados na
   ordem do `db/`.

## 3. Prova 1 — cadeia limpa `db/001`…`db/014` em base descartável

Container `hs-dm028` (`postgres:16-alpine`), banco `chain` novo. Os 14 arquivos aplicados **na
ordem, com `ON_ERROR_STOP=1`**: `14/14 ok`, zero erro.

```
tables=20  views=8  indexes=67  triggers(non-internal)=15  enums=8  constraints=118  functions=77
```

`tests/smoke_test.sql` (a CI exige ≥5 blocos `RESULT: PASS` e ≥20 `PASS`):

```
blocks(RESULT: PASS) = 12      (A2, R1, R3, R4, R5, N1, N3, N4, N5, N6, N7, N2)
PASS                 = 84
FAIL                 = 0
psql erros           = 0
```

Antes deste card, o mesmo `smoke_test.sql` (sem o bloco) media 11 blocos / 76 PASS — o `N7`
acrescenta 1 bloco e 8 linhas `PASS` (6 asserções em `NOTICE`, o `RESULT: PASS` e a linha da
tabela). As 6 asserções do `N7` passam, incluindo a tabela final
(`needs_product_ck=1`, `repair_trigger=1`, `PASS`).

`tests/orphan_visibility_test.sql`: **49/49 PASS** (a linha `TOTAL` do próprio arquivo),
zero `FAIL`, `exit 0`. O `db/014` não acrescenta asserção a esse arquivo.

**0 constraint sem nome** — query exata do `ci.yml` (`conname !~ '^(pk|uk|ck|fk)_'`), base
`chain` e base `real`, ambas com resultado vazio.

### Idempotência

O conserto é escrito para ser re-aplicável: `db/014` roda duas vezes seguidas sem erro (guarda
e limpeza viram no-op; trigger e CHECK são drop-if-exists/recreate). O mesmo vale para `db/011`.
O resto da cadeia (`001`–`010`, `012`, `013`) **não** é re-aplicável — são `CREATE TABLE`/`CREATE
TYPE` simples, comportamento pré-existente e não alterado por este card; a CI aplica a cadeia uma
vez, em banco vazio. Não confundir "a cadeia aplica limpa em base vazia" com "todo arquivo é
idempotente".

### Controle negativo — o bloco `N7` reprova sem o `db/014`

Numa base com `db/001`…`db/013` e **sem** o `db/014`, o mesmo `smoke_test.sql` dá:

```
N7 product delete leaves no orphan     : FAIL
N7 presentation delete leaves no link  : PASS
N7 no half link survives anywhere      : FAIL
N7 contradictory direct write refused  : FAIL
N7 unlinked line stays PENDING         : PASS
N7 NO_MATCH recordable after unlink    : FAIL
N7 RESULT: FAIL      (tabela: needs_product_ck=0 repair_trigger=0 -> FAIL)
blocks(RESULT: PASS) = 11
```

Ou seja: o bloco é um teste de verdade do conserto, não uma asserção que passaria de qualquer
forma.

### Caminho de limpeza exercitado com órfão real

Na base `001`…`013` foi criado um órfão de verdade (produto → apresentação → linha ligada, depois
o `DELETE` do produto sob as duas FKs `SET NULL`). Aplicando o `db/014`:

```
NOTICE:  db/014: clearing the orphaned presentation_id of 1 staging line(s) whose
         product is gone. First ids: 7f25bf5a-252e-44b7-96bd-75f32c81928f
```

Órfãos antes `1`, depois `0`; a segunda aplicação não emite `NOTICE` nem erro; a linha continua
`PENDING` (o estado que o `db/008` atribui a uma linha não decidida).

## 4. Prova 2 — a cadeia sobre o clone dos dados reais

`pg_dump` do canônico `home_shopper-db` (`--no-owner --no-privileges`) restaurado no banco `real`
do container descartável. O clone reproduz o canônico: `16 tabelas / 5 views / 53 índices / 11
triggers / 7 enums / 80 constraints / 74 funções`, `products=384`, `presentations=384`,
`line_items=573`, `purchase_notes=15`, `users=1`, `stores=7`.

Depois de aplicar `db/007`…`db/014` **sobre esses dados**: `20 / 8 / 67 / 15 / 8 / 118 / 77`, e
as contagens de linha inalteradas. O `db/014` **não emitiu `NOTICE`** (não havia órfão para
limpar) e nenhuma linha mudou. A comparação não é por contagem apenas — é por impressão digital
de conteúdo, `md5(string_agg(t::text, '' ORDER BY t::text))` por tabela, antes e depois:

```
users|1|f7eb28541aa7409b7b1772820c066210          (idêntico antes/depois)
stores|7|2d29b253b1a566f3bf022d630343097a
categories|0|d41d8cd98f00b204e9800998ecf8427e
products|384|91651e4022f2d208039d7741b06a0b6f
presentations|384|f439f4d78d1dd8de438a509aeded887b
line_items|573|cc6e7373e7815e719ca35e6bdc530d16
purchase_notes|15|ff40a8aafaceb43b0b90903f7f72ba91
price_refs|0|d41d8cd98f00b204e9800998ecf8427e
```

`diff` antes×depois: **IDENTICAL — nenhuma linha mudou**. Em particular `db/012` (CHECK de
formato + índice único `lower(email)`) aplicou sobre o `users` existente sem falhar nem apagar
nada.

## 5. Prova 3 — canônico intocado

Todas as leituras ao canônico foram `psql -tAc` e `pg_dump` (somente leitura). Nenhum `psql` que
escreva rodou em `home_shopper`.

| | antes do card | depois da prova |
|---|---|---|
| tabelas / views | 16 / 5 | 16 / 5 |
| índices / triggers / enums / constraints | 53 / 11 / 7 / 80 | 53 / 11 / 7 / 80 |
| products / line_items / purchase_notes / users | 384 / 573 / 15 / 1 | 384 / 573 / 15 / 1 |
| `catalog_write_requests`, `retention_policy`, `staging_lines.review_state` | ausentes (0/0/0) | ausentes (0/0/0) |

As três últimas linhas provam que o canônico ainda estava exatamente em `db/001`…`db/006` no
momento da prova: nenhuma migração do PR #4 nem o `db/014` tinha chegado lá **por este card**.

**O que mudou depois, e não foi este card:** às 03:26Z o **PR #4 foi mergeado na `main`**, e nas
leituras seguintes (a mesma hora) o canônico já aparecia com `db/007`–`013` aplicadas —
`20 tabelas base / 8 views`, `retention_policy` com 7 linhas, `category_attributes` e
`catalog_write_requests` presentes. Outro processo aplicou isso; todas as operações deste card no
canônico foram `psql -tAc` e `pg_dump` de leitura, e a prova de escrita rodou só nos containers
descartáveis `hs-dm028`. O estado observado no fim do card:

```
canonical: 20 tabelas base / 8 views / 67 índices / 14 triggers / 8 enums / 117 constraints / 76 funções
           retention_policy=7   category_attributes=0   catalog_write_requests=0   price_refs=0
ck_staging_lines_presentation_needs_product = 0   (db/014 ausente, correto: não mergeado)
tr_staging_lines_presentation_link         = 0
```

O delta contra a cadeia provada é exatamente os três objetos que o `db/014` acrescenta: `+1`
constraint, `+1` trigger, `+1` função (118 / 15 / 77 na prova).

Ou seja: o canônico está em `db/001`…`013` e **falta o `db/014`** — que é exatamente o que este PR
entrega, a ser aplicado pelo dono depois do merge.

`python3 scripts/guard_dados_sensiveis.py` → `guard: OK -- 87 arquivo(s) verificado(s), nenhum
dado pessoal` (exit 0).

## 6. Observações para o próximo card

- **`tests/smoke_test.sql` exige base de fixture limpa.** O fixture usa `(SELECT id FROM users)` e
  `(SELECT id FROM stores)` sem `LIMIT`, então rodá-lo num banco que já tem mais de um usuário
  aborta com `more than one row returned by a subquery used as an expression`. Não é regressão do
  schema — é pré-condição do arquivo. A CI e as provas acima rodam em banco vazio.
- **O conserto não é acoplado ao `price_refs`.** `db/014` só toca `staging_lines` (trigger, CHECK,
  limpeza). Não interfere no `TASK-DM-027`.
- **Dependência de merge — satisfeita.** O PR #4 foi mergeado na `main` (`19015a2`) às 03:26Z
  durante este card, e o branch já está rebaseado sobre a `main`; o `db/014` depende do
  `db/008`/`db/009` do #4 (`ck_staging_lines_no_match`, `ck_staging_lines_review_state_reviewed`),
  que agora estão na `main`.

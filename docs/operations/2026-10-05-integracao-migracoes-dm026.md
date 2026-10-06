# Integração das 7 migrações — prova da cadeia e plano dos PRs (TASK-DM-026)

**Status:** branch pronto e provado; **push autorizado pelo coordenador na revisão rodada 1
(2026-10-05)** — PR único de integração **#4** aberto contra `main`
(https://github.com/Jklimaitis/home_shopper/pull/4, ver §6). Falta só o merge, que é do
coordenador/dono.
**Card:** `t_21ea9537` (`TASK-DM-026`), board `home_shopper`
**Branch:** `home_shopper/t_21ea9537-task-dm-026-integrar-as-7-migracoes-renu`
**Base:** `main` em `97eb926` (só `db/001`–`db/006`)
**Data:** 2026-10-05
**Renumeração:** ver [`docs/decisions/2026-10-05-renumeracao-migracoes-db.md`](../decisions/2026-10-05-renumeracao-migracoes-db.md)

---

## 1. O que o branch carrega

Sete migrações, cada uma **cherry-pickada do branch de origem** (nenhum branch de origem foi
reescrito), mais duas correções já aprovadas em cards próprios:

| # | Arquivo | Card | Origem (SHA) |
|---|---|---|---|
| 1 | `db/007_category_attributes_and_category_rules.sql` | DM-013 + DM-014 | `t_ef43daab` `f92d60c` (inclui `b096824`) |
| 2 | `db/013_price_refs_sample_count.sql` | DM-019 | `t_28b23f68` `d6fd9b7`, **renumerado de `007`** |
| 3 | `db/008_review_state.sql` | DM-015 | `t_eb450b0d` `4d29fd6` |
| 4 | `db/009_catalog_write_requests.sql` | DM-016 | `t_8c422349` `60be2e1` |
| 5 | `db/010_retention_policy.sql` | DM-017 | `t_cff624c8` `d7624d5` (inclui `6c06b56`) |
| 6 | `db/011_orphan_visibility.sql` | DM-021 + DM-021b | `wt/t_a736b00e` `72397a0` (inclui `2af260d`) |
| 7 | `db/012_users_email_constraints.sql` | DM-022 | `t_92de44f3` `1e39cf0` |

`db/013_price_refs_sample_count.sql` é **byte a byte** o arquivo do branch de origem; mudou
só o nome e as referências de caminho em `docs/operations/price-refs-batch.md`,
`scripts/load_price_refs.py` e `tests/test_load_price_refs.py`.

## 2. Prova 1 — cadeia limpa em base descartável

Container `hs-t026` (`postgres:16-alpine`), banco `chain` novo. `db/001`…`db/013`
aplicados **na ordem, com `ON_ERROR_STOP=1`**: os 13 arquivos OK, nenhum erro.

```
tables=20  views=8  indexes=67  triggers=22  enums=8  constraints=117  functions=76
```

`tests/smoke_test.sql` (CI exige ≥5 blocos `RESULT: PASS` e ≥20 `PASS`):

```
blocks(RESULT: PASS) = 11      (A2, R1, R3, R4, R5, N1, N3, N4, N5, N6, N2)
PASS                 = 76
FAIL                 = 0
psql erros           = 0
```

As asserções em tabela imprimem `PASS` nas 15 linhas (A1, A3, A4 ×4, A8, A9, A10, N1,
N3, N4, N5, N6, N2). `tests/orphan_visibility_test.sql` (DM-021/DM-021b): **49/49 PASS**,
`exit 0`.

## 3. Prova 2 — a cadeia sobre o clone dos dados reais

`pg_dump` do canônico `home_shopper-db` (695 KB, `--no-owner --no-privileges`) restaurado
no banco `real` do container descartável. Antes das migrações novas o clone reproduz o
canônico exatamente: `16 tabelas / 5 views / 53 índices / 18 triggers / 7 enums / 80
constraints`, `products=384`, `line_items=573`, `purchase_notes=15`, `users=1`.

Depois de aplicar `db/007`…`db/013` **sobre esses dados**:

```
tables=20  views=8  indexes=67  triggers=22  enums=8  constraints=117
products=384  line_items=573  purchase_notes=15  users=1     (inalterados)
```

Idêntico às contagens da cadeia limpa, e **nenhuma linha de dado foi tocada**. Em
particular `db/012` (CHECK de formato + índice único `lower(email)`) aplicou sobre o
`users` existente: **1 linha, `jonas@example.com`, sem duplicata case-insensitive** — o
índice `uq_users_email_ci` não falhou e nenhum dado de usuário foi apagado ou corrigido.

## 4. Prova 3 — canônico intocado

Contagens lidas no canônico **antes** (início do card) e **depois** de toda a prova:

| | antes | depois |
|---|---|---|
| tabelas | 16 | 16 |
| views | 5 | 5 |
| índices | 53 | 53 |
| triggers | 18 | 18 |
| enums | 7 | 7 |
| constraints | 80 | 80 |
| products / line_items / purchase_notes / users | 384 / 573 / 15 / 1 | 384 / 573 / 15 / 1 |

Todos os acessos ao canônico foram de leitura (`psql -tAc`, `pg_dump`). Nenhum `psql`
que escreva rodou em `home_shopper`.

`python3 scripts/guard_dados_sensiveis.py` → `guard: OK -- 86 arquivo(s) verificado(s),
nenhum dado pessoal` (exit 0).

## 5. Conflitos que só aparecem na integração (resolvidos aqui)

1. **Dois `db/007`** → renumerado para `db/013` (ver a decisão).
2. **Três blocos `N4` no `tests/smoke_test.sql`.** DM-015, DM-016 e DM-017 inserem um
   bloco na mesma âncora (depois do `N3`, antes do `N2`) e os três o chamaram de `N4`.
   Renumerados na ordem do `db/`: **N4** (008, review_state), **N5** (009, write
   requests), **N6** (010, retenção). Referências em
   `docs/decisions/2026-10-05-escrita-catalogo-global.md` (N5) e
   `docs/lgpd/retention-policy.md` (N6) atualizadas.
3. **`tests/orphan_visibility_test.sql` × `db/008`.** O fixture insere uma linha de
   `staging_lines` com `reviewed = TRUE` e sem `presentation_id`. Antes do `db/008` isso
   era válido; com `ck_staging_lines_review_state_reviewed` a linha é inválida e o
   arquivo de teste **abortava inteiro**. O próprio comentário do fixture diz o intento
   ("no reviewed form matched this line"), então o valor passou a `FALSE` (o estado que o
   `db/008` atribui a uma linha não decidida). `tests/smoke_test.sql` não é afetado — o
   `db/008` já provê o bloco `N4`.
4. **Cabeçalho do ERD e contagens do README** descreviam `db/001`–`db/006` e chamavam o
   `db/007` de "unapplied". Atualizados para a cadeia `db/001`–`db/013` com as contagens
   medidas. O **corpo mermaid** do ERD continua no recorte `db/001`–`db/006` (dito no
   próprio cabeçalho); estender o diagrama é trabalho de `TASK-DM-013`, não deste card.

## 6. Plano dos PRs

**Recomendação: um único PR com o branch de integração.** As sete migrações só produzem o
estado provado **juntas**: os três branches que mexem em `tests/smoke_test.sql` colidem
entre si (item 5.2) e o fixture do item 5.3 só é válido com o `db/008` presente. Sete PRs
sequenciais reabririam exatamente esses conflitos um a um, e nenhum PR intermediário
poderia exibir a cadeia `db/001`–`013` aplicando limpa.

**Decisão do coordenador — `Robotinik`, 2026-10-05 (revisão rodada 1 do card `t_21ea9537`):
PR único ratificado.** A leitura literal de "7 PRs na ordem 1→7" fica **superada** por esta
decisão; o mapa migração→SHA abaixo é preservado para rastreio. O push foi autorizado na
mesma rodada; o **merge não é do implementador** — o card abre o PR e para (precedente do
PR #3 / DM-016).

- **PR único — #4** — head `home_shopper/t_21ea9537-task-dm-026-integrar-as-7-migracoes-renu`,
  base `main` — https://github.com/Jklimaitis/home_shopper/pull/4. Título:
  `feat: integrate the 7 approved migrations, renumber price_refs_sample_count to db/013 (TASK-DM-026)`.
  Corpo: §1–§5 deste documento.

O branch de integração é uma **cadeia linear**; se algum dia for preciso fatiar, cada PR
seria um prefixo dela, apontando o head para o commit de fechamento da migração
correspondente:

| PR | Migração | Head (nesta cadeia) |
|---|---|---|
| 1 | `db/007_category_attributes_and_category_rules` | commit de `f92d60c` (DM-013 + DM-014) |
| 2 | `db/013_price_refs_sample_count` | commit da renumeração |
| 3 | `db/008_review_state` | commit de `4d29fd6` |
| 4 | `db/009_catalog_write_requests` | commit de `60be2e1` |
| 5 | `db/010_retention_policy` | commit de `d7624d5` |
| 6 | `db/011_orphan_visibility` | commit de `72397a0` |
| 7 | `db/012_users_email_constraints` | commit de `1e39cf0` |
| 8 | `db/015_staging_presentation_requires_product` (era `db/014` até 2026-10-06) | `c391e9c` de `wt/t_29d45427`, renumerado e com o bloco `N7` (TASK-DM-028) |

Cada um com o SHA de origem, o resultado da prova (§2–§4) e o conflito que ele resolve, no
corpo do PR. Os commits de fixup (renumeração, rótulos N5/N6, fixture do órfão, contagens)
entram no PR que os torna necessários.

## 7. Hotspots e pendências registrados

- **`db/009` futuro — resolvido.** O card `t_29d45427` (done) publicava
  `db/009_staging_presentation_requires_product.sql`, que colidia com
  `db/009_catalog_write_requests.sql`. O `TASK-DM-028` (`t_81b0f365`) integrou o conserto
  como `db/014_staging_presentation_requires_product.sql`, renumerou o bloco do smoke de
  `N5` para `N7` e não trouxe o `db/008` (byte a byte idêntico). Prova da cadeia
  `001`–`014` em `docs/operations/2026-10-06-integracao-db014-conserto-orfao.md`; o PR #6 nasceu
  direto da `main` depois que o #4 foi mergeado (03:26Z).
  **Segunda renumeração (2026-10-06): `014` → `015`.** O `db/014` foi ocupado em `main` por
  `db/014_price_variation_columns.sql` (PR #8, `661e9ba`, 04:44Z) com o PR #6 ainda aberto;
  o conserto de órfão passou a `db/015`. A prova da cadeia final (`001`–`014` da `main` +
  `db/015`) e a decisão estão em
  `docs/decisions/2026-10-06-renumeracao-db014-db015.md`.
- **PR #3 já aberto** para `home_shopper/t_8c422349-task-dm-016-…` (DM-016 isolado). Fica
  superseded pelo PR de integração (o branch dele não tem os rótulos N5 nem a resolução
  do fixture do órfão). Fechar ou rebasear é decisão do coordenador.
- **Popular `price_refs` no canônico** continua passo separado, card `t_84eb57e7`, só com
  go do Jonas. Nada deste card escreveu no canônico.

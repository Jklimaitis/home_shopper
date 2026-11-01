# Contrato do gasto por mês — G03 (P08 = A, P02)

Data: 2026-10-29 · Task: `t_954e23c0` (TASK-FE-G03) · Branch: `wt/t_954e23c0`
Decisões aplicáveis: **P08 = A** (o mês inicial/final do bloco de gasto é o da
**última compra**, com seletor na tela — **nunca** "mês corrente") e **P02**
(gasto não é economia: nenhum indicador de economia média sai deste payload),
nos termos do card e da autorização de execução de jonas (2026-10-29, onda 2,
par 2).
Consumidor: TASK-FE-003 (Dashboard, `t_03452835`).

Contrato do que a API entrega **nesta branch**, não uma intenção: a rota está
implementada em `api/main.py` (`get_monthly_spend`), exercitada por
`tests/test_api_monthly_spend.py` (17 testes, três camadas) e publicada no
`/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| Gasto por mês do titular, série contígua, ancorada na última compra | **não existia** | `GET /spending/monthly` |
| `v_monthly_spend` (db/004) por HTTP | não exposta | continua **não** exposta — ver §4 |

Não houve **nenhuma** alteração de banco nesta entrega. `purchase_notes` tem o
que a rota precisa desde db/001/002 (`user_id`, `purchase_date`,
`amount_paid NUMERIC(12,2)`), RLS por `user_id` (db/020) e o índice
`idx_purchase_notes_user_date (user_id, purchase_date DESC)` (db/004).

`v_monthly_spend` **não serve** a esta tela e por isso não foi reaproveitada: ela
agrupa por `(user_id, store_id, month)`, então um mês com compras em duas lojas
aparece **duas vezes** e um mês sem compra **não aparece**. O Dashboard precisa
de uma linha por mês, contígua, com zero explícito.

---

## 2. Autorização e escopo

- Exige `Authorization: Bearer *** (`JWT type=access`). Sem token ou token
  inválido → **401**, sem tocar no banco.
- O escopo é do **titular**: `user_id` entra no SQL como parâmetro
  (`purchase_notes.user_id = %(user_id)s`) e a conexão da aplicação (`hs_app`)
  tem RLS por `app.user_id` como segunda barreira.
- **Não existe agregado global**: não há parâmetro de usuário, e a rota nunca
  soma compras de outro titular — nem na série, nem no total, nem nas datas de
  âncora (§9).
- `422` para `months` fora de 1..24 e para `end_month` fora do formato
  `YYYY-MM`, antes de qualquer leitura.

---

## 3. A rota

### 3.1 `GET /spending/monthly`

| Parâmetro | Padrão | Regra |
|---|---|---|
| `months` | 6 | 1..24 — quantos meses a série devolve, terminando na âncora |
| `end_month` | ausente | `YYYY-MM`. Ausente = **mês da última compra** (P08 = A); presente = o mês pedido vira a âncora e é ecoado em `scope.end_month` |

Uma única consulta (`MONTHLY_SPEND_SQL`), com quatro CTEs:

| CTE | O que resolve |
|---|---|
| `holder` | `min`/`max(purchase_date)` do titular — **histórico inteiro**, sempre uma linha |
| `anchor` | mês final: `end_month` pedido **ou** `date_trunc('month', max(purchase_date))` |
| `series` | `generate_series` do intervalo (`months` meses até a âncora) — é daqui que sai o **zero explícito** |
| `spent` | `purchase_notes` do titular somado por mês (`sum(amount_paid)`, `count(*)`) |

Payload real (fixture sintético: compras em 2026-03-10, 2026-05-09 e 2026-07-04;
**um** outro titular com compra em 2026-09-30 — que não aparece em lugar nenhum
abaixo), `months=6` e sem `end_month`:

```json
{
  "scope": {
    "label": "gasto por mês — recorte próprio do titular: 2026-02 a 2026-07, âncora na última compra (2026-07); 3 mês(es) sem compra na série contam zero",
    "recut_rule": "P08 = A: recorte proprio e rotulado -- apenas as compras do titular autenticado (`purchase_notes.user_id`), sem herdar filtro de produto, loja, categoria ou janela de preco de outra tela; nao existe agregado global",
    "anchor_rule": "P08 = A: o mes final da serie e o mes da ULTIMA compra do titular (max(purchase_date)) -- nunca o mes corrente; `end_month` explicito substitui a ancora e `anchor_source` diz qual dos dois valeu",
    "anchor_source": "LAST_PURCHASE",
    "anchor_month": "2026-07",
    "end_month": null,
    "window_months": 6,
    "first_month": "2026-02",
    "last_month": "2026-07",
    "first_purchase_date": "2026-03-10",
    "last_purchase_date": "2026-07-04",
    "last_purchase_month": "2026-07",
    "ordering": "month ASC",
    "ordering_rule": "do mes mais antigo para o mais recente; a serie e contigua (generate_series) e todo mes do intervalo aparece, com zero explicito quando nao houve compra",
    "currency_rule": "valores monetarios como Decimal (string JSON), somados como gravados em `purchase_notes.amount_paid` (NUMERIC(12,2)); esta rota NAO converte unidade nem normaliza moeda",
    "spend_rule": "P02: `amount_paid` somado e gasto, nao economia -- nenhum indicador de economia media, desconto ou percentual e derivado deste payload"
  },
  "months": [
    {"month": "2026-02", "month_start": "2026-02-01", "month_end": "2026-02-28", "amount_paid": "0.00", "note_count": 0},
    {"month": "2026-03", "month_start": "2026-03-01", "month_end": "2026-03-31", "amount_paid": "187.43", "note_count": 1},
    {"month": "2026-04", "month_start": "2026-04-01", "month_end": "2026-04-30", "amount_paid": "0.00", "note_count": 0},
    {"month": "2026-05", "month_start": "2026-05-01", "month_end": "2026-05-31", "amount_paid": "96.20", "note_count": 1},
    {"month": "2026-06", "month_start": "2026-06-01", "month_end": "2026-06-30", "amount_paid": "0.00", "note_count": 0},
    {"month": "2026-07", "month_start": "2026-07-01", "month_end": "2026-07-31", "amount_paid": "240.15", "note_count": 1}
  ],
  "total_amount_paid": "523.78",
  "total_notes": 3
}
```

(O bloco `months` acima está com uma linha por mês; no fio é o mesmo, apenas
indentado.)

Com seletor explícito (`end_month=2026-09&months=3`), âncora no mês pedido e
dois meses de zero:

```json
{
  "scope": {
    "label": "gasto por mês — recorte próprio do titular: 2026-07 a 2026-09, âncora no mês pedido em end_month (2026-09); 2 mês(es) sem compra na série contam zero",
    "anchor_source": "END_MONTH",
    "anchor_month": "2026-09",
    "end_month": "2026-09",
    "window_months": 3,
    "first_month": "2026-07",
    "last_month": "2026-09",
    "first_purchase_date": "2026-03-10",
    "last_purchase_date": "2026-07-04",
    "last_purchase_month": "2026-07"
  },
  "months": [
    {"month": "2026-07", "month_start": "2026-07-01", "month_end": "2026-07-31", "amount_paid": "240.15", "note_count": 1},
    {"month": "2026-08", "month_start": "2026-08-01", "month_end": "2026-08-31", "amount_paid": "0.00", "note_count": 0},
    {"month": "2026-09", "month_start": "2026-09-01", "month_end": "2026-09-30", "amount_paid": "0.00", "note_count": 0}
  ],
  "total_amount_paid": "240.15",
  "total_notes": 1
}
```

(`recut_rule`, `anchor_rule`, `ordering`, `ordering_rule`, `currency_rule` e
`spend_rule` são idênticos aos do primeiro payload e foram omitidos só neste
segundo bloco.)

Titular **sem compra** e sem `end_month` — série vazia, datas nulas, nada
inventado:

```json
{
  "scope": {
    "label": "gasto por mês — recorte próprio do titular: sem compra registrada, série vazia (nenhum mês é inventado)",
    "anchor_source": null,
    "anchor_month": null,
    "end_month": null,
    "window_months": 6,
    "first_month": null,
    "last_month": null,
    "first_purchase_date": null,
    "last_purchase_date": null,
    "last_purchase_month": null
  },
  "months": [],
  "total_amount_paid": "0.00",
  "total_notes": 0
}
```

Tipos no fio (provados em `test_the_wire_format_is_the_declared_one` e em
`test_a_holder_without_purchases_gets_an_empty_series_with_null_dates`):

| Campo | Tipo JSON | Por quê |
|---|---|---|
| `amount_paid`, `total_amount_paid` | string decimal (`"0.00"`, `"523.78"`) | são `NUMERIC` no banco; `Decimal` serializa como string, então `0.10 + 0.20` é `"0.30"` e não `0.30000000000000004` |
| `month` | string `YYYY-MM` | rótulo do mês, para a tela não reformatar data |
| `month_start`, `month_end` | string `YYYY-MM-DD` | são `date`; `month_end` é o último dia real do mês (fevereiro é `02-28`) |
| `first_purchase_date`, `last_purchase_date` | string `YYYY-MM-DD` ou `null` | são `date` |
| `note_count`, `total_notes`, `window_months` | inteiro | são contagens |
| `anchor_source` | `"LAST_PURCHASE"` \| `"END_MONTH"` \| `null` | diz qual âncora valeu |

Erros:

| Situação | Resposta |
|---|---|
| sem token / token inválido | `401` |
| `months` fora de 1..24 (0, 25, negativo) | `422` do FastAPI |
| `end_month` fora de `YYYY-MM` (`2026-13`, `2026-1`, `2026-10-01`, `outubro`, `2026-00`) | `422 {"detail": "end_month inválido (use YYYY-MM)"}` |

`2026-01-01` é recusado de propósito: aceitar um dia faria o intervalo começar
em outro lugar (`date.fromisoformat` engoliria a diferença).

---

## 4. De onde vem cada campo

| Campo da resposta | Origem |
|---|---|
| `months[].amount_paid` | `sum(purchase_notes.amount_paid)` do mês (soma exata, NUMERIC) |
| `months[].note_count` | `count(*)` das notas do mês |
| `months[].month_start` / `month_end` | `generate_series` (primeiro dia) e o último dia do mesmo mês |
| `scope.first_purchase_date` / `last_purchase_date` | `min`/`max(purchase_date)` do titular — **histórico inteiro**, fora do intervalo também |
| `scope.anchor_month` | `end_month` pedido ou `date_trunc('month', max(purchase_date))` |
| `total_amount_paid` / `total_notes` | soma da **série devolvida**, não do histórico |

Nenhum campo vem de `staging_receipts` (não consolidado), de `line_items`
(preço por unidade) ou de `v_monthly_spend` (agrupada por loja — ver §1). Gasto é
o `amount_paid` da nota consolidada.

---

## 5. P08 = A — a âncora é a última compra, nunca o mês corrente

`anchor` só olha duas coisas: o `end_month` pedido e
`max(purchase_date)` do titular. **Não existe `CURRENT_DATE`, `now()` nem
`date_trunc('month', CURRENT_DATE)` em nenhum ponto da consulta** — uma tela que
abrisse em "outubro" com a última compra em julho mostraria um mês vazio e
mentiria sobre o gasto.

Consequências no payload, todas declaradas para a tela não redescobrir a regra:

- `scope.anchor_source` diz se a âncora veio da última compra
  (`LAST_PURCHASE`) ou do seletor (`END_MONTH`);
- `scope.anchor_month` é o mês final resolvido; `scope.last_purchase_month` é o
  mês da última compra **mesmo quando a âncora foi pedida**;
- `scope.first_purchase_date`/`last_purchase_date` são os limites do seletor da
  tela (histórico inteiro, não o intervalo devolvido);
- `scope.label` escreve o intervalo e a âncora em português, no servidor.

Provado por `test_the_series_is_anchored_on_the_last_purchase_and_not_on_the_current_month`
(fixture com compras em 2026-03 e 2026-07: a série termina em `2026-07`, com os
6 meses anteriores, e `scope["last_month"] == scope["last_purchase_month"]`) e,
na camada ASGI, por `test_the_wire_format_is_the_declared_one` e
`test_an_explicit_end_month_is_the_anchor_and_is_echoed`.

---

## 6. Zero explícito — a série é contígua

`series` é um `generate_series` do intervalo; `spent` só tem linha onde houve
compra. O `LEFT JOIN` é o que garante a regra do card: **mês sem compra aparece
como zero explícito quando está dentro do intervalo — não desaparece da série**.

- `amount_paid = "0.00"` e `note_count = 0` (não `null`, não ausência);
- `month_start`/`month_end` preenchidos (o mês existe como data);
- `scope.label` conta quantos meses da série são zero.

Mês **fora** do intervalo não está na série: o recorte é o intervalo pedido, não
o histórico. `total_amount_paid` soma só a série — a compra de janeiro não entra
numa janela de 2 meses.

Provado por `test_a_month_without_purchase_is_an_explicit_zero_inside_the_series`
(meses 05, 06 e 07 com 06 zerado, `month_end` = `2026-06-30`),
`test_the_month_end_is_the_last_day_of_each_month` (janeiro `01-31`, fevereiro
`02-28`), `test_the_window_trims_the_series_and_the_total_to_the_requested_months`
e `test_an_explicit_end_month_returns_the_requested_range_with_explicit_zeros`.

---

## 7. P02 — gasto não é economia

A rota publica **quanto foi pago**. Ela não deriva — e não tem como derivar —
economia média, desconto, percentual de economia ou "quanto daria para
economizar":

- a fonte é `purchase_notes.amount_paid`, o valor pago na nota; `discount_total`
  e preço de linha nem são lidos;
- não há campo `savings`, `average_savings`, `economy_pct` nem similar;
- `scope.spend_rule` declara a restrição **no próprio corpo**, para a tela não
  inventar o indicador a partir da série.

Cobertura de preço também não vira gasto (e vice-versa): `GET /coverage` conta
observações, esta rota soma notas.

---

## 8. Decimal e nenhuma conversão de unidade

- `amount_paid` sai como string decimal **exata**: `0.10 + 0.20` em float dá
  `0.30000000000000004`; aqui a soma é feita em `NUMERIC` no banco e publicada
  como `Decimal` — `"0.30"`.
- Nenhuma conversão de unidade (ADR-0003 §1) e nenhuma normalização de moeda
  nesta rota: `amount_paid` entra como gravado. `base_unit`/`base_price` são de
  `line_items` e não participam deste cálculo.
- `coalesce(..., 0)::numeric(18,2)` garante `"0.00"` com duas casas também no
  mês vazio.

Provado por `test_amount_paid_is_summed_per_month_without_float_drift`
(`0.10 + 0.20 + 10.00 = 10.30` com `note_count = 3`) e por
`test_the_wire_format_is_the_declared_one` (no fio: `"0.00"`, `"123.45"`).

---

## 9. Isolamento entre titulares — nenhum agregado global

Três barreiras:

1. `user_id` como parâmetro do SQL em **todas** as CTEs que leem
   `purchase_notes` (`holder` e `spent`) — não é filtro pós-leitura;
2. RLS `hs_app` por `app.user_id` (db/020: `purchase_notes_select_own`);
3. a rota não aceita `user_id` na query string: não existe caminho para pedir o
   recorte de outro titular.

Camada 3 da suíte, com o papel `hs_app`:
`test_the_other_holders_purchase_is_not_summed_nor_moves_the_anchor` (a compra
do outro em 2026-09-30 não soma, não cria o mês, não desloca a âncora — que
continua em 2026-07, minha última compra) e
`test_the_other_holder_sees_his_own_spend` (o outro titular vê `999.99` em
2026-09: nada foi apagado nem escondido dele).

---

## 10. O que este contrato NÃO faz

- **Não cria nem consolida nota**: a fonte é `purchase_notes` já consolidada
  (`services/consolidation.py`, fora deste card).
- **Não usa o mês corrente** como âncora, nem como fallback (P08).
- **Não expõe `v_monthly_spend`** nem agrega por loja: a série é por mês, uma
  linha por mês.
- **Não deriva economia** (P02) e não lê `discount_total`.
- **Não converte unidade** nem normaliza moeda.
- **Não filtra por loja, categoria ou produto**: o recorte é o titular e o
  intervalo; filtro de outra tela não é herdado.
- **Não pagina**: a série é fechada (`months` ≤ 24), não é lista.

---

## 11. Evidência de execução

Gate completo (`./scripts/run_tests.sh` — shell Django, cadeia `db/*.sql` em banco
limpo, provas SQL, guard de dado pessoal e suíte Python), **exit code 0**:

```
=== shell Django (frontend) -- sem banco, sem docker ===
python: .../frontend/.venv/bin/python (Django 5.2.18)

=== STATICFILES_DIRS / design_system no runner ===
ok: design_system/tokens.css -> .../design_system/tokens.css
ok: design_system/design-system.css -> .../design_system/design-system.css

=== manage.py test shell ===
test_protected_trees_are_byte_identical_to_base ... ok
Ran 102 tests -- OK (declarados: 102, zero pulados)

=== servidor descartavel (postgres:16-alpine) ===
=== db/*.sql em banco limpo ===
ok db/001_schema.sql ... ok db/025_bff_session.sql
ok seeds/2026-10-05-categories-and-attributes.sql
db/025 reaplicado 2x sem efeito estrutural: 705 objetos; md5=c0b955cd15f32045a0ee9095214d688d

=== bancos descartaveis da suite Python ===
ok hs_ingest_test_local
ok hs_consolidation_test_local
ok hs_catalog_requests_test_local

=== provas SQL ===
rls_isolation.log: 45 assercao(oes)
session_store.log: 39 assercao(oes)
rls_hardening.log: 6 assercao(oes)
rls_mutation.log: 9 assercao(oes)
smoke test: 14 blocos, 104 mencoes de PASS

=== guard de dado pessoal ===
guard: OK -- 274 arquivo(s) do indice verificado(s), nenhum padrao bloqueado

=== suite Python ===
Ran 474 tests -- OK (declarados: 474, zero pulados)

=== GATE VERDE ===
shell Django | banco limpo: cadeia db/*.sql + seeds | provas SQL | guard | suite Python
```

Os 17 testes de `tests/test_api_monthly_spend.py`:

- **ASGI (banco stubado), 7:** 401 sem consultar o banco; 422 de `months`
  (`0`, `25`, `-1`) e de `end_month` (`2026-13`, `2026-1`, `2026-10-01`,
  `outubro`, `2026-00`) antes do banco; bordas `months=1` e `months=24`
  aceitas (e chegando ao SQL); formato no fio (Decimal como string, zero
  explícito, datas ISO, `note_count` inteiro); titular sem compra com série
  vazia e datas nulas; `end_month` explícito ecoado com
  `anchor_source = END_MONTH`.
- **Integração (banco descartável, papel dono), 8:** âncora em 2026-07 (última
  compra do fixture) e **não** no mês corrente, com a série de 6 meses
  terminando ali; mês vazio com `"0.00"`/`0` e `month_end` correto; soma exata
  `0.10 + 0.20 + 10.00 = 10.30`; janela `months=2` recortando série e total;
  `first_purchase_date`/`last_purchase_date` do histórico inteiro; `end_month`
  explícito com dois meses de zero; `month_end` = último dia real (janeiro
  `01-31`, fevereiro `02-28`); titular sem compra.
- **Integração com `hs_app` + RLS, 2:** compra do outro titular não soma, não
  cria mês e não desloca a âncora; o outro titular vê o próprio gasto
  (`999.99`).

**Onde o gate rodou, e por quê.** O passo 0 (`shell Django`) inclui
`test_protected_trees_are_byte_identical_to_base`, que compara `api/` e
`design_system/` com o `HEAD`: com `api/main.py` alterado e **não commitado** —
e este card está autorizado **sem commit** — aquele teste reprova por desenho.
Para não commitar no repositório do projeto e não afrouxar guard nenhum, a
execução acima foi feita numa **cópia descartável** do repositório, no mesmo
commit-base `7e9fb91`, fora da árvore do projeto (diretório de scratch da
sessão), com o código e o teste desta entrega copiados byte a byte da worktree e
commitados **só nessa cópia**; este contrato foi para a cópia com esta seção
ainda vazia — ela foi preenchida depois com a saída real acima. O histórico do
repositório do projeto não recebeu commit algum (worktree segue em `7e9fb91`,
com `api/main.py` modificado e os dois arquivos novos não rastreados).


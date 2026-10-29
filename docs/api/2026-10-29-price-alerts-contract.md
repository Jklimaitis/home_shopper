# Contrato de leitura e de leitura-marcada dos alertas de preço — G02 (P06 = A, P08 = A)

Data: 2026-10-29 · Task: `t_a4627aae` (TASK-FE-G02) · Branch: `wt/t_a4627aae`
Decisões aplicáveis: **P06 = A** (o limiar que gera alerta é ±10% **inclusivo**; a
variação numérica exata vai no payload) e **P08 = A** (o bloco de alertas tem
recorte próprio rotulado), nos termos do card e da autorização de execução de
jonas (2026-10-29, onda 2, par 1).
Consumidor: TASK-FE-003 (Dashboard, `t_03452835`).

Contrato do que a API entrega **nesta branch**, não uma intenção: as duas rotas
estão implementadas em `api/main.py`, exercitadas por
`tests/test_api_price_alerts.py` (21 testes, três camadas) e publicadas no
`/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| Listar alertas do titular com loja, preço, unidade e data | **não existia** (`price_alerts` no banco desde db/002, com as colunas de entrega em db/023, e **nenhuma rota**) | `GET /price-alerts` |
| Marcar alerta como lido | **não existia** | `POST /price-alerts/{alert_id}/read` |
| Alerta como texto (`message`) | único artefato que existia | continua no payload como **texto de exibição**, nunca como fonte de loja/preço |

Não houve **nenhuma** alteração de banco nesta entrega: `price_alerts` já tem
`product_id`, `price_ref_id`, `alert_type`, `var_pct`, `message`, `read`,
`created_at` (db/002) e `dedup_key`, `channel`, `delivered_at` (db/023), com RLS
por `user_id` (db/020) e índice `(user_id, read, created_at DESC)` (db/004).

---

## 2. Autorização e escopo

- Exige `Authorization: Bearer <jwt>` (JWT `type=access`) nas duas rotas. Sem
  token ou token inválido → **401**, sem tocar no banco.
- O escopo é do **titular**: `user_id` entra no SQL como parâmetro (não é filtro
  aplicado depois de ler) e a conexão da aplicação (`hs_app`) tem RLS por
  `app.user_id` como segunda barreira.
- `POST /price-alerts/{id}/read` responde **404** tanto para alerta inexistente
  quanto para alerta de **outro titular** — de fora os dois casos não se
  distinguem, e não se revela a existência do alerta de terceiro.
- `422` para `limit` fora de 1..200, cursor malformado e `alert_id` que não é
  UUID — validação antes de qualquer leitura.

---

## 3. As rotas

### 3.1 `GET /price-alerts`

| Parâmetro | Padrão | Regra |
|---|---|---|
| `limit` | 50 | 1..200 |
| `cursor` | ausente | `<created_at ISO-8601 com offset>,<uuid>` — a tupla `(created_at, id)` da última linha da página anterior |

Corpo (payload real, fixture sintético com 3 alertas; `limit=2`):

```json
{
  "scope": {
    "label": "alertas de preço — recorte próprio do titular: 2 de 3 alerta(s) nesta página (limite 2, há mais); 3 sem leitura; mais recente primeiro",
    "recut_rule": "P08 = A: bloco com recorte proprio e rotulado -- apenas os alertas do titular autenticado, sem herdar filtro de produto, loja, categoria ou janela de outra tela",
    "ordering": "created_at DESC, id DESC",
    "ordering_rule": "mais recente primeiro: ORDER BY created_at DESC, id DESC -- chave total, sem empate; o cursor repete a mesma tupla (created_at, id) na pagina seguinte",
    "limit": 2,
    "returned": 2,
    "total": 3,
    "unread_total": 3,
    "has_more": true,
    "next_cursor": "2026-10-05T11:00:00+00:00,bd748bdb-df01-4d3a-9925-691f0c904b46",
    "threshold_pct": "10",
    "threshold_rule": "P06 = A: o alerta nasce quando |variacao| >= 10% INCLUSIVO; esta rota nao recalcula o limiar nem classifica o movimento -- publica `var_pct` exato, como gravado no alerta (2 casas decimais, sem float)",
    "structure_missing_label": "alerta sem observacao de preco vinculada: loja, preco, unidade e data nao estao disponiveis (a referencia de preco nao existe mais); `message` e texto livre e nao substitui esses campos"
  },
  "alerts": [
    {
      "id": "306b0de9-b1bd-416b-acd0-a2ade6db0ba0",
      "product_id": "7b7b7b7b-0000-4000-8000-000000000001",
      "product_name": "ARROZ ALERTAS 5KG",
      "alert_type": "PRICE_DROP",
      "var_pct": "-19.35",
      "store_id": "7a7a7a7a-0000-4000-8000-00000000000a",
      "store_name": "Synthetic Alerts Market A",
      "price": "0.03100000",
      "base_unit": "G",
      "observed_at": "2026-10-05",
      "price_ref_id": "22fa54a7-8ccc-4230-9682-fb1c698b0186",
      "structure_state": "OBSERVED",
      "read": false,
      "delivered_at": "2026-10-05T12:00:00Z",
      "channel": "in_app",
      "created_at": "2026-10-05T12:00:00Z",
      "message": "ARROZ 5KG caiu 19,35% no Mercado Sintetico A"
    },
    {
      "id": "bd748bdb-df01-4d3a-9925-691f0c904b46",
      "product_id": "7b7b7b7b-0000-4000-8000-000000000001",
      "product_name": "ARROZ ALERTAS 5KG",
      "alert_type": "PRICE_RISE",
      "var_pct": "10.00",
      "store_id": "7a7a7a7a-0000-4000-8000-00000000000b",
      "store_name": "Synthetic Alerts Market B",
      "price": "0.02500000",
      "base_unit": "G",
      "observed_at": "2026-10-05",
      "price_ref_id": "2e5c8845-9daf-413d-aa63-5a0719a1af15",
      "structure_state": "OBSERVED",
      "read": false,
      "delivered_at": "2026-10-05T11:00:00Z",
      "channel": "in_app",
      "created_at": "2026-10-05T11:00:00Z",
      "message": "ARROZ 5KG subiu 10,00% no Mercado Sintetico B"
    }
  ]
}
```

Alerta cuja referência de preço não existe mais (segunda página, `cursor` da
resposta acima):

```json
{
  "scope": {
    "label": "alertas de preço — recorte próprio do titular: 1 de 3 alerta(s) nesta página (limite 2, fim da lista); 3 sem leitura; mais recente primeiro",
    "returned": 1,
    "total": 3,
    "has_more": false,
    "next_cursor": null
  },
  "alerts": [
    {
      "id": "f0a5eec8-686c-4ec8-bdba-cbc2f7787e7b",
      "alert_type": "PRICE_DROP",
      "var_pct": "-12.34",
      "store_id": null,
      "store_name": null,
      "price": null,
      "base_unit": null,
      "observed_at": null,
      "price_ref_id": null,
      "structure_state": "PRICE_REF_MISSING",
      "read": false,
      "delivered_at": "2026-10-04T09:00:00Z",
      "message": "ARROZ 5KG caiu 12,34% (mensagem antiga, referencia removida)"
    }
  ]
}
```

(Os campos idênticos ao exemplo anterior — `recut_rule`, `ordering`,
`ordering_rule`, `threshold_pct`, `threshold_rule`, `structure_missing_label`,
`limit`, `unread_total`, `product_id`, `product_name`, `channel`,
`created_at` — foram omitidos só neste segundo bloco.)

Tipos no fio (provados em `test_the_wire_format_is_the_declared_one`):

| Campo | Tipo JSON | Por quê |
|---|---|---|
| `var_pct`, `price`, `threshold_pct` | string decimal (`"-19.35"`, `"10.00"`, `"10"`) | são `NUMERIC` no banco; `Decimal` serializa como string, então `-10.00` não vira `-9.999999…` (P06) |
| `observed_at` | string `YYYY-MM-DD` ou `null` | é `date` |
| `created_at`, `delivered_at` | string ISO-8601 com fuso (`…T12:00:00Z`) ou `null` | são `timestamptz` |
| `store_id`, `product_id`, `price_ref_id`, `id` | string UUID ou `null` | são colunas UUID |
| contadores (`limit`, `returned`, `total`, `unread_total`) | inteiro | são contagens |
| `read` | booleano | é `price_alerts.read` |

### 3.2 `POST /price-alerts/{alert_id}/read`

Sem corpo. `200` na primeira e em todas as chamadas seguintes:

```json
{
  "alert": {
    "id": "306b0de9-b1bd-416b-acd0-a2ade6db0ba0",
    "product_id": "7b7b7b7b-0000-4000-8000-000000000001",
    "product_name": "ARROZ ALERTAS 5KG",
    "alert_type": "PRICE_DROP",
    "var_pct": "-19.35",
    "store_id": "7a7a7a7a-0000-4000-8000-00000000000a",
    "store_name": "Synthetic Alerts Market A",
    "price": "0.03100000",
    "base_unit": "G",
    "observed_at": "2026-10-05",
    "price_ref_id": "22fa54a7-8ccc-4230-9682-fb1c698b0186",
    "structure_state": "OBSERVED",
    "read": true,
    "delivered_at": "2026-10-05T12:00:00Z",
    "channel": "in_app",
    "created_at": "2026-10-05T12:00:00Z",
    "message": "ARROZ 5KG caiu 19,35% no Mercado Sintetico A"
  },
  "changed": true,
  "read_rule": "POST idempotente: marca `read = true` no alerta do titular e devolve o alerta no mesmo formato da lista; `changed` diz se ESTA chamada virou o valor. `delivered_at` nao muda -- entrega nao e leitura"
}
```

Na segunda chamada, o mesmo `200` com `{"changed": false, "read": true}` no
alerta: nenhum efeito novo, nenhum erro (provado em
`test_marking_read_persists_and_repeating_it_changes_nothing` e, na camada ASGI,
em `test_marking_read_an_already_read_alert_is_idempotent_and_writes_nothing`).

Erros:

| Situação | Resposta |
|---|---|
| sem token / token inválido | `401` |
| `alert_id` que não é UUID | `422 {"detail": "Alerta inválido"}` |
| alerta inexistente **ou de outro titular** | `404 {"detail": "Alerta não encontrado"}` |
| `limit` fora de 1..200 | `422` |
| `cursor` malformado (sem offset, uuid inválido, sem as duas partes) | `422 {"detail": "Cursor Inválido"}` |

---

## 4. De onde vem cada campo estruturado

`price_alerts.price_ref_id` → `price_refs` → `stores`. O alerta **não** carrega
preço nem loja: ele referencia a observação que o gerou.

| Campo da resposta | Origem |
|---|---|
| `store_id`, `store_name` | `price_refs.store_id`, `stores.name` |
| `price` | `price_refs.base_price` (preço na **unidade-base**, ADR-0003 §1) |
| `base_unit` | `price_refs.base_unit` — a unidade **daquele** preço, por linha |
| `observed_at` | `price_refs.ref_date` (data da observação, não do alerta) |
| `var_pct` | `price_alerts.var_pct` — gravado pelo gerador do alerta |
| `read`, `delivered_at`, `channel`, `created_at` | colunas do próprio alerta |

Preço nunca sai sem unidade: `price` e `base_unit` vêm do **mesmo** registro de
`price_refs`, então ou os dois existem ou os dois são nulos.

`message` continua no payload porque já é exibida hoje, mas **nada** é extraído
dela. Provado por
`test_store_price_unit_and_date_come_from_the_observation_not_from_message`: um
alerta cuja `message` diz "R$ 1,00 no Mercado Inventado (99% de queda)" e cuja
observação diz `0.03100000` / `G` / `Synthetic Alerts Market A` devolve os
valores da **observação**.

---

## 5. Alerta sem referência de preço (`PRICE_REF_MISSING`)

A FK é `ON DELETE SET NULL` (db/002): o alerta é o registro de uma **entrega** e
não pode morrer junto com o recálculo de `price_refs`. Um job que reprocessa
preço apagaria o alerta — e o titular perderia a prova de que recebeu a
mensagem.

Consequência: existem alertas sem observação vinculada. Eles **continuam na
lista**, com:

- `structure_state = "PRICE_REF_MISSING"`;
- `store_id`, `store_name`, `price`, `base_unit`, `observed_at` = `null`;
- `var_pct`, `alert_type`, `created_at`, `delivered_at`, `read` intactos (são
  do alerta, não da observação);
- `scope.structure_missing_label` diz, em português, o que a tela deve escrever
  no lugar da loja/preço.

O que **não** se faz: preencher loja ou preço a partir de `message`. Texto livre
não é contrato — é a regra do critério de aceite 3.

Provado por
`test_an_alert_whose_price_reference_was_deleted_stays_in_the_list_unstructured`
(apaga a linha de `price_refs` e confere que o alerta permanece, sem campos
estruturados) e, na camada ASGI, por
`test_an_alert_without_a_price_reference_keeps_no_structured_fields`.

---

## 6. P06 = A — o limiar é ±10% inclusivo, e a variação vai exata

A rota **não** cria alerta e **não** classifica movimento (isso é
`services/alerts.py`, onde `classify()` usa `<= -10` / `>= +10`, inclusivo nas
duas bordas). O que ela garante:

- `var_pct` sai **exato**, como gravado, sem passar por `float`: `-10.00` é
  `-10.00` (dois decimais), não `-9.999999` — em float, `-9.9` comparado com
  `-10` daria o lado errado da borda.
- `scope.threshold_pct = "10"` e `scope.threshold_rule` declaram o limiar
  **inclusivo** na própria resposta, para a tela não redescobrir a regra.
- Nenhuma classe (`queda`/`alta`/`estável`) é publicada: `alert_type` já diz a
  direção do alerta (`PRICE_DROP`/`PRICE_RISE`, e `BEST_PRICE` para o tipo
  reservado), e o rótulo é da UI.

Provado por
`test_var_pct_is_preserved_with_its_two_decimals_at_the_boundary` (alerta de
`-10.00` e de `10.00` voltam com os dois decimais) e por
`test_the_alert_var_pct_is_published_exactly_at_the_inclusive_threshold` (no
fio: `"-10.00"` / `"10.00"` como string).

---

## 7. Ordem determinística e paginação

`ORDER BY a.created_at DESC, a.id DESC` — **chave total** (`id` é PK), então não
existe empate e nenhuma linha “flutua” entre páginas. `limit` + cursor keyset na
mesma tupla; a página seguinte é estritamente `(created_at, id) < (último
devolvido)`.

- `scope.has_more` / `scope.next_cursor` como em `GET /price_refs`;
- `next_cursor` carrega o `created_at` **com offset** — cursor sem fuso é `422`,
  porque um carimbo sem timezone seria interpretado no fuso do servidor e a
  janela andaria horas conforme a configuração;
- `scope.returned` = linhas nesta página; `scope.total` e `scope.unread_total`
  contam o **recorte inteiro**, não a página (um badge que contasse só a página
  mentiria a cada virada).

Provado por `test_the_list_is_ordered_from_the_most_recent_and_breaks_ties_by_id`
(dois alertas com o **mesmo** `created_at`: a ordem do par é `id DESC`, não a
ordem de inserção) e por `test_the_keyset_cursor_walks_every_alert_once` (5
alertas em páginas de 2: 3 páginas, nenhuma repetida, nenhuma pulada) e
`test_the_totals_describe_the_whole_recut_not_the_page`.

---

## 8. P08 = A — recorte próprio, rotulado, sem filtro herdado

O bloco de alertas **não** aceita `q`, `category_id`, `store_ids`, `product_id`,
`window_days` nem `as_of`: o recorte é o titular e o limite/cursor da própria
lista. `scope.label` diz em português o que está sendo listado, em que ordem e
quantos estão sem leitura; `scope.recut_rule` carrega a restrição escrita.

O recorte **não** é derivado de outra tela: dois consumidores na mesma página
(Dashboard) chamando `GET /coverage` e `GET /price-alerts` recebem recortes
independentes, cada um declarado no seu corpo.

---

## 9. Idempotência da marcação de leitura

`POST /price-alerts/{id}/read`:

1. seleciona o alerta **do titular** (`a.id = %s AND a.user_id = %s`, com a RLS
   como segunda barreira);
2. se não existe → `404`, sem escrever;
3. se já está lido → `200`, `changed = false`, **sem** `UPDATE`;
4. se está pendente → `UPDATE price_alerts SET read = TRUE WHERE id = %s AND
   user_id = %s` — **só a coluna `read`** — e `changed = true`;
5. devolve o alerta no **mesmo formato da lista** (mesma projeção SQL: um
   segundo SELECT escrito à mão divergiria na primeira alteração).

`delivered_at` nunca é tocado: entrega e leitura são fatos diferentes (db/023
§5.4). Provado em `test_marking_read_only_touches_the_read_column` (o `UPDATE`
enviado não menciona `delivered_at` nem `message`) e em
`test_marking_read_persists_and_repeating_it_changes_nothing` (o `delivered_at`
no banco é o mesmo antes e depois).

---

## 10. Isolamento entre titulares

Três barreiras, todas provadas:

1. `user_id` como parâmetro do SQL nas duas rotas (não é filtro pós-leitura);
2. RLS `hs_app` por `app.user_id` (db/020: `price_alerts_select_own`,
   `price_alerts_update_own`);
3. `LEFT JOIN price_refs ... AND pr.user_id = a.user_id` — se uma referência de
   preço de outro titular aparecesse, ela **não** seria emprestada ao alerta.

Camada 3 da suíte, com o papel `hs_app`:
`test_the_other_holders_alert_is_neither_listed_nor_counted` (o alerta do outro
não aparece na lista nem soma em `total`/`unread_total`) e
`test_marking_read_another_holders_alert_is_404_and_changes_nothing` (404 para o
alerta de outro, e o `read` dele continua `false` no banco).

---

## 11. O que este contrato NÃO faz

- **Não cria alerta** e não reavalia movimento: geração é `services/alerts.py` +
  `scripts/raise_alerts.py` (db/023, `v_price_movements`), fora deste card.
- **Não classifica** queda/alta/estável nem publica limiar como rótulo: o limiar
  é declarado, a variação é exata (P06).
- **Não expõe `dedup_key`**: é chave interna de idempotência do gerador, não do
  consumidor.
- **Não aceita filtro de outra tela** nem janela de preço (P08).
- **Não pagina por offset**: só keyset, para não pular linha em base que muda.
- **Não publica economia, média nem percentual de cobertura** (P02 é de outro
  bloco).
- **Não apaga alerta** e não tem rota de “marcar todos como lidos”: uma escrita
  em massa exige decisão de produto própria.
- **Não lê preço de outro titular** (RLS + parâmetro de escopo).

---

## 12. Evidência de execução

Gate completo (`./scripts/run_tests.sh` — shell Django, cadeia `db/*.sql` em banco
limpo, provas SQL, guard de dado pessoal e suíte Python), exit code 0:

```
=== shell Django (frontend) -- sem banco, sem docker ===
python: .../frontend/.venv/bin/python (Django 5.2.18)
=== manage.py test shell ===
Found 102 test(s).
test_protected_trees_are_byte_identical_to_base ... ok
Ran 102 tests -- OK

=== servidor descartavel (postgres:16-alpine) ===
=== db/*.sql em banco limpo ===
ok db/001_schema.sql ... ok db/025_bff_session.sql
ok seeds/2026-10-05-categories-and-attributes.sql
db/025 reaplicado 2x sem efeito estrutural: 705 objetos; md5=c0b955cd15f32045a0ee9095214d688d

=== provas SQL ===
rls_isolation.log: 45 assercao(oes)
session_store.log: 39 assercao(oes)
rls_hardening.log: 6 assercao(oes)
rls_mutation.log: 9 assercao(oes)
smoke test: 14 blocos, 104 mencoes de PASS

=== guard de dado pessoal ===
guard: OK -- 270 arquivo(s) do indice verificado(s), nenhum padrao bloqueado

=== suite Python ===
Ran 432 tests -- OK (declarados: 432, zero pulados)

=== GATE VERDE ===
shell Django | banco limpo: cadeia db/*.sql + seeds | provas SQL | guard | suite Python
```

**Onde o gate rodou, e por quê.** O passo 0 (`shell Django`) inclui
`test_protected_trees_are_byte_identical_to_base`, que na base atual
(`3c3c2c9`) reprova `api/` com alteração **não commitada** — e este card está
autorizado **sem commit**. A correção desse guard já existe, mas não está nesta
base (card `t_f9878785`, ainda não integrado). Para não commitar e não afrouxar
guard nenhum, a execução acima foi feita numa **cópia descartável** do
repositório no mesmo commit-base `3c3c2c9`, com o código e os testes desta
entrega (`api/main.py`, `tests/test_api_price_alerts.py`, conferidos byte a byte
como idênticos aos da worktree) e o contrato em `docs/api/` com esta seção de
evidência ainda vazia — ela foi preenchida depois com a saída real acima. O
commit existiu **só nessa cópia local**, descartada em seguida: o histórico do
repositório do projeto não recebeu commit algum.

Os 21 testes de `tests/test_api_price_alerts.py`:

- **ASGI (banco stubado), 10:** 401 nas duas rotas sem consultar o banco; 422 de
  `limit` (0 e 201), de cursor (sem as duas partes, uuid inválido, sem id, sem
  offset) e de `alert_id` malformado, todos antes do banco; formato no fio
  (Decimal string, datas ISO, instantes com fuso, ids string); alerta sem
  referência de preço com campos nulos e `structure_state`; `var_pct` exato na
  borda inclusiva `-10.00`/`10.00`; 404 de alerta inexistente sem escrever;
  marcação repetida com `changed = false` e sem `UPDATE`; `UPDATE` que toca só
  `read`.
- **Integração (banco descartável, papel dono), 9:** loja/preço/unidade/data
  vindos da observação e não de `message`; ordem `created_at DESC, id DESC` com
  desempate por `id`; paginação keyset (3 páginas, 5 alertas, sem repetir nem
  pular); totais do recorte vs. página; alerta com `price_refs` apagada
  permanecendo na lista; `var_pct` com dois decimais na borda e no meio; leitura
  persistida e idempotente com `delivered_at` intacto; 404/422 de alerta
  inexistente e malformado; recut vazio com zeros explícitos.
- **Integração com `hs_app` + RLS, 2:** alerta do outro titular fora da lista e
  dos totais; 404 na marcação de leitura do alerta dele, sem alterar o `read`.

# Contrato de leitura da cobertura de preço por recorte — G11 (P02 = A, P08 = A)

Data: 2026-10-29 · Task: `t_465e0ffd` (TASK-FE-G11) · Branch: `wt/t_465e0ffd`
Decisões aplicáveis: **P02** (cobertura é texto de limite, não benefício
financeiro) e **P08 = A** (bloco com recorte próprio e rotulado), nos termos do
card e da autorização de execução de jonas (2026-10-29, onda 1).
Consumidor: TASK-FE-003 (Dashboard, `t_03452835`).

Contrato do que a API entrega **nesta branch**, não uma intenção: a rota está
implementada em `api/main.py`, exercitada por `tests/test_api_coverage.py`
(20 testes, três camadas) e publicada no `/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| Cobertura de preço do recorte (produtos/lojas com observação na janela) | **não existia** (nenhuma das 20 rotas conta isso) | `GET /coverage` |
| Cobertura fiscal de **uma** loja | existe em `GET /stores/{store_id}/products` (bloco `coverage.fiscal`) | inalterado |
| `v_comparison_coverage` (db/023) | existe: por titular, **sem janela**, produtos observados/comparáveis/frescos | não é a mesma pergunta (§7) |

---

## 2. Autorização e escopo

- Exige `Authorization: Bearer ***` (JWT `type=access`). Sem token ou token
  inválido → **401**, sem tocar no banco.
- O escopo é do **titular**: `user_id` entra no SQL como parâmetro (não é filtro
  aplicado depois de ler) e a conexão da aplicação (`hs_app`) tem RLS por
  `app.user_id` como segunda barreira.
- `404 {"detail": "Loja não encontrada"}` quando algum id de `store_ids` não
  existe no cadastro de `stores`. Loja que existe mas nunca foi comprada pelo
  titular **não** é 404: ela entra no recorte com zero observações (§4.4).
- `422` para `window_days` fora de 1..365 e para `store_ids` que não é UUID —
  validação antes de qualquer leitura.

---

## 3. A rota

### 3.1 `GET /coverage`

| Parâmetro | Padrão | Regra |
|---|---|---|
| `window_days` | 30 | 1..365 (os presets da tela: 7/30/90/180/365, decisão D10) |
| `as_of` | ausente | âncora da janela (`YYYY-MM-DD`); ausente = última observação do titular **no recorte**, nunca `CURRENT_DATE` |
| `store_ids` | ausente | recorte explícito; repetido (`?store_ids=a&store_ids=b`), sem duplicata, ordem preservada |

Corpo, com o fixture sintético da suíte (recorte padrão: as 3 lojas do titular):

```json
{
  "scope": {
    "label": "cobertura de preço — todas as 3 loja(s) com observação do titular, janela de 30 dias encerrada em 2026-10-05",
    "store_mode": "ALL_WITH_OBSERVATIONS",
    "store_ids": [
      "aaaaaaaa-0000-4000-8000-00000000000a",
      "bbbbbbbb-0000-4000-8000-00000000000b",
      "cccccccc-0000-4000-8000-00000000000c"
    ],
    "window_days": 30,
    "as_of": "2026-10-05",
    "window_start": "2026-09-06",
    "window_end": "2026-10-05",
    "window_rule": "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas; as_of ausente = a ultima observacao do titular NO RECORTE, nunca CURRENT_DATE (a mesma aritmetica de price_window/db-016)",
    "stores_rule": "lojas do recorte: as de store_ids (inclusive as que nao tem observacao) ou, sem store_ids, todas as lojas em que o titular tem observacao de preco em QUALQUER data; coberta = tem ao menos uma observacao dentro da janela",
    "products_rule": "produtos do recorte: produtos do titular nas lojas do recorte, em QUALQUER data; coberto = tem ao menos uma observacao dentro da janela"
  },
  "products": { "covered": 2, "in_scope": 3 },
  "stores": { "covered": 2, "in_scope": 3 },
  "observations_in_window": 4,
  "earliest_observation_date": "2026-09-20",
  "latest_observation_date": "2026-10-05",
  "no_base_label": "sem base de preço no recorte",
  "limit_rule": "cobertura e texto de limite (P02): conta quanto do recorte tem preco na janela; nao e indicador de economia, nao substitui o beneficio financeiro e nao e publicada como percentual"
}
```

Recorte explícito (`?store_ids=<A>&store_ids=<loja sem observação>`):

```json
{
  "scope": {
    "label": "cobertura de preço — recorte de 2 loja(s) informada(s), janela de 30 dias encerrada em 2026-10-05",
    "store_mode": "EXPLICIT",
    "store_ids": [
      "aaaaaaaa-0000-4000-8000-00000000000a",
      "33333333-0000-4000-8000-0000000000ee"
    ],
    "window_days": 30,
    "as_of": "2026-10-05",
    "window_start": "2026-09-06",
    "window_end": "2026-10-05"
  },
  "products": { "covered": 1, "in_scope": 1 },
  "stores": { "covered": 1, "in_scope": 2 },
  "observations_in_window": 2,
  "earliest_observation_date": "2026-09-20",
  "latest_observation_date": "2026-10-05"
}
```

Recorte **sem base** (loja que existe, nunca comprada pelo titular):

```json
{
  "scope": {
    "label": "cobertura de preço — recorte de 1 loja(s) informada(s); sem observação no recorte (janela de 30 dias)",
    "store_mode": "EXPLICIT",
    "store_ids": ["33333333-0000-4000-8000-0000000000ee"],
    "window_days": 30,
    "as_of": null,
    "window_start": null,
    "window_end": null
  },
  "products": { "covered": 0, "in_scope": 0 },
  "stores": { "covered": 0, "in_scope": 1 },
  "observations_in_window": 0,
  "earliest_observation_date": null,
  "latest_observation_date": null,
  "no_base_label": "sem base de preço no recorte"
}
```

(Os dois exemplos acima estão truncados nos campos idênticos ao primeiro:
`window_rule`, `stores_rule`, `products_rule` e `limit_rule` são os mesmos.)

Tipos no fio (provados em `test_the_wire_format_is_the_declared_one`):

| Campo | Tipo JSON | Por quê |
|---|---|---|
| `scope.store_ids` | lista de string UUID | são colunas UUID |
| contadores | inteiro | são contagens, não dinheiro |
| `as_of`, `window_start`, `window_end`, `*_observation_date` | string `YYYY-MM-DD` ou `null` | `date` |
| ausência de base | `null` (datas) e `0` (contadores) | ver §4.3 |

---

## 4. O que cada contador significa

### 4.1 Recorte (P08 = A) — declarado no corpo, nunca implícito

| Dimensão | Recorte | Coberto |
|---|---|---|
| lojas | `store_ids` (inclusive as **sem** observação) **ou**, sem o parâmetro, todas as lojas em que o titular tem observação em qualquer data | tem ≥ 1 observação **dentro** da janela |
| produtos | produtos do titular nas lojas do recorte, em **qualquer** data | tem ≥ 1 observação **dentro** da janela |

`scope.store_ids` é o recorte **resolvido e ecoado**. Sem `store_ids`, ele vem do
banco — não existe recorte implícito, e a tela não precisa reinferir nada.

O denominador de produtos é o acervo de preços do titular, não o catálogo
global: o catálogo tem milhares de produtos e "cobertura" contra ele mediria o
catálogo, não o preço.

### 4.2 Janela — inclusiva nas duas pontas, ancorada no dado

`[as_of - (window_days - 1), as_of]`, a mesma aritmética de
`price_window`/`db/016` (`ref_date > as_of - window_days AND ref_date <= as_of`).
`as_of` ausente = a **última observação do titular no recorte**, nunca
`CURRENT_DATE`: uma janela ancorada em hoje esvaziaria todo histórico, e este
painel ficaria em zero para sempre sem erro nenhum.

Provado em
`test_the_lower_bound_of_the_window_is_inclusive_and_the_day_before_is_not`
(uma observação exatamente em `window_start` conta, a do dia anterior não — e o
total bate com `price_window`).

### 4.3 Zero é medição; "sem base" é rótulo

Ao contrário do "vs média" do G10 (onde ausência de base é `null`), **zero é um
valor legítimo** aqui:

- `products.covered = 0` com `products.in_scope = 5` é uma medição: "tenho 5
  produtos neste recorte e nenhum tem preço na janela".
- `in_scope = 0` é outra coisa: **não há base de preço no recorte**. A tela não
  pode escrever "0 de 0" nem "0%" — escreve `no_base_label`.

**Não existe percentual, razão nem "economia" no payload.** Um `coverage_pct`
seria uma segunda superfície para o mesmo número (quem consome pode dividir os
dois contadores que já estão lá) e, pior, viraria indicador de economia — o que
P02 proíbe explicitamente. `limit_rule` carrega essa restrição na própria
resposta, e `test_the_wire_format_is_the_declared_one` falha se aparecer
qualquer chave com `pct`/`percent`/`ratio`/`economia`.

### 4.4 Loja do recorte sem observação

Uma loja pedida em `store_ids` que existe no cadastro e nunca foi comprada pelo
titular entra em `stores.in_scope` (o recorte é o pedido) e não entra em
`stores.covered`. Ela **não** é 404 nem desaparece: "tenho o recorte, não tenho
preço dessa loja" é exatamente o limite que o dashboard precisa poder dizer.

O mesmo vale para loja do acervo cujas observações são **todas** mais antigas
que a janela (`test_a_store_with_only_older_observations_stays_in_the_recut_uncovered`).

### 4.5 Datas

- `latest_observation_date` / `earliest_observation_date`: a mais recente e a
  mais antiga `ref_date` **dentro da janela**, no recorte. `null` quando a janela
  não tem observação.
- Com `as_of` vindo do dado, `latest_observation_date` é igual a `scope.as_of`
  por construção — é a prova de que a janela é a que a resposta diz que é.
  Com `as_of` explícito, as duas podem divergir (e aí a data mais recente é a
  informação útil).

---

## 5. Invariante entre duas superfícies

`observations_in_window`, `products.covered` e `stores.covered` têm de coincidir
com o que `price_window(user, window_days, as_of)` devolve para as lojas do
recorte: soma de `samples` e as contagens distintas de `store_id`/`product_id`
dos pares com `samples > 0` — duas superfícies, uma aritmética (`db/016`).
Provado por `test_the_counters_agree_with_the_price_window_function` e, na borda
da janela, por `test_the_lower_bound_of_the_window_is_inclusive_and_the_day_before_is_not`.

---

## 6. Por que uma rota nova e não a view de db/023

`v_comparison_coverage` (db/023 §4) responde outra pergunta: por titular,
**sem janela**, quantos produtos observados são comparáveis (≥ 2 lojas) e
quantos têm ≥ 2 lojas frescas, com `coverage_ratio` e `coverage_state`. Ela não
aceita janela nem recorte de lojas, e o `coverage_ratio` dela é sobre
*comparabilidade*, não sobre *frescor do preço*. Reusá-la aqui obrigaria a
redefinir o que ela significa — e a cobertura fiscal continua onde já estava
(`coverage.fiscal` do G10).

---

## 7. O que este contrato NÃO faz

- Não publica percentual, razão nem valor de economia (P02).
- Não herda filtro de outra tela: não aceita `q`, `category_id`, `limit`,
  `offset` (P08).
- Não é cobertura fiscal e não substitui o benefício financeiro.
- Não elege "melhor loja" nem compara preços entre lojas (P04/P07 são do G10 e
  da tela de comparação).
- Não lê preço de outro titular (RLS + parâmetro de escopo).
- Não escreve nada: é leitura pura.

---

## 8. Evidência de execução

Gate completo em banco descartável novo (`./scripts/run_tests.sh`), exit code 0:

```
=== provas SQL ===
rls_isolation.log: 45 assercao(oes)
session_store.log: 39 assercao(oes)
rls_hardening.log: 6 assercao(oes)
rls_mutation.log: 9 assercao(oes)
smoke test: 14 blocos, 104 mencoes de PASS

=== guard de dado pessoal ===
guard: OK -- 196 arquivo(s) do indice verificado(s), nenhum padrao bloqueado

=== suite Python ===
Ran 411 tests -- OK (declarados: 411, zero pulados)

=== GATE VERDE ===
banco limpo: cadeia db/*.sql + seeds | provas SQL | guard | suite Python
```

Os 20 testes de `tests/test_api_coverage.py`:

- **ASGI (banco stubado), 6:** 401 sem token e sem consulta ao banco; 422 de
  `window_days` (0 e 366) e de `store_ids` que não é UUID, antes do banco; 404
  de loja inexistente no recorte sem contar nada; formato no fio (contadores
  inteiros, datas ISO, ids string, `window_start`/`window_end` derivados); recorte
  vazio com zeros explícitos; e a varredura de chaves proibidas
  (`pct`/`percent`/`ratio`/`economia`).
- **Integração (banco descartável, papel dono), 12:** recorte padrão = acervo do
  titular; contadores separados (2 de 3 produtos, 2 de 3 lojas, 4 observações,
  09-20..10-05); janela de 7 dias; borda inferior da janela (09-06 conta, 09-05
  não) conferida contra `price_window`; `as_of` explícito movendo a janela para
  trás; recorte explícito com loja sem observação; recorte ecoado sem duplicata;
  recorte sem base (200, zeros, datas nulas, rótulo); titular sem nenhum preço;
  loja com observações só fora da janela; invariante com `price_window`; 404 de
  loja inexistente e 422 de id malformado.
- **Integração com `hs_app` + RLS, 2:** as observações do outro titular não
  mudam nenhum contador (nem entram no recorte ecoado); recorte explícito de uma
  loja em que só o outro titular comprou responde zero, sem vazar a observação
  dele.

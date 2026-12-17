# Contrato HTTP de preços por produto — G07/G08

Data: 2026-10-29 · Task: `t_d4bf76c8` (TASK-FE-G07) · Branch: `wt/t_d4bf76c8`
Decisões aplicáveis: `DEC-HS-FRONTEND-20261029-01 r1` (P04, P06, P07), D10
(janela como consulta, `db/016`), ADR-0003 §1 (unidades), ADR-0004 (catálogo
global × dado do titular).
Consumidor: tela de comparação de produtos (TASK-FE-004).

Este documento descreve o que a API entrega **hoje** nesta branch, não uma
intenção: a operação está implementada em `api/main.py`
(`get_product_prices`), exercitada por `tests/test_api_product_prices.py` e
publicada no `/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| `GET /products/{product_id}/prices` | **não existia** | implementada (esta entrega) |
| `GET /price_refs/product/{product_id}` | existia: todas as refs, sem janela, sem recorte | inalterada nesta entrega — **legado**; **removida em 2026-12-17 (P7 = A)**, ver §6 |
| `price_window(uuid, int, date)` (`db/016`) | existe | reusada; nenhuma agregação nova em SQL |
| `v_current_prices` / `v_best_price` (`db/016`) | existem | **não** usadas por esta rota (não têm janela, não têm recorte e `v_best_price` esconde o caso de loja única) |

Não houve migração: a rota lê a função que já existia. A única forma de obter
"última referência por loja, numa janela, com nº de amostras" neste schema é
`price_window()` — reimplementar o `GROUP BY` na camada HTTP criaria uma
segunda verdade sobre a mesma janela, que é exatamente o que a D10 eliminou.

---

## 2. Autorização

- `Authorization: Bearer <jwt type=access>` obrigatório. Sem token ou token
  inválido: **401**.
- O escopo é o **titular do token**. O `user_id` vai como primeiro argumento de
  `price_window()` (parâmetro, nunca interpolação) e a conexão da aplicação
  (`hs_app`) tem RLS por `app.user_id` sobre `price_refs` como segunda barreira.
  `price_window()` é `SECURITY INVOKER`, então a policy vale dentro da função.
- Produto inexistente (inclusive id que não é UUID): **404**
  `{"detail": "Produto não encontrado"}`.
- Loja do recorte que não existe no catálogo: **404**
  `{"detail": "Loja não encontrada"}`. O catálogo é global (ADR-0004), então
  isso não revela dado de outro titular — revelar uma **observação** de outro
  titular é o que a RLS impede (§4).

---

## 3. A operação

```
GET /products/{product_id}/prices
    ?window_days=30          # opcional, 1..365, default 30
    &as_of=2026-06-20        # opcional, date; ausente = última observação do produto
    &store_ids=<uuid>        # opcional, repetível: ?store_ids=a&store_ids=b
```

### 3.1 Janela

- Janela = os `window_days` dias que **terminam em `as_of`**, inclusive nas duas
  pontas: `[as_of - (window_days-1), as_of]`. É a mesma aritmética de
  `price_window()`/`db/016` — a rota não redefine a janela.
- `as_of` ausente = `max(ref_date)` **deste produto para este titular**.
  "Os últimos 30 dias" significam os 30 dias que terminam no último preço que
  temos, nunca os 30 dias que terminam hoje: **nenhum `CURRENT_DATE`**. Uma
  âncora móvel esvaziaria o histórico em silêncio e não seria testável.
- `as_of` explícito é aceito como pedido (permite comparar "como estava em
  10/06"); observações posteriores ficam de fora.
- `window_days` fora de `1..365` → **422** (antes de qualquer consulta).
  O teto é o maior preset da tela (7/30/90/180/365, decisão D10); acima disso o
  pedido é histórico, não comparação, e não é escopo deste card.

### 3.2 Recorte de lojas elegíveis — sempre explícito

- **Com** `store_ids`: o recorte é exatamente o pedido. UUID inválido → **422**
  (antes de qualquer consulta); id repetido é deduplicado preservando a ordem.
  Loja do recorte **sem observação** do produto na janela continua aparecendo,
  com `samples = 0`, `coverage = NO_OBSERVATIONS`, `fresh = false` e
  `price = null` — "não tenho preço desta loja agora" é uma resposta que a tela
  precisa poder dizer.
- **Sem** `store_ids`: o recorte são **todas as lojas com pelo menos uma
  observação deste produto para este titular** (qualquer data; a janela é
  aplicada depois), em ordem de nome.
- Nos dois casos o recorte resolvido é **ecoado** em `scope.store_mode` +
  `scope.store_ids`. Não existe recorte implícito: a tela exibe o que o servidor
  declarou, não o que ela supõe.

### 3.3 Corpo da resposta

```jsonc
{
  "product": { "id": "...", "name": "...", "brand": null, "base_unit": "G" },
  "scope": {
    "window_days": 30,
    "freshness_days": 30,              // o que "fresco" significa nesta resposta
    "as_of": "2026-06-20",
    "store_mode": "ALL_WITH_OBSERVATIONS",   // ou "EXPLICIT"
    "store_ids": ["<uuid>", "<uuid>"]         // recorte resolvido, ecoado
  },
  "comparison": {
    "status": "COMPARISON",            // COMPARISON | SINGLE_STORE_OBSERVATION
                                       // | NO_FRESH_STORE | MIXED_UNITS
    "base_unit": "G",
    "fresh_store_count": 3,
    "lowest_price": 9.0,               // só em COMPARISON
    "best_store_ids": ["<uuid>"]       // empate => todos os ids no menor preço
  },
  "stores": [
    {
      "store_id": "<uuid>",
      "store_name": "Mercado X",
      "fresh": true,
      "coverage": "OK",                // OK | INSUFFICIENT | NO_OBSERVATIONS
      "base_unit": "G",
      "unit_count": 1,
      "price": 12.0,                   // última referência DENTRO da janela
      "price_min": 10.0,
      "price_max": 12.0,
      "observed_at": "2026-06-20",     // data da última referência (last_ref_date)
      "price_change_pct": 20.0,        // vs. observação anterior; null se < 2 amostras
      "samples": 2,                    // nº de amostras dentro da janela
      "comparator_mean_price": 12.0,   // média das OUTRAS lojas frescas do recorte
      "comparator_store_count": 2,
      "vs_comparator_mean_pct": 0.0    // variação exata; sem classe de movimento
    }
  ]
}
```

| Campo | Regra |
|---|---|
| `stores[]` | uma linha por loja **do recorte**, na ordem do recorte |
| `price` | preço da observação mais recente **dentro da janela** (`price_window.base_price`) |
| `observed_at` | `ref_date` dessa observação |
| `samples` | nº de observações do par (produto, loja) dentro da janela |
| `coverage` | `OK` (≥ 2 amostras), `INSUFFICIENT` (1), `NO_OBSERVATIONS` (0) — vocabulário e regra de `db/016` |
| `fresh` | `samples >= 1`: tem pelo menos uma observação dentro da janela |
| `price_change_pct` | variação **assinada** contra a observação imediatamente anterior do mesmo par (não é janela, é LAG — `db/014`/`db/016`); `null` quando há menos de 2 amostras |
| `unit_count` | nº de unidades distintas na janela do par; > 1 significa janela ambígua (ADR-0003 §1) |
| `comparator_mean_price` | média **simples** das outras lojas frescas do recorte, mesma `base_unit`, mesma janela (P04, ver §4.1) |
| `comparator_store_count` | quantas lojas entraram nessa média |
| `vs_comparator_mean_pct` | `(price - média) / média * 100`, arredondada a 6 casas. **Número exato, sem classificação** (P06) |

### 3.4 Estados

| `comparison.status` | Quando | `lowest_price` / `best_store_ids` |
|---|---|---|
| `COMPARISON` | ≥ 2 lojas frescas no recorte, todas na mesma `base_unit`, nenhuma com `unit_count > 1` | preenchidos; empate devolve **todos** os ids no menor preço |
| `SINGLE_STORE_OBSERVATION` | exatamente 1 loja fresca | **vazios** — loja única é observação, não "melhor preço" (P07) |
| `NO_FRESH_STORE` | nenhuma loja fresca (nenhuma observação na janela) | vazios |
| `MIXED_UNITS` | lojas frescas com unidades diferentes entre si, ou alguma loja com `unit_count > 1` | vazios; **nenhuma média é calculada** |

---

## 4. Regras de produto, e onde cada uma é aplicada

### 4.1 P04 — média "vs média": a camada escolhida é o **servidor**

A decisão permite UI ou servidor, desde que a escolha esteja declarada. Está
declarada aqui, e é o servidor: `comparator_mean_price` /
`comparator_store_count` / `vs_comparator_mean_pct` saem prontos por linha.

- A média é das **outras** lojas frescas do recorte — a linha de uma loja nunca
  entra na própria média.
- É **média simples**: sem peso por recência e **sem peso por nº de amostras**.
  A prova está no teste
  `test_comparator_mean_is_the_simple_mean_of_the_other_fresh_stores`: uma loja
  com 2 amostras e preço 12,00 e outra com 1 amostra e 15,00 dão média **13,5**
  para a terceira loja; com peso por amostras daria 13,0 — e o teste quebraria.
- A janela é a da requisição. O preset de 30 dias da P04 é o **default**
  (`window_days=30`); para a leitura "vs média de 30 dias" a tela pede 30, e o
  `as_of` usado vai em `scope.as_of`.
- Se a média é 0 (todas as outras lojas a zero), a variação percentual é
  `null`: dividir por zero não é uma variação.

### 4.2 P07 — vencedor entre lojas **frescas**; loja única é observação

A rota entrega o fato (preço, loja, data, frescor, menor preço entre as frescas
do recorte) e o estado. O **rótulo** ("melhor preço", "observação") é da UI.
Duas consequências que a rota garante:

- `lowest_price` só existe com ≥ 2 lojas frescas; com uma, `status` é
  `SINGLE_STORE_OBSERVATION` e os campos de vencedor vêm vazios. Um "melhor
  preço" com um único candidato é a ficção que a decisão proíbe.
- Loja não fresca (nenhuma observação na janela) **nunca** entra no menor preço,
  mesmo que o preço dela seja o mais baixo do histórico.

### 4.3 P06 — variação exata; ±10% é apresentação

`vs_comparator_mean_pct` (e `price_change_pct`) são números. A rota **não**
devolve `movement_class`, `RISE`/`DROP`/`STABLE` nem qualquer faixa: o limiar de
±10% é decisão de exibição.

### 4.4 Unidades — ADR-0003 §1

- `base_unit` é por linha; `UN`/`G`/`ML` são unidades-base, nunca `KG`/`L`.
- Unidades heterogêneas **entre lojas** → `MIXED_UNITS`, sem menor preço e sem
  média: G e ML não entram no mesmo cálculo (seria comparar escalas, não
  preços).
- Unidade heterogênea **dentro da janela de uma loja** (`unit_count > 1`) → o
  preço daquela linha **não é exposto** (`price = null`, `base_unit = null`),
  porque a `base_unit` de `price_window()` é o mínimo das unidades da janela e
  não é atribuível ao último preço. `samples`, `coverage` e `observed_at`
  continuam vindo (são fatos da janela), e a comparação fica `MIXED_UNITS`.
  Na base real medida em `db/016` `unit_count` é 1 em todos os pares; o caminho
  existe para a base não mentir se um dia deixar de ser.

---

## 5. Isolamento (RLS)

`price_refs` tem `FORCE ROW LEVEL SECURITY` com policy
`user_id = app.current_user_id()` (`db/020`). A rota conecta como `hs_app` e faz
`set_config('app.user_id', ...)` na conexão; `price_window()` é `SECURITY
INVOKER`, então a policy vale para as leituras dentro da função.

Provas em `ProductPricesRlsTests`:

- o recorte `ALL_WITH_OBSERVATIONS` de um titular não inclui loja observada só
  pelo outro titular;
- um preço **menor** do outro titular na **mesma loja** não sobrescreve o preço
  do titular nem entra na média (`test_another_owner_price_neither_appears_nor_enters_the_mean`);
- um recorte explícito pedindo uma loja que o titular nunca observou devolve
  `NO_OBSERVATIONS`, não o preço do outro titular
  (`test_explicit_cut_still_cannot_reveal_another_owner_store`).

---

## 6. Rota legada: `GET /price_refs/product/{product_id}` — removida em 2026-12-17

> **Atualização 2026-12-17 (decisão P7 = A):** a rota foi **removida** da API por
> não ter consumidor. Para preços de um produto use
> `GET /products/{product_id}/prices`; para a leitura crua paginada do titular,
> `GET /price_refs`. Registro e testes reancorados em
> [`2026-12-17-remocao-price-refs-produto-e-refresh-token.md`](2026-12-17-remocao-price-refs-produto-e-refresh-token.md).
> O texto abaixo é o registro histórico de quando a rota existia.

Na data deste contrato continuava existindo e **não mudou**. Era a leitura bruta da tabela:

- **sem janela**: devolve todas as referências do produto, de qualquer data;
- **sem recorte de lojas**: todas as lojas misturadas, uma linha por observação;
- **sem nº de amostras, sem frescor, sem comparação** — nada disso é derivável
  de linhas soltas sem uma janela.

Por isso ela **não era** o contrato da tela de comparação e não devia ser usada
como contrato novo. Quem precisa de "última referência por loja, na janela,
com recorte" usa `GET /products/{product_id}/prices`.

---

## 7. Evidência de execução

Teste de contrato: `tests/test_api_product_prices.py` — 24 testes em três
camadas (ASGI stubado; integração como dono do banco; integração como `hs_app`
com RLS).

Gate completo: `PYTHON=<venv>/bin/python ./scripts/run_tests.sh` (banco
descartável novo, cadeia `db/*.sql` do zero). Saída colada no card.

Plano de execução da leitura da janela (banco descartável, 2 pares semeados),
provando que o filtro de produto chega às varreduras **dentro** da função
(a função SQL é inlinada pelo planejador; não há varredura do titular inteiro):

```
Subquery Scan on w (actual time=0.182..0.227 rows=2 loops=1)
  ->  Nested Loop (...)
        ->  Unique  (actual time=0.063..0.064 rows=2 loops=1)
              ->  Seq Scan on price_refs pr (...)
                    Filter: ((user_id = '...'::uuid) AND (product_id = '...'::uuid))
        ->  GroupAggregate (...)
              ->  Seq Scan on price_refs pr_1 (...)
                    Filter: ((user_id = '...'::uuid) AND (product_id = '...'::uuid))
Execution Time: 0.411 ms
```

---

## 8. O que esta rota NÃO faz

- Não escreve nada: nenhuma tabela de catálogo, preço ou compra é tocada.
- Não calcula média ponderada por recência, nem por nº de amostras, nem entre
  unidades heterogêneas.
- Não classifica variação em faixas (±10% é apresentação).
- Não decide rótulo de "melhor preço" sozinha: devolve o fato e o estado.
- Não pagina: o recorte é o conjunto de lojas elegíveis, que é pequeno por
  construção (lojas do titular com observação daquele produto).
- Não usa `v_best_price` nem `v_current_prices`: as duas ignoram a janela e
  `v_best_price` só devolve produto com `store_count > 1`, escondendo o caso de
  loja única que a P07 manda mostrar como observação.
- Não altera a rota legada de `price_refs` (§6) nem o pacote do front-end.

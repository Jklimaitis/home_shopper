# Contrato do resumo de mercado do recorte — TASK-FE-MKT (P02, P04 = A, P08 = A)

Data: 2026-11-01 · Task: `t_cd38b075` (TASK-FE-MKT) · Branch: `wt/t_cd38b075`
Decisões aplicáveis: **P02** (resumo de mercado **não** é economia média: nenhum
campo "você economizou", nenhum percentual derivado), **P04 = A** (qualquer média
entre lojas é **simples**, do mesmo produto/unidade, sem peso por recência ou por
número de amostras) e **P08 = A** (bloco com recorte próprio e rotulado, sem
herdar filtro de outra tela). Autorização de execução: jonas, 2026-10-29 (onda 2,
última unidade) — apenas esta rota, sem commit/push/merge/deploy.
Consumidor: `t_03452835` (TASK-FE-003, Dashboard/Homepage).

Contrato do que a API entrega **nesta branch**, não uma intenção: a rota está
implementada em `api/main.py`, exercitada por `tests/test_api_market_summary.py`
(26 testes, três camadas) e publicada no `/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| Resumo de mercado do recorte | **não existia** (`api/main.py` tinha 26 rotas; nenhuma expunha agregado de mercado) | `GET /market-summary` |
| `v_market_summary` (db/023) | existe: ranking de loja por `price_index`, frescor fixo de 90 dias, sem janela e sem recorte | **não reutilizada** (ver §4.2) |
| Cobertura do recorte (texto de limite) | existe em `GET /coverage` (G11): `covered` × `in_scope` | inalterada |
| Preço por loja de **um** produto | existe em `GET /products/{product_id}/prices` (G07) | inalterada |

O SQL já existia; o que faltava era a rota. Esta entrega **não cria tabela, view
nem migração** — é leitura pura sobre `price_refs` (com RLS).

---

## 2. Autorização e escopo

- Exige `Authorization: Bearer *** (JWT `type=access`). Sem token ou token
  inválido → **401**, sem tocar no banco.
- O escopo é do **titular**: `user_id` entra no SQL como parâmetro (não é filtro
  aplicado depois de ler) e a conexão da aplicação (`hs_app`) tem RLS por
  `app.user_id` como segunda barreira.
- `422` para `window_days` fora de 1..365, `limit` fora de 1..200, `as_of` que
  não é `YYYY-MM-DD` e `store_ids` que não é UUID — validação antes de qualquer
  leitura.
- `404 {"detail": "Loja não encontrada"}` quando algum `store_ids` pedido não
  existe no cadastro (loja do recorte não é inventada).
- `503 {"detail": "Resumo de mercado indisponível"}` quando a consulta de totais
  não devolve linha: é banco fora do contrato, não "sem mercado".

---

## 3. A rota

### 3.1 `GET /market-summary`

| Parâmetro | Padrão | Regra |
|---|---|---|
| `window_days` | 30 | 1..365 (os presets da tela: 7/30/90/180/365, decisão D10) |
| `as_of` | ausente | âncora da janela (`YYYY-MM-DD`); ausente = **última observação do titular no recorte**, nunca `CURRENT_DATE` |
| `store_ids` | ausente | recorte explícito de lojas (`?store_ids=a&store_ids=b`), repetível; ausente = todas as lojas com observação do titular |
| `limit` | 50 | 1..200; a ordem é total, então o limite não esconde empate |

Corpo real, com fixture sintética (titular com ARROZ em três lojas na unidade G,
LEITE em uma loja e ÓLEO em G numa loja e UN em outra; janela de 30 dias
encerrada em 2026-10-05):

```json
{
  "scope": {
    "label": "resumo de mercado — recorte próprio do titular: todas as 3 loja(s) com observação, janela de 30 dias encerrada em 2026-10-05; 4 de 4 linha(s) produto/unidade, fim da lista (limite 50); 1 linha(s) com base comparável, 2 com unidade mista; preço mediano/mínimo só onde a base é comparável",
    "recut_rule": "P08 = A: bloco com recorte proprio e rotulado -- apenas as observacoes do titular autenticado, sem herdar filtro de produto, loja, categoria ou janela de outra tela",
    "store_mode": "ALL_WITH_OBSERVATIONS",
    "store_ids": [
      "7f8f8f8f-0000-4000-8000-0000000000a1",
      "7f8f8f8f-0000-4000-8000-0000000000b1",
      "7f8f8f8f-0000-4000-8000-0000000000c1"
    ],
    "window_days": 30,
    "as_of": "2026-10-05",
    "window_start": "2026-09-06",
    "window_end": "2026-10-05",
    "window_rule": "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas; a janela seleciona, por loja, a ULTIMA observacao dentro dela; as_of ausente = a ultima observacao do titular NO RECORTE, nunca CURRENT_DATE",
    "stores_rule": "lojas do recorte: as de store_ids (inclusive as que nao tem observacao) ou, sem store_ids, todas as lojas em que o titular tem observacao de preco em QUALQUER data",
    "products_rule": "produtos do recorte: os que tem ao menos uma observacao de preco do titular nas lojas do recorte DENTRO da janela -- o catalogo global nao e denominador",
    "aggregate_rule": "P04 = A: a linha e por (produto, base_unit) e cada loja contribui com UMA observacao (a ultima dentro da janela); `median_price` e a mediana dessas observacoes (media aritmetica exata dos dois centrais quando o numero de lojas e par, em NUMERIC -- sem float) e `min_price` o menor deles. Media simples: sem peso por recencia e sem peso por numero de amostras. Preco mediano/minimo so onde a base e comparavel (>= 2 lojas e uma unica base_unit para o produto na janela)",
    "mixed_units_rule": "unidade heterogenea nunca e agregada (mesma regra de MIXED_UNITS do G07): `base_unit` e chave da linha, e um produto com G e ML na janela vem em DUAS linhas, cada uma com as lojas daquela unidade; como a base do produto deixa de ser uma so, `median_price`/`min_price` sao nulos nas duas (state = MIXED_UNITS) -- a ausencia nao vira zero nem media entre unidades",
    "mixed_units_label": "produto com mais de uma unidade-base na janela: nenhum preco mediano ou minimo e publicado entre unidades diferentes -- cada linha traz as lojas e os precos da SUA unidade",
    "no_comparable_label": "uma unica loja com preco nesta unidade na janela: nao existe comparacao entre lojas para resumir, entao `median_price`/`min_price` sao nulos (a ausencia nao e zero)",
    "no_base_label": "sem observacao de preco na janela para o recorte",
    "ordering": "state (COMPARABLE, SINGLE_STORE_OBSERVATION, MIXED_UNITS), product_name ASC, base_unit ASC, product_id ASC",
    "ordering_rule": "linhas comparaveis primeiro; o desempate vai do rotulo ao id (product_name, base_unit, product_id) -- chave total, porque (produto, base_unit) e unico nesta resposta; `base_unit` compara como TEXTO (G, ML, UN), nao pela ordem do enum do banco; `limit` corta a cauda e `total` conta o recorte inteiro, entao duas chamadas devolvem a mesma ordem",
    "limit": 50,
    "returned": 4,
    "total": 4,
    "has_more": false
  },
  "coverage": {
    "stores_with_observation": 3,
    "products_with_observation": 3,
    "observations_in_window": 6,
    "earliest_observation_date": "2026-10-02",
    "latest_observation_date": "2026-10-05",
    "coverage_rule": "cobertura DESTE bloco de resumo: contadores das observacoes do recorte na janela, o denominador do agregado de preco -- NAO e o bloco GET /coverage (G11, que tem recorte proprio e compara covered x in_scope) nem e indicador de economia/percentual (P02); cobertura e preco vivem em blocos separados porque respondem perguntas diferentes"
  },
  "prices": [
    {
      "product_id": "7f8d8d8d-0000-4000-8000-000000000001",
      "product_name": "ARROZ RESUMO MERCADO 5KG",
      "base_unit": "G",
      "store_count": 3,
      "product_unit_count": 1,
      "state": "COMPARABLE",
      "median_price": "12.00000000",
      "min_price": "10.00000000",
      "stores": [
        {
          "store_id": "7f8f8f8f-0000-4000-8000-0000000000a1",
          "store_name": "Synthetic Market Market A",
          "price": "10.00000000",
          "observed_at": "2026-10-05",
          "samples": 1
        },
        {
          "store_id": "7f8f8f8f-0000-4000-8000-0000000000b1",
          "store_name": "Synthetic Market Market B",
          "price": "12.00000000",
          "observed_at": "2026-10-04",
          "samples": 1
        },
        {
          "store_id": "7f8f8f8f-0000-4000-8000-0000000000c1",
          "store_name": "Synthetic Market Market C",
          "price": "20.00000000",
          "observed_at": "2026-10-02",
          "samples": 1
        }
      ]
    },
    {
      "product_id": "7f8d8d8d-0000-4000-8000-000000000002",
      "product_name": "LEITE RESUMO MERCADO 1L",
      "base_unit": "G",
      "store_count": 1,
      "product_unit_count": 1,
      "state": "SINGLE_STORE_OBSERVATION",
      "median_price": null,
      "min_price": null,
      "stores": [
        {
          "store_id": "7f8f8f8f-0000-4000-8000-0000000000b1",
          "store_name": "Synthetic Market Market B",
          "price": "0.00400000",
          "observed_at": "2026-10-05",
          "samples": 1
        }
      ]
    },
    {
      "product_id": "7f8d8d8d-0000-4000-8000-000000000003",
      "product_name": "OLEO RESUMO MERCADO 900ML",
      "base_unit": "G",
      "store_count": 1,
      "product_unit_count": 2,
      "state": "MIXED_UNITS",
      "median_price": null,
      "min_price": null,
      "stores": [
        {
          "store_id": "7f8f8f8f-0000-4000-8000-0000000000a1",
          "store_name": "Synthetic Market Market A",
          "price": "0.00900000",
          "observed_at": "2026-10-05",
          "samples": 1
        }
      ]
    },
    {
      "product_id": "7f8d8d8d-0000-4000-8000-000000000003",
      "product_name": "OLEO RESUMO MERCADO 900ML",
      "base_unit": "UN",
      "store_count": 1,
      "product_unit_count": 2,
      "state": "MIXED_UNITS",
      "median_price": null,
      "min_price": null,
      "stores": [
        {
          "store_id": "7f8f8f8f-0000-4000-8000-0000000000c1",
          "store_name": "Synthetic Market Market C",
          "price": "7.99000000",
          "observed_at": "2026-10-03",
          "samples": 1
        }
      ]
    }
  ]
}
```

### 3.2 Campos de cada linha de `prices`

| Campo | Regra |
|---|---|
| `product_id`, `product_name` | produto canônico e nome exibível |
| `base_unit` | `UN`/`G`/`ML` — **chave da linha** junto com o produto |
| `store_count` | lojas com observação **daquela unidade** dentro da janela |
| `product_unit_count` | unidades distintas do produto na janela; `> 1` = base ambígua |
| `state` | `COMPARABLE` (≥ 2 lojas e uma única unidade), `SINGLE_STORE_OBSERVATION` (1 loja) ou `MIXED_UNITS` (`product_unit_count > 1`) |
| `median_price` | mediana das últimas observações das lojas; **só em `COMPARABLE`**, nulo nas outras duas |
| `min_price` | menor preço entre as lojas; **só em `COMPARABLE`**, nulo nas outras duas |
| `stores[]` | as observações que sustentam a linha: `store_id`, `store_name`, `price` (base_price), `observed_at`, `samples` (observações daquela loja na janela) |

Decimal vai no fio **como string** (`"12.00000000"`, `"0.00400000"`); data ISO
(`YYYY-MM-DD`); contadores inteiros.

### 3.3 Bloco `coverage` (separado do preço)

`stores_with_observation`, `products_with_observation`,
`observations_in_window`, `earliest_observation_date`,
`latest_observation_date` e `coverage_rule`. É o **denominador do agregado**
(quantas lojas e produtos sustentam o resumo), não o texto de limite da tela.

---

## 4. Regras de produto

### 4.1 P02 — resumo de mercado não é economia

A rota publica preço por unidade-base, mediana e mínimo. **Não** publica
economia, desconto, "você economizou", percentual de economia nem diferença
percentual entre lojas — esses números não existem no payload, e o teste
`test_the_payload_never_carries_an_economy_indicator` varre todas as chaves do
corpo para garantir isso. O resumo descreve o mercado do recorte; quem escreve
o benefício financeiro é a tela, com dado próprio, não com um campo desta rota.

### 4.2 P04 = A — média simples, mesma unidade, sem peso

- A linha é por `(produto, base_unit)` e cada loja contribui com **uma**
  observação: a última dela **dentro da janela**. Uma observação de ontem e uma
  de 29 dias pesam igual; `samples` é informado e **não** pondera.
- `median_price` é a mediana dessas observações, calculada em **NUMERIC**: número
  ímpar de lojas → o valor central; par → média aritmética **exata** dos dois
  centrais, arredondada a 8 casas (mesma escala de `base_price`). Nada de
  `percentile_cont` em `double precision`, que devolveria `11.000000000000002`.
- `min_price` é o menor `base_price` entre as lojas da linha.
- **`v_market_summary` (db/023) não é reutilizada**: ela fixa o frescor em 90
  dias (aqui a janela é parâmetro), normaliza `base_price` de unidades
  diferentes contra o mesmo mínimo (mistura G e ML no `price_index`) e não aceita
  recorte de lojas. Publicar `price_index` seria, além de tudo, um "ranking"
  que P02 não pede. O SQL desta rota lê `price_refs` com as mesmas regras de
  janela de `price_window`/db/016.

### 4.3 Comparável é uma condição, e a ausência não vira zero

`median_price`/`min_price` só são publicados com `state = COMPARABLE`: pelo menos
**duas lojas** com observação na unidade **e** uma única `base_unit` para o
produto na janela. Fora disso:

| `state` | Quando | Agregados |
|---|---|---|
| `SINGLE_STORE_OBSERVATION` | uma loja só naquela unidade | `null` (não há comparação entre lojas para resumir) |
| `MIXED_UNITS` | o produto tem mais de uma unidade na janela | `null` em todas as linhas do produto (a base não é uma só) |

A ausência é **o dado**: `0` afirmaria um preço que ninguém observou. As
observações individuais continuam em `stores[]` — a tela pode mostrar o fato
mesmo quando não existe agregado.

### 4.4 Unidades heterogêneas (mesma regra de `MIXED_UNITS` do G07)

`base_unit` é chave da linha, então G e ML **nunca** entram no mesmo cálculo: um
produto observado em G numa loja e ML em outra vem em **duas linhas**, cada uma
com as lojas e os preços da sua unidade, e `product_unit_count = 2` avisa que a
base do produto é ambígua — o que zera os agregados nas duas (§4.3).

### 4.5 Janela ancorada no dado, inclusiva nas duas pontas

`janela = [as_of - (window_days - 1), as_of]`, a mesma aritmética de
`price_window`/db/016. `as_of` ausente = a última observação **do titular no
recorte** — nunca `CURRENT_DATE`: ancorar em hoje esvaziaria todo o histórico de
um fixture de 2026, e faria o painel ficar em zero sem ninguém perceber.

### 4.6 P08 = A — recorte próprio e rotulado

Só as observações do titular autenticado, com recorte de lojas **explícito ou
derivado do próprio acervo**, ecoado em `scope.store_ids`. A rota **não** aceita
`q`, `category_id`, `page` nem qualquer filtro de outra tela; o recorte viaja em
`scope.label`/`scope.recut_rule`. Loja pedida e sem observação continua no
recorte (`store_mode = EXPLICIT`) e simplesmente não aparece em `prices`.

### 4.7 Cobertura separada do preço

`coverage` responde "quantas lojas e produtos do recorte têm observação na
janela" e é o denominador do agregado. Ela **não** é `GET /coverage` (G11), que
tem recorte próprio e compara `covered` × `in_scope`, e **não** publica
percentual (P02). Dois blocos porque são duas perguntas: o texto de limite da
tela continua vindo do G11.

### 4.8 Ordem e limite

`state` (COMPARABLE → SINGLE_STORE_OBSERVATION → MIXED_UNITS), `product_name
ASC`, `base_unit ASC`, `product_id ASC` — chave **total**, porque
`(produto, base_unit)` é único nesta resposta. `base_unit` compara como texto
(G < ML < UN), não pela ordem do enum do banco: a ordem declarada é a ordem
entregue. `limit` corta a cauda e `total`/`has_more` contam o recorte inteiro.

---

## 5. Erros

| Situação | Resposta |
|---|---|
| Sem token / token inválido | `401` |
| `window_days` fora de 1..365 | `422` |
| `limit` fora de 1..200 | `422` |
| `as_of` que não é `YYYY-MM-DD` | `422` |
| `store_ids` que não é UUID | `422` |
| Loja de `store_ids` inexistente | `404 {"detail": "Loja não encontrada"}` |
| Titular sem observação no recorte | `200` com `prices: []`, `scope.as_of: null`, contadores `0`, `no_base_label` |
| Totais sem linha (banco fora do contrato) | `503 {"detail": "Resumo de mercado indisponível"}` |

`422`/`401` acontecem **antes** de qualquer acesso ao banco (provado com cursor
stubado que registra as consultas).

---

## 6. Testes

`tests/test_api_market_summary.py` — **26 testes**, três camadas:

1. **ASGI, banco stubado (12)**: 401 sem consultar o banco; 422 de
   `window_days`/`limit`/`as_of`/`store_ids` sem consultar o banco; 404 de loja
   inexistente; formato no fio (Decimal como string, `scope` completo, blocos
   `coverage` e `prices` separados); ausência de qualquer chave de economia
   (P02); linha de loja única com agregados nulos e o fato preservado em
   `stores[]`; unidade mista em duas linhas sem agregado; recorte vazio com
   âncora nula; totais do recorte × página; `503` quando os totais não voltam.
2. **Integração, papel dono (12)**: mediana exata com 3 e com 2 lojas (ímpar e
   par, em NUMERIC) e `min_price`; última observação da loja dentro da janela
   com `samples`; janela inclusiva nas duas pontas e ancorada no dado;
   `as_of` movendo a janela; loja única sem agregado; unidade mista em duas
   linhas com nulos; cobertura como contador separado (observação fora da janela
   não entra); recorte explícito de lojas (inclusive loja sem observação);
   recorte repetido ecoado uma vez; ordem determinística + limite + totais;
   titular sem observações; 404/422 de `store_ids`.
3. **Integração, `hs_app` + RLS (2)**: o preço do outro titular não entra no
   agregado, na cobertura nem na âncora padrão; recorte de loja que só o outro
   titular comprou é vazio.

Comando do gate (mesmo da CI):

```
./scripts/run_tests.sh
```

---

## 7. O que esta rota NÃO faz

- Não publica economia, desconto, percentual nem diferença percentual (P02).
- Não publica "ranking de loja por índice": o `price_index` da view de db/023 não
  é exposto nem recalculado.
- Não agrega unidades diferentes; não pondera por recência nem por amostras.
- Não herda filtro de outra tela e não aceita recorte por produto/categoria (P08).
- Não substitui `GET /coverage` (G11): a cobertura aqui é denominador do resumo.
- Não cria, atualiza nem grava nada: leitura pura, sem migração e sem view nova.

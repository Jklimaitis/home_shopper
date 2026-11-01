# Contrato de leitura da movimentação de preço por produto/loja — TASK-FE-MOV (P06 = A, P08 = A)

Data: 2026-10-29 · Task: `t_a2d0220e` (TASK-FE-MOV) · Branch: `wt/t_a2d0220e`
Decisões aplicáveis: **P06 = A** (faixa de estabilidade ±10% com limites
**inclusivos**; a classificação é da tela), **P01/P02** (variação é dado de
comparação, não "oportunidade"/economia) e **P08 = A** (bloco com recorte próprio
e rotulado). Autorização de execução: jonas, 2026-10-29 (onda 2, par 2) — apenas
esta rota, sem commit/push/merge/deploy.
Consumidor: TASK-FE-003 (Dashboard, `t_03452835`), bloco "variação de preço na
janela".

Contrato do que a API entrega **nesta branch**, não uma intenção: a rota está
implementada em `api/main.py`, exercitada por `tests/test_api_price_movements.py`
(24 testes, três camadas) e publicada no `/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| Movimentação de preço por produto/loja/unidade | **não existia** (`api/main.py` tinha 22 rotas; nenhuma expunha a variação) | `GET /price-movements` |
| `v_price_movements` (db/023) | existe: última observação contra a anterior do par, `gap_days`, `var_pct`, `samples_30d`, sem `CURRENT_DATE` | **reutilizada**, não reescrita |
| Variação de **um** produto contra as outras lojas | existe em `GET /products/{product_id}/prices` (`price_change_pct`, `vs_comparator_mean_pct`) | inalterado |

O SQL já existia; o que faltava era a rota. Esta entrega **não cria tabela,
view nem migração**.

---

## 2. Autorização e escopo

- Exige `Authorization: Bearer ***` (JWT `type=access`). Sem token ou token
  inválido → **401**, sem tocar no banco.
- O escopo é do **titular**: `user_id` entra no SQL como parâmetro (não é filtro
  aplicado depois de ler) e a conexão da aplicação (`hs_app`) tem RLS por
  `app.user_id` como segunda barreira. `v_price_movements` é
  `security_invoker = true`, então a RLS de `price_refs` vale também para a view.
- `422` para `window_days` fora de 1..365, `limit` fora de 1..200 e `as_of` que
  não é `YYYY-MM-DD` — validação antes de qualquer leitura.
- `503 {"detail": "Movimentação indisponível"}` quando a consulta de totais não
  devolve linha: é banco fora do contrato, não "sem movimento".

---

## 3. A rota

### 3.1 `GET /price-movements`

| Parâmetro | Padrão | Regra |
|---|---|---|
| `window_days` | 30 | 1..365 (os presets da tela: 7/30/90/180/365, decisão D10) |
| `as_of` | ausente | âncora da janela (`YYYY-MM-DD`); ausente = **última observação do titular**, nunca `CURRENT_DATE` |
| `limit` | 50 | 1..200; a ordem é total, então o limite não esconde empate |

Corpo, com o fixture sintético da suíte (titular com ARROZ em G e ML na loja A,
ÓLEO na loja B e LEITE na loja B; janela de 30 dias encerrada em 2026-10-05):

```json
{
  "scope": {
    "label": "movimentação de preço — recorte próprio do titular: janela de 30 dias encerrada em 2026-10-05; 4 de 4 par(es) produto/loja/unidade, fim da lista (limite 50); 1 par(es) com mais de uma unidade; observação mais recente primeiro",
    "recut_rule": "P08 = A: bloco com recorte proprio e rotulado -- apenas as observacoes do titular autenticado, sem herdar filtro de produto, loja, categoria ou janela de outra tela",
    "window_days": 30,
    "as_of": "2026-10-05",
    "window_start": "2026-09-06",
    "window_end": "2026-10-05",
    "window_rule": "janela = [as_of - (window_days - 1), as_of], inclusiva nas duas pontas; a janela seleciona o par pela ULTIMA observacao dentro dela; as_of ausente = a ultima observacao do titular, nunca CURRENT_DATE",
    "comparison_rule": "var_pct e a variacao exata da ultima observacao do par (produto, loja, base_unit) contra a observacao ANTERIOR do MESMO par e da MESMA unidade, em qualquer data; gap_days e a distancia entre as duas e previous_observed_at e a data da anterior. Sem observacao anterior, var_pct/previous_price/gap_days sao nulos (nunca 0) e `state` diz por que",
    "ordering": "observed_at DESC, product_name ASC, store_name ASC, base_unit ASC, product_id ASC, store_id ASC",
    "ordering_rule": "observacao mais recente primeiro; o desempate vai do rotulo ao id (product_name, store_name, base_unit, product_id, store_id) -- chave total, porque (produto, loja, base_unit) e unico nesta resposta; duas chamadas devolvem a mesma ordem",
    "limit": 50,
    "returned": 4,
    "total": 4,
    "has_more": false,
    "threshold_pct": "10",
    "threshold_rule": "P06 = A: a faixa de estabilidade e +-10% INCLUSIVO e ela e da TELA -- esta rota nao classifica o movimento nem publica queda/alta/estavel; entrega `var_pct` exato (2 casas decimais, Decimal no fio, sem float) e `samples`",
    "mixed_units_rule": "unidade heterogenea nunca e agregada no mesmo item (mesma regra de MIXED_UNITS do G07): a linha e por (produto, loja, base_unit), e um par com G e ML na janela aparece em DUAS linhas, cada uma com seu preco e sua variacao; `pair_unit_count` > 1 avisa que o par tem mais de uma unidade na janela -- nenhuma media, soma ou comparacao entre unidades e publicada",
    "mixed_unit_pairs": 1,
    "no_pair_label": "primeira observacao deste par na base: nao existe preco anterior para comparar (var_pct nulo, nunca 0)",
    "no_variation_base_label": "o par tem observacao anterior, mas ela nao permite calcular variacao (preco anterior igual a zero): var_pct nulo, nunca 0",
    "no_base_label": "sem observacao de preco na janela"
  },
  "movements": [
    {
      "product_id": "7f7b7b7b-0000-4000-8000-000000000001",
      "product_name": "ARROZ MOVIMENTO 5KG",
      "store_id": "7f7f7f7f-0000-4000-8000-0000000000a1",
      "store_name": "Synthetic Movement Market A",
      "base_unit": "G",
      "price": "0.02250000",
      "observed_at": "2026-10-05",
      "previous_price": "0.02300000",
      "previous_observed_at": "2026-09-27",
      "var_pct": "-2.17",
      "samples": 3,
      "gap_days": 8,
      "pair_unit_count": 2,
      "state": "COMPARED"
    },
    {
      "product_id": "7f7b7b7b-0000-4000-8000-000000000003",
      "product_name": "OLEO MOVIMENTO 900ML",
      "store_id": "7f7f7f7f-0000-4000-8000-0000000000b1",
      "store_name": "Synthetic Movement Market B",
      "base_unit": "UN",
      "price": "8.49000000",
      "observed_at": "2026-10-05",
      "previous_price": null,
      "previous_observed_at": null,
      "var_pct": null,
      "samples": 1,
      "gap_days": null,
      "pair_unit_count": 1,
      "state": "NO_PREVIOUS"
    },
    {
      "product_id": "7f7b7b7b-0000-4000-8000-000000000001",
      "product_name": "ARROZ MOVIMENTO 5KG",
      "store_id": "7f7f7f7f-0000-4000-8000-0000000000a1",
      "store_name": "Synthetic Movement Market A",
      "base_unit": "ML",
      "price": "0.00440000",
      "observed_at": "2026-10-04",
      "previous_price": "0.00400000",
      "previous_observed_at": "2026-09-15",
      "var_pct": "10.00",
      "samples": 2,
      "gap_days": 19,
      "pair_unit_count": 2,
      "state": "COMPARED"
    },
    {
      "product_id": "7f7b7b7b-0000-4000-8000-000000000002",
      "product_name": "LEITE MOVIMENTO 1L",
      "store_id": "7f7f7f7f-0000-4000-8000-0000000000b1",
      "store_name": "Synthetic Movement Market B",
      "base_unit": "ML",
      "price": "0.00410000",
      "observed_at": "2026-10-02",
      "previous_price": null,
      "previous_observed_at": null,
      "var_pct": null,
      "samples": 1,
      "gap_days": null,
      "pair_unit_count": 1,
      "state": "NO_PREVIOUS"
    }
  ]
}
```

### 3.2 Campos de cada linha

| Campo | Fonte | Regra |
|---|---|---|
| `product_id`, `product_name` | `products` | o produto do par |
| `store_id`, `store_name` | `stores` | a loja do par |
| `base_unit` | `price_refs.base_unit` | a unidade **desta** linha (`UN`/`G`/`ML`); preço nunca sai sem ela |
| `price` | `price_refs.base_price` | preço da última observação **dentro da janela**, na `base_unit` acima |
| `observed_at` | `price_refs.ref_date` | data dessa observação |
| `previous_price` | `v_price_movements.prev_price` | observação **anterior do mesmo par e da mesma unidade**, em qualquer data; nulo quando não existe |
| `previous_observed_at` | `v_price_movements.prev_date` | data dessa anterior |
| `var_pct` | `v_price_movements.var_pct` | variação exata (2 casas, `NUMERIC` → string no fio); `null` quando não há base de comparação — **nunca 0** |
| `samples` | contagem na janela | nº de observações do par/unidade **dentro da janela pedida** (não o `samples_30d` fixo da view) |
| `gap_days` | `v_price_movements.gap_days` | dias entre `previous_observed_at` e `observed_at`; `null` sem anterior |
| `pair_unit_count` | contagem na janela | unidades distintas do par `(produto, loja)` na janela; `> 1` = par com unidade heterogênea |
| `state` | derivado | `COMPARED` (há `var_pct`), `NO_PREVIOUS` (primeira observação do par), `NO_VARIATION_BASE` (há anterior, mas preço anterior zero) |

### 3.3 Campos de `scope`

`label`, `recut_rule`, `window_days`, `as_of`, `window_start`, `window_end`,
`window_rule`, `comparison_rule`, `ordering`, `ordering_rule`, `limit`,
`returned`, `total`, `has_more`, `threshold_pct`, `threshold_rule`,
`mixed_units_rule`, `mixed_unit_pairs`, `no_pair_label`,
`no_variation_base_label`, `no_base_label`.

`total` conta o **recorte inteiro** (todos os pares), não a página: `has_more` e
o rótulo não mudam conforme o `limit`.

---

## 4. Regras de produto

### 4.1 P06 = A — o limiar em um lugar só

A faixa de estabilidade é **±10% inclusive** e é aplicada **na tela**. Esta rota
não publica queda/alta/estável: `v_price_movements.movement_class` existe no
banco e **não sai daqui**. O que sai é `var_pct` exato (`-10.00` é `-10.00`,
nunca `-9.999999`) mais `samples`, e o limiar declarado em
`scope.threshold_pct`/`scope.threshold_rule`. Duas superfícies decidindo a classe
divergem em silêncio na primeira mudança de limiar.

Borda coberta por teste nas duas camadas: `10.00 → 9.00` = `-10.00` e
`10.00 → 11.00` = `10.00`.

### 4.2 P01/P02 — variação é comparação, não "oportunidade"

Nenhum campo diz economia, desconto, oportunidade ou "melhor preço". São preço,
unidade, **as duas datas**, a variação numérica e o nº de amostras.

### 4.3 Janela ancorada no dado, inclusiva nas duas pontas

`janela = [as_of - (window_days - 1), as_of]`, a mesma aritmética de
`price_window`/db/016. `as_of` ausente = a última observação **do titular** —
nunca `CURRENT_DATE`: ancorar em hoje esvaziaria todo o histórico. A janela
seleciona o par pela **última observação dentro dela**; `samples` conta as
observações do par/unidade nessa janela (por isso `window_days` chega de fato ao
contador, o que o `samples_30d` fixo da view não permitiria).

### 4.4 Comparação: contra a observação anterior do par, com a distância explícita

`var_pct`, `previous_price` e `gap_days` vêm do `LAG` da view sobre
`(user, product, store, base_unit)`, em **qualquer data**. Uma observação
anterior fora da janela continua sendo a base da variação: a rota publica
`gap_days` e `previous_observed_at` e a tela decide se aquilo é variação "da
janela" — inventar uma variação "de 30 dias" seria afirmar o que o dado não diz.
Sem anterior, os três campos vêm **nulos**, nunca 0 (0 afirmaria que o preço não
mudou).

### 4.5 Unidades heterogêneas (mesma regra de `MIXED_UNITS` do G07)

A linha é por `(produto, loja, base_unit)`. Um par observado em G e ML na janela
aparece em **duas linhas**, cada uma com o preço e a variação da sua unidade, e
`pair_unit_count = 2` avisa que aquele par tem mais de uma unidade. Nenhuma
média, soma ou comparação entre unidades é publicada — G e ML nunca entram no
mesmo item. `scope.mixed_unit_pairs` conta quantos pares do recorte estão nessa
situação.

### 4.6 P08 = A — recorte próprio e rotulado

Só as observações do titular autenticado. A rota **não** aceita `q`,
`category_id`, `page` nem qualquer filtro de outra tela; o recorte viaja em
`scope.label`/`scope.recut_rule`, não é implícito.

### 4.7 Ordem e limite

`ORDER BY observed_at DESC, product_name ASC, store_name ASC, base_unit ASC,
product_id ASC, store_id ASC` — chave **total**, porque `(produto, loja,
base_unit)` é único nesta resposta: não há empate, a ordem é estável entre
chamadas e `limit` não pula nem repete linha.

---

## 5. Erros

| Situação | Resposta |
|---|---|
| Sem token / token inválido | `401` |
| `window_days` fora de 1..365 | `422` |
| `limit` fora de 1..200 | `422` |
| `as_of` que não é `YYYY-MM-DD` | `422` |
| Titular sem observação na janela | `200` com `movements: []`, `scope.as_of` da âncora (ou `null` sem base), `no_base_label` |
| Totais sem linha (banco fora do contrato) | `503 {"detail": "Movimentação indisponível"}` |

`422`/`401` acontecem **antes** de qualquer acesso ao banco (provado com cursor
stubado que registra as consultas).

---

## 6. Testes

`tests/test_api_price_movements.py` — **24 testes**, três camadas:

1. **ASGI, banco stubado (12)**: 401 sem consultar o banco; 422 de
   `window_days`/`limit`/`as_of` sem consultar o banco; formato no fio (Decimal
   como string, datas ISO, todos os campos de `scope`); borda exata de ±10% sem
   classificação (`movement_class` ausente); par sem anterior com nulos;
   anterior que não permite calcular (`NO_VARIATION_BASE`); unidade mista em duas
   linhas nunca agregadas; recorte vazio com âncora nula; totais do recorte ×
   página; `503` quando os totais não voltam.
2. **Integração, papel dono (10)**: uma linha por par com a última observação da
   janela e `samples` correto; janela inclusiva nas duas pontas e ancorada no
   dado; `as_of` movendo a janela; `var_pct` exato nas duas bordas de ±10%;
   unidade mista em duas linhas; par sem anterior com nulos; anterior fora da
   janela com `gap_days`; `samples` da janela pedida (não 30 dias fixos); ordem
   determinística + limite + totais; âncora = última observação do titular (o
   dado mais recente de outro titular não move a âncora); titular sem
   observações.
3. **Integração, `hs_app` + RLS (2)**: o preço do outro titular não entra na
   lista, nos totais nem na âncora padrão.

Comando do gate (mesmo da CI):

```
./scripts/run_tests.sh
```

---

## 7. O que esta rota NÃO faz

- Não classifica o movimento nem publica o limiar aplicado (P06 é da tela).
- Não agrega unidades, lojas ou produtos: uma linha por par/unidade.
- Não herda filtro de outra tela e não aceita recorte por loja/produto (P08).
- Não cria alerta, não grava nada: é leitura pura.
- Não altera banco: nenhuma migração nova, nenhuma view nova.

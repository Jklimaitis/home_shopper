# Contrato de leitura do detalhe da loja — G10 (P04 = A, P08 = A)

Data: 2026-10-29 · Task: `t_febc571a` (TASK-FE-G10) · Branch: `wt/t_febc571a`
Decisões aplicáveis: **P04 = A** e **P08 = A** (`DEC-HS-FRONTEND-20261029-01 r1`,
commit `30774aa`), nos termos do card e da autorização de execução de jonas
(2026-10-29).
Consumidor: TASK-FE-005 (detalhe da loja).

Contrato do que a API entrega **nesta branch**, não uma intenção: a rota está
implementada em `api/main.py`, exercitada por `tests/test_api_store_detail.py`
(22 testes, três camadas) e publicada no `/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| Listar lojas | `GET /stores` (só o cabeçalho) | inalterado |
| Produtos de uma loja | **não existia** | `GET /stores/{store_id}/products` |
| Preço + data + amostras por produto | **não existia** (só `GET /price_refs`, que é do titular, não da loja) | no corpo da rota acima |
| Insumos do "vs média" (P04) | **não existia** | `comparators_count`, `comparators_mean`, `latest_comparator_date`, `comparator_store_ids` |
| Blocos de cobertura/fiscal (P08) | **não existia** | `coverage` e `coverage.fiscal`, com recorte próprio |

---

## 2. Autorização e escopo

- Exige `Authorization: Bearer *** (JWT `type=access`). Sem token ou token
  inválido → **401**, sem tocar no banco.
- O escopo é do **titular**: `user_id` vai no SQL como parâmetro (não é filtro
  aplicado depois de ler — a lição do achado ING-01) e a conexão da aplicação
  (`hs_app`) tem RLS por `app.user_id` como segunda barreira.
- `404 {"detail": "Loja não encontrada"}` para loja inexistente **e** para id
  que nem UUID é — mesma resposta, nada sobre terceiros. A loja existir não
  basta: sem nenhuma observação de preço do titular nela, a lista volta vazia
  (200), porque "não há dado deste titular" não é "essa loja não existe".
- `422` para paginação fora da faixa (`limit` 1..200, `offset` >= 0) e para
  `category_id` que não é UUID — a validação acontece antes de qualquer leitura.

---

## 3. A rota

### 3.1 `GET /stores/{store_id}/products`

Parâmetros de consulta (só a **lista**; ver §5):

| Parâmetro | Padrão | Regra |
|---|---|---|
| `q` | ausente | busca em `products.name`, `ILIKE` com os curingas escapados (`%`, `_`, `\` são texto digitado, não padrão) |
| `category_id` | ausente | UUID da categoria |
| `limit` | 50 | 1..200 |
| `offset` | 0 | >= 0 |

Corpo (exemplo do fixture sintético da suíte):

```json
{
  "store": {
    "id": "aaaaaaaa-0000-4000-8000-00000000000a",
    "name": "Synthetic Market A",
    "cnpj": "90000000000101",
    "ibge_code": "3550308",
    "trade_name": null
  },
  "comparison": {
    "window_days": 30,
    "window_rule": "por produto: [ref_date - (window_days - 1), ref_date], inclusiva nas duas pontas, ancorada na ultima referencia DESTA loja para o produto (a mesma aritmetica de price_window/db-016)",
    "comparators_scope": "outras lojas em que o proprio titular tem observacao do MESMO produto e da MESMA base_unit dentro da janela; uma referencia por loja (a mais recente); a loja desta rota nunca entra como comparadora",
    "mean_rule": "media aritmetica simples das referencias dos comparadores; sem ponderacao por recencia ou quantidade; nunca entre unidades diferentes",
    "no_base_label": "sem base comparável"
  },
  "page": { "limit": 50, "offset": 0, "matched": 3, "returned": 3, "has_more": false },
  "products": [
    {
      "product_id": "11111111-0000-4000-8000-000000000011",
      "name": "ARROZ BRANCO 5KG",
      "brand": null,
      "category": "Synthetic Food",
      "base_unit": "G",
      "price": "0.02500000",
      "ref_date": "2026-10-05",
      "samples": 2,
      "comparators_count": 2,
      "comparators_mean": "0.03250000",
      "latest_comparator_date": "2026-10-04",
      "comparator_store_ids": [
        "bbbbbbbb-0000-4000-8000-00000000000b",
        "cccccccc-0000-4000-8000-00000000000c"
      ]
    },
    {
      "product_id": "11111111-0000-4000-8000-000000000012",
      "name": "LEITE UHT 1L",
      "brand": null,
      "category": "Synthetic Food",
      "base_unit": "ML",
      "price": "0.00400000",
      "ref_date": "2026-10-02",
      "samples": 1,
      "comparators_count": null,
      "comparators_mean": null,
      "latest_comparator_date": null,
      "comparator_store_ids": null
    }
  ],
  "coverage": {
    "scope": "titular + esta loja; TODAS as observacoes de preco da loja. Recorte proprio: nao herda q/category_id/limit/offset da lista",
    "products": 3,
    "observations": 4,
    "first_ref_date": "2026-09-20",
    "last_ref_date": "2026-10-05",
    "fiscal": {
      "scope": "notas consolidadas do titular nesta loja (camada confiavel, purchase_notes e line_items). Recorte proprio: independe dos filtros da lista e nao deve ser comparado ao subconjunto filtrado",
      "notes": 2,
      "first_purchase_date": "2026-09-10",
      "last_purchase_date": "2026-10-02",
      "amount_paid_total": "150.50",
      "notes_with_access_key": 1,
      "notes_without_access_key": 1,
      "lines": 1
    }
  }
}
```

Tipos no fio (provados em `test_the_wire_format_is_the_declared_one`):

| Campo | Tipo JSON | Por quê |
|---|---|---|
| ids (`store.id`, `product_id`, ...) | string UUID | são colunas UUID |
| `price`, `comparators_mean` | **string decimal** com a escala da coluna (`NUMERIC(14,8)`) | dinheiro nunca vira `float`: `0.02500000` no fio é o número do banco |
| `amount_paid_total` | string decimal (`NUMERIC(12,2)`) | idem |
| datas | string `YYYY-MM-DD` | `date` |
| ausência de base | `null` | nunca `0`, nunca `[]` |

### 3.2 Por produto (P04)

| Campo | Regra |
|---|---|
| `price` | `base_price` da **última referência** do produto nesta loja, na unidade base |
| `ref_date` | data dessa última referência — é a **âncora** da janela |
| `base_unit` | `UN` / `G` / `ML`. O preço nunca deve ser exibido sem ela |
| `samples` | quantas observações do par (produto × loja × unidade) existem na janela `[ref_date-29, ref_date]`. Inclui a própria referência exibida, então é ≥ 1 |
| `comparators_count` | quantas **lojas** entraram na média (não quantas linhas de `price_refs`) |
| `comparators_mean` | média aritmética simples das referências dessas lojas |
| `latest_comparator_date` | a mais recente `ref_date` entre os comparadores |
| `comparator_store_ids` | o conjunto de comparadores (ids das lojas) |

Como cada termo de P04 foi lido:

- **"última referência"** — uma linha por produto × loja: a de maior `ref_date`
  em `price_refs`. Duas compras no mesmo dia já são uma linha
  (`uk_price_refs_user_product_store_date`), e a média **ponderada por
  quantidade** é do batch (`v_price_aggregation`), não desta rota.
- **"outras lojas elegíveis"** — lojas em que o **próprio titular** tem
  observação do mesmo produto e da mesma `base_unit` dentro da janela. Não
  existe preço de terceiro para comparar: `price_refs` é do titular, e a policy
  `price_refs_select_own` fecha o resto. A loja da rota **nunca** é comparadora.
- **"janela de 30 dias"** — `[ref_date-29, ref_date]`, inclusiva nas duas
  pontas, ancorada na **última referência desta loja** — a mesma aritmética de
  `price_window`/`db/016`. Ancorar em `current_date` esvaziaria todo histórico;
  ancorar na referência exibida mantém preço e média no **mesmo momento**
  (uma observação mais nova que a âncora não entra, e é isso que mantém o
  comparador comparável).
- **"mesma unidade"** — `base_unit` igual à da referência exibida. Comparar `G`
  com `ML` não dá erro de tipo (os dois são `NUMERIC`), dá erro de milhar: é o
  mesmo motivo pelo qual o schema não tem `KG`/`L`.
- **"empate → os dois"** — não se aplica aqui: esta rota não elege vencedor
  (§7). O que ela entrega é a média e o conjunto de comparadores, sem ordenação
  de "melhor".

### 3.3 Sem base comparável — nulo, nunca zero

Sem comparador, `comparators_count`, `comparators_mean`,
`latest_comparator_date` e `comparator_store_ids` vêm **todos nulos, juntos**,
e a tela escreve o rótulo de P04 — `comparison.no_base_label` =
`"sem base comparável"`. `0` seria outra afirmação, e falsa: "medi e deu zero"
/ "média de zero lojas". É a mesma regra de `db/016` para amostra insuficiente.

Com **um** comparador, `comparators_count = 1` e `comparators_mean` é o preço
daquela loja. O contador é o que deixa a tela dizer "1 loja comparada" em vez
de apresentar um número solitário como se fosse média (P07).

---

## 4. Por que a média e o contador são calculados no servidor

`comparators_mean` sai de **um** `avg()` em SQL, sobre o conjunto que a própria
rota definiu. A tela recebe o número pronto e não recalcula: duas
implementações da mesma média divergem em silêncio na primeira mudança de regra.

O que a tela ainda faz com os insumos é **apresentação**: comparar `price` com
`comparators_mean` e escolher o rótulo (acima/abaixo). Essa comparação não é
devolvida como campo porque P04 define a média e seus insumos, não uma
"posição" — e um `delta_pct` novo seria regra de produto inventada nesta
entrega.

---

## 5. Blocos de cobertura e fiscal (P08 = A)

Os dois blocos têm **recorte próprio e rotulado** (`scope`), e **não herdam**
`q`, `category_id`, `limit` nem `offset`:

| Bloco | Conta | Escopo |
|---|---|---|
| `coverage` | produtos com observação, observações, primeira e última data | titular + esta loja, **todas** as observações |
| `coverage.fiscal` | notas, período, total pago, notas com/sem chave de acesso, linhas | notas **consolidadas** do titular nesta loja (`purchase_notes`/`line_items`) |

Consequências declaradas:

- `coverage.products` é o total da loja, **não** `page.matched`: filtrar a lista
  não encolhe o painel. Testado em
  `test_list_filters_do_not_shrink_the_coverage_block` (filtro `q=ARROZ` +
  `limit=1` → 1 produto na lista, 3 produtos e 4 observações na cobertura).
- `coverage.fiscal.notes_without_access_key` é a cobertura fiscal em uma linha:
  nota sem chave existe, mas não é conferível contra a SEFAZ.
- O total fiscal **não** deve ser comparado ao subconjunto filtrado da lista —
  é exatamente o que o `scope` diz e o que a tela precisa escrever.

---

## 6. Invariante entre duas superfícies

`samples`, `price` e `ref_date` desta rota têm de coincidir com
`price_window(user, 30, as_of = ref_date)` para o mesmo par — duas superfícies,
uma aritmética (`db/016`). Provado por
`test_samples_and_price_agree_with_the_price_window_function`.

Não há janela por parâmetro: mudar a janela é mudar a decisão de produto (P04),
não um ajuste de tela.

---

## 7. O que este contrato NÃO faz

- Não elege "melhor preço" nem vencedor entre lojas (P07 é da tela de
  comparação); com um comparador, informa "1 loja comparada".
- Não calcula posição nem percentual de desvio (§4).
- Não pondera por recência, quantidade ou número de amostras.
- Não mistura unidades, nem produtos heterogêneos.
- Não aceita janela por consulta.
- Não lê preço de outro titular (RLS + parâmetro de escopo).
- Não escreve nada: é leitura pura.

---

## 8. Defeito encontrado no caminho (corrigido na fronteira)

`Store`, `Product`, `Category`, `User` e `PriceRef` anotavam ids de coluna
**UUID** como `str`. O pydantic v2 **não** converte `uuid.UUID` para `str`, então
`GET /stores`, `GET /products`, `GET /categories`, `GET /users` e
`GET /price_refs` respondiam **500** (`ResponseValidationError`) assim que o
banco devolvia uma linha — não havia teste cobrindo essas rotas com dado.

A correção é a anotação passar a ser a da coluna (`UUID`); **o fio não muda**:
UUID serializa como string, igual ao que a rota pretendia devolver. A regressão
fica em `test_catalogue_models_accept_the_uuid_columns_the_database_returns`.

---

## 9. Evidência de execução

Gate completo, banco descartável novo (`./scripts/run_tests.sh`):

```
=== guard de dado pessoal ===
guard: OK -- 192 arquivo(s) do indice verificado(s), nenhum padrao bloqueado

=== suite Python ===
Ran 367 tests -- OK (declarados: 367, zero pulados)

=== GATE VERDE ===
banco limpo: cadeia db/*.sql + seeds | provas SQL | guard | suite Python
```

Provas SQL no mesmo gate: `rls_isolation.log` 45 asserções, `rls_hardening.log`
6, `rls_mutation.log` 9, `session_store.log` 39, smoke test 14 blocos / 104
menções de PASS — nenhum `FAIL`.

Os 22 testes de `tests/test_api_store_detail.py` estão nas três camadas:

- **ASGI (banco stubado):** 401 sem token e sem consulta ao banco; 404 de loja
  inexistente e de id que não é UUID (sem ler preço); 422 de paginação;
  formato no fio (id string, dinheiro string decimal, nulo nulo); regressão dos
  tipos UUID dos modelos de catálogo.
- **Integração (banco descartável, papel dono):** última referência por loja,
  janela inclusiva nas duas pontas (uma observação depois da âncora e uma antes
  da borda ficam de fora), unidade diferente não compara, base ausente → nulos,
  um comparador, amostras contra `price_window`, filtros que não encolhem a
  cobertura, bloco fiscal, filtro de categoria, paginação com total filtrado,
  curinga literal, loja sem compra do titular (200, lista vazia, cobertura
  zerada, data nula) e 404 de loja inexistente.
- **Integração com `hs_app` + RLS:** o preço do outro titular não aparece como
  preço da loja, não vira comparador, e não entra na cobertura nem no fiscal.

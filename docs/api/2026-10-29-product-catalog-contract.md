# Contrato da descoberta de catálogo — G06 (P08 = A)

Data: 2026-10-29 · Task: `t_a3a0e7da` (TASK-FE-G06) · Branch: `wt/t_a3a0e7da`
Decisão aplicável: **P08 = A** (filtros são de descoberta/comparação; blocos de
cobertura têm recorte próprio). Execução autorizada por jonas em 2026-10-29
(onda 2, par 1), sem commit/push/merge/deploy.

Contrato do que a API entrega **nesta branch**, não uma intenção: a rota está em
`api/main.py`, exercitada por `tests/test_api_products_catalog.py` (24 testes,
três camadas + a camada de query string) e publicada no `/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes (main `66634ae`) | Depois |
|---|---|---|
| Descoberta do catálogo | `GET /products` sem **nenhum** parâmetro: `SELECT ... ORDER BY name`, array cru de `Product` | `GET /products` com `q`, `category_id`, `sort`, `limit`, `offset` e página no corpo |
| Categoria por produto na descoberta | **não existia** (`Product` não expõe categoria — G06 aberto desde 2026-10-18) | `category_id` e `category` (nome) por produto |
| Total filtrado / paginação | **não existia** | `page.matched` / `page.returned` / `page.has_more` |
| Array cru de `Product` | era o corpo de `GET /products` | continua em `GET /products/list` (superfície v1 congelada) |
| `GET /products/search?q=` | filtra só por nome | inalterado |
| `GET /categories` | devolve as categorias | inalterado |

A assimetria que o card nomeia era real: `GET /stores/{store_id}/products` já
filtrava por `q`/`category_id`; o catálogo não filtrava por nada.

---

## 2. Autorização e escopo

- Rota **pública**, sem `Authorization`. O catálogo é compartilhado e não tem
  recorte por titular (ADR-0004): `products` e `categories` não estão sob RLS,
  e a conexão é a da aplicação **sem** `app.user_id` (`get_connection()` sem
  argumento — provado em teste ASGI e na camada `hs_app`).
- `422` para paginação fora da faixa (`limit` 1..200, `offset` >= 0), para
  `category_id` que não é UUID e para `sort` fora da lista — a validação acontece
  antes de qualquer leitura (teste com banco stubado que falha se houver consulta).
- `503` (`Banco de dados temporariamente indisponível`) quando o banco não
  responde — o handler que já existia.

---

## 3. A rota

### 3.1 `GET /products`

| Parâmetro | Padrão | Regra |
|---|---|---|
| `q` | ausente | busca em `products.name`, `ILIKE`, com os curingas escapados (`%`, `_`, `\` são texto digitado, não padrão) |
| `category_id` | ausente | UUID da categoria; produto com `category_id IS NULL` **não** casa |
| `sort` | `name` | `name` ou `category` (whitelist: o texto do cliente escolhe uma chave, nunca entra no SQL) |
| `limit` | 50 | 1..200 |
| `offset` | 0 | >= 0 |

Corpo (exemplo do fixture sintético da suíte):

```json
{
  "page": {"limit": 2, "offset": 0, "matched": 5, "returned": 2, "has_more": true},
  "products": [
    {"id": "…a1", "name": "AAA ARROZ 1F2E3D4C", "brand": null, "base_unit": "G",
     "category_id": "…c1", "category": "AAZ Synthetic Food 1F2E3D4C"},
    {"id": "…a2", "name": "BBB LEITE 1F2E3D4C", "brand": null, "base_unit": "ML",
     "category_id": "…c1", "category": "AAZ Synthetic Food 1F2E3D4C"}
  ]
}
```

Ordenação, nas duas chaves (sempre com `id` no fim, para a página ser estável
entre chamadas):

| `sort` | `ORDER BY` |
|---|---|
| `name` (padrão) | `p.name, p.id` |
| `category` | `c.name NULLS LAST, p.name, p.id` — produto sem categoria vai por último |

### 3.2 `GET /products/list`

O array cru de `Product` (`id`, `name`, `brand`, `base_unit`), na ordem por nome,
**sem** parâmetro algum. É a superfície v1 congelada — ver §4.

---

## 4. Mudança de forma: versionamento registrado

O critério 1 do card pede parâmetros e página **em `GET /products`**; o critério 2
proíbe quebrar o `list[Product]` consumido hoje e autoriza versionar se o modelo
precisar mudar. Os dois juntos dão esta decisão:

| Superfície | Forma | Estado |
|---|---|---|
| `GET /products` | `{page, products}` com `category_id`/`category` por produto | **v2** (esta entrega) |
| `GET /products/list` | `list[Product]` cru, sem parâmetro | **v1 congelada** |
| `GET /products/search?q=` | `list[Product]` cru | inalterada |
| `GET /products/{product_id}`, `POST`/`PUT`/`DELETE /products` | `Product` | inalterados **neste contrato**; **removidos da API em 2026-12-04** (D1 = A, ver [`2026-12-04-remocao-superficie-morta-produtos.md`](./2026-12-04-remocao-superficie-morta-produtos.md)) |

Consequências, declaradas e não silenciosas:

1. Quem itera o array cru em `/products` precisa trocar de rota (para
   `/products/list`) **ou** de forma (para `body["products"]`). Nada muda no
   formato de cada produto v1: `Product` não ganhou campo — quem lê
   `id/name/brand/base_unit` continua lendo os mesmos quatro.
2. `Product` continua **sem** categoria: o modelo da escrita e do detalhe não
   mudou. A categoria entra em `CatalogProduct` (subclasse aditiva), usada só
   pela descoberta — expor categoria em `PUT /products/{id}` devolveria `null`
   para produto que tem categoria (o `RETURNING` não faz o join), o que seria
   mentira no fio.
3. Consumidores no repositório, auditados: o shell Django usa
   `GET /products/search?q=` (`frontend/shell/api_client.py`), não `/products`;
   `scripts/provision_owner.py` só confere o status. O único consumidor que
   assumia `body == []` em `/products` era
   `tests/test_api_security.py::test_public_catalog_reads_remain_available`,
   atualizado para o envelope (e o array cru ganhou asserção própria em
   `test_public_catalog_discovery_is_available_without_a_token` +
   `CatalogAsgiTests.test_the_legacy_flat_list_is_still_the_raw_array_of_product`).

---

## 5. `matched` / `returned` / `has_more`

Mesmo vocabulário de `StoreProductPage` (`GET /stores/{store_id}/products`):

- `matched`: total **filtrado** (não o tamanho da página), de `count(*) OVER ()`;
- `returned`: linhas desta página;
- `has_more`: `offset + returned < matched`.

Diferença deliberada em relação ao detalhe da loja: quando a página pedida está
**além do fim**, `count(*) OVER ()` não tem linha para carregar o total, e
devolver `0` afirmaria "o filtro não casou nada". Aqui um `COUNT` explícito do
mesmo filtro responde `matched` (teste
`test_a_page_beyond_the_end_still_reports_the_filtered_total`). Na loja o total
cai para zero nesse caso — o comportamento dela não foi alterado nesta entrega.

---

## 6. Categoria: a premissa do card foi verificada

O card pede verificar, antes de prometer filtro útil, a afirmação de que
"hoje 384/384 estão com `category_id IS NULL` no canônico".

**A afirmação está desatualizada — descreve o estado anterior a 2026-10-06.**

| Evidência | Resultado |
|---|---|
| `seeds/2026-10-06-product-category-classification.sql` (TASK-DM-034, aplicado ao canônico em 2026-10-06, PR #9) | mapeamento de **384 nomes únicos** → 8 categorias (Hortifruti 80, Laticínios 50, Carnes 22, Padaria 14, Mercearia 118, Bebidas 42, Limpeza 44, Higiene 14) — contado nesta entrega sobre o próprio seed |
| Auto-check do mesmo seed | aborta se qualquer produto ficar sem categoria, se a contagem não for 384 ou se um nome do mapeamento não casar com exatamente um produto |
| `registro interno (2026-10-06-classificacao-catalogo-384.md)` | "384 com categoria, 0 sem categoria", aplicado ao canônico |

O banco canônico **não é alcançável deste host** (o container `home_shopper-db`
não existe aqui; só há bancos de demonstração das telas), então a verificação é a
do dado versionado que foi aplicado a ele, não uma consulta ao vivo. Se o canônico
estiver de fato em 384/384 `NULL`, isso significa que o seed da DM-034 não está
lá — e aí o filtro de categoria devolve lista vazia em qualquer produto, que é a
resposta honesta: a rota não inventa categoria.

Comportamento da rota nos dois mundos (ambos testados):

- sem `category_id`: produto com `category_id IS NULL` **aparece**, com
  `category_id` e `category` nulos no JSON (critério 3 do card);
- com `category_id`: esse produto **não** aparece — filtro é filtro.

---

## 7. Testes

`tests/test_api_products_catalog.py` — 24 testes, 3 camadas + a camada de query string:

1. **ASGI, banco stubado** (7): rota pública e `get_connection()` sem `user_id`;
   422 de `limit`/`offset`/`category_id`/`sort` **sem tocar no banco**; formato no
   fio (UUID como string, categoria nula nula); `matched` medido em página vazia;
   `/products/list` devolvendo o array cru com exatamente os quatro campos v1.
2. **Integração, banco descartável, papel dono** (12): filtro de categoria e total
   filtrado; `category_id`/`category` por item; produto sem categoria presente sem
   filtro e ausente com filtro; `q` + `category_id` em AND; curingas escapados
   (`q=%` casa só o nome que tem `%` literal); `matched` estável entre páginas;
   paginação sem repetir nem perder linha; página além do fim; categoria
   inexistente; as duas ordenações (com o sem categoria no fim).
3. **Query string → FastAPI → SQL → psycopg2** (3): `?category_id=<uuid>` de
   verdade, `?sort=category&limit=2` e `/products/list` alcançável ao lado de
   `/products/{product_id}`. É a classe de defeito do G10-FIX (`can't adapt type
   'UUID'`) exercitada pela camada que faltava.
4. **Integração, `hs_app` + RLS** (2): o catálogo é compartilhado — o papel da
   aplicação, sem `app.user_id`, lê o mesmo recorte.

Gate `./scripts/run_tests.sh` — saída no comentário do card.

---

## 8. O que esta rota não faz

- Não filtra por preço, loja ou data: preço é `GET /products/{id}/prices`, por
  loja é `GET /stores/{id}/products`, cobertura é `GET /coverage`.
- Não calcula nada: devolve o catálogo canônico e o total filtrado.
- Não muda `GET /products/search` (a descoberta por texto do shell continua na
  rota dela, com o mesmo escape de curingas — a função `_escape_like` passou a
  ser única para as duas).
- Não expõe categoria em `Product` nem nas rotas de escrita (§4.2).

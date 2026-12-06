# Contrato da marca no catálogo — procedência, filtro e lista

Data: 2026-11-01 · Task: `t_c060cc6d` (TASK-API-BRAND) · Branch: `wt/t_c060cc6d`
Base: `42601b1` (main `de4e26c` + script de carga). Autorização de jonas em
2026-11-01: sem commit/push/merge/deploy, sem migration nova.
Decisão de contrato revisada por Robotinik.

Este documento descreve o que a API entrega **nesta branch**, não uma intenção:
as rotas estão em `api/main.py`, exercitadas por
`tests/test_api_product_brand.py` (23 testes, quatro camadas) e publicadas no
`/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| `GET /products` — marca no item | `brand` já vinha | `brand` + `brand_origem` + `brand_status` (os dois últimos nulos quando não há registro) |
| `GET /products?brand=` | **não existia** | filtro de igualdade exata, sem diferenciar caixa |
| `GET /products?brand_status=` | **não existia** | `com_marca` / `sem_marca` / `pendente`; fora da lista é `422` |
| Lista de marcas | **não existia** (`/categories` existe para categoria) | `GET /brands` com contagem de produtos, ordenada por nome |
| `GET /products/list` (v1 congelada) | `list[Product]` de quatro campos | inalterada — **não** ganhou os campos de marca |

O schema já estava pronto: `db/026_product_brand.sql` (aplicado no canônico em
`de4e26c`) entrega `brand_origem`, `brand_status`, `brand_updated_at`,
`brand_updated_by`, `brand_lote`, as três constraints de coerência, o índice por
status e a auditoria `product_brand_audit`. **Nesta entrega não há migration
nova** — não faltou coluna, índice nem constraint para o que a rota lê.

---

## 2. Autorização e escopo

- Ambas as rotas são **públicas**, sem `Authorization`, e chamam
  `get_connection()` **sem** `user_id`: `products` é catálogo compartilhado, sem
  recorte por titular (ADR-0004), e não está sob RLS. Provado em teste ASGI
  (nenhum argumento vai para a conexão) e na camada `hs_app`.
- `422` para `brand_status` fora do vocabulário (`com_marcas`, `sem-marca`,
  `SEM_MARCA`, vazio). A validação acontece **antes** de qualquer leitura — o
  teste usa banco stubado e falha se houver consulta. Motivo: `422` distingue
  "estado que não existe" de "nenhum produto nesse estado", e uma lista vazia por
  erro de digitação seria lida como "não há produto sem marca".
- `503` (`Banco de dados temporariamente indisponível`) quando o banco não
  responde — o handler que já existia.

---

## 3. A superfície

### 3.1 `GET /products`

Parâmetros (os dois primeiros linhas são desta entrega; os demais não mudaram):

| Parâmetro | Padrão | Regra |
|---|---|---|
| `brand` | ausente | **igualdade exata** em `products.brand`, comparação `lower()` nos dois lados. Não é busca por pedaço: `Nestle` casa `Nestle`/`NESTLE`/`nestle`, e **não** casa `Nestle Ninho`. `brand` vazio ou só com espaços é ausência de filtro (é assim que o "todas" de um formulário chega). |
| `brand_status` | ausente | `com_marca` \| `sem_marca` \| `pendente`. Valor fora da lista: `422`. |
| `q` | ausente | `ILIKE` em `products.name`, curingas escapados (`%`, `_`, `\` são texto digitado) |
| `category_id` | ausente | UUID da categoria; produto com `category_id IS NULL` não casa |
| `sort` | `name` | `name` ou `category` (whitelist) |
| `limit` | 50 | 1..200 |
| `offset` | 0 | >= 0 |

Todos combinam por **AND**. `page.matched` é o total filtrado (não o tamanho da
página) e continua sendo medido pelo `WHERE` do próprio filtro, inclusive quando
a página pedida está além do fim.

Corpo (fixture sintético da suíte, **sem** filtro de marca — três itens de oito,
cobrindo duas grafias da mesma marca e um produto `sem_marca`):

```json
{
  "page": {"limit": 3, "offset": 0, "matched": 3, "returned": 3, "has_more": false},
  "products": [
    {"id": "…a1", "name": "AAA ALFA A 1F2E3D4C", "brand": "Marca Alfa 1F2E3D4C",
     "base_unit": "G", "category_id": null, "category": null,
     "brand_origem": "derivado", "brand_status": "com_marca"},
    {"id": "…a2", "name": "BBB ALFA B 1F2E3D4C", "brand": "marca alfa 1F2E3D4C",
     "base_unit": "G", "category_id": null, "category": null,
     "brand_origem": "informado", "brand_status": "com_marca"},
    {"id": "…a3", "name": "DDD SEM MARCA 1 1F2E3D4C", "brand": null,
     "base_unit": "G", "category_id": null, "category": null,
     "brand_origem": null, "brand_status": "sem_marca"}
  ]
}
```

Os dois campos são **aditivos**: quem lia `id`, `name`, `brand`, `base_unit`,
`category_id`, `category` continua lendo os mesmos seis, mais dois. Sem query
nenhuma, o conjunto devolvido é o de antes — provado por
`test_without_a_brand_filter_the_catalogue_is_the_same_set_as_before` (os oito
produtos do fixture voltam, mesma contagem).

Três estados de marca, e o que cada um significa no fio:

| `brand` | `brand_origem` | `brand_status` | Significado |
|---|---|---|---|
| valor | `derivado` | `com_marca` | veio do dicionário token→marca |
| valor | `informado` | `com_marca` | decisão por produto; prevalece sobre o derivado |
| `null` | `null` | `sem_marca` | **decisão**: avaliado, não tem fabricante (hortifruti, corte, granel) |
| `null` | `null` | `pendente` | aguardando avaliação |
| `null` | `null` | `null` | produto ainda não coberto por carga alguma |
| valor | `null` | `null` | **legado**: valor herdado, sem procedência registrada |

A última linha existe de propósito (a constraint `ck_products_brand_coerente`
a permite) e é o caso que o consumidor não pode confundir: há marca, não há
procedência. A rota devolve exatamente isso — não infere origem.

### 3.2 `GET /brands`

```json
[
  {"brand": "Camil", "product_count": 4},
  {"brand": "Nestlé", "product_count": 12}
]
```

| Decisão | Regra aplicada | Por quê |
|---|---|---|
| Quem entra | `brand IS NOT NULL AND btrim(brand) <> ''` | produto `sem_marca`/`pendente` não tem marca para listar; marca em branco não é marca. Nenhum dos dois vira opção de filtro. |
| Contagem | `product_count` = produtos com aquela marca (qualquer `brand_status`, inclusive o legado sem procedência) | é a contagem que o número ao lado da opção deve mostrar; o legado tem marca real e aparece no filtro por ela |
| Duplicata de grafia | agrupa por `lower(brand)` e escolhe a grafia **mais frequente** (empate: alfabética) | o filtro não diferencia caixa: `Nestle` e `NESTLE` são a mesma marca na busca. Duas linhas devolveriam o mesmo conjunto e cada contagem seria meia verdade |
| Ordem | `ORDER BY lower(brand), brand` | "ordenada por nome" sem que `Z` venha antes de `a` |
| Forma | `{brand, product_count}` — lista crua, sem envelope, sem paginação | o catálogo tem 178 marcas distintas: paginar uma lista desse tamanho só criaria um segundo lugar para o front-end esquecer o `offset` |

Consumo previsto (card `[TASK-FE-BRAND]`, não implementado aqui): o `brand` da
lista alimenta direto `GET /products?brand=<valor>`, com "todas" mandando o
parâmetro vazio ou ausente.

> **Nota de atualização (2026-12-06).** O parágrafo acima é o estado de 2026-11-01 e ficou como
> registro histórico: **o consumo foi implementado**. A Tela 2 lê `GET /brands`
> (`frontend/shell/compare_views.py:269`), monta o `<select>` com "Todas as marcas"
> (`frontend/shell/brand.py:180`, template `frontend/templates/components/product_brand.html`) e
> manda `?brand=` por `frontend/shell/api_client.py:308-322`; "todas" chega como valor vazio e não
> vira parâmetro. Coberto por `frontend/shell/tests_brand.py`.

---

## 4. Decisões declaradas (e o que foi descartado)

1. **Igualdade, não `LIKE`.** O card pede "igualdade exata no valor canônico".
   `ILIKE '%Nestle%'` casaria `Nestle Ninho` e `Nestle Doce de Leite` no filtro
   de `Nestle`, inflando exatamente a comparação que a tela faz. O `lower()` dos
   dois lados é o que dá o case-insensitive pedido.
2. **`.brand` vazio não é filtro.** `?brand=` é como o "todas" de um `<select>`
   chega; tratá-lo como marca chamada `""` devolveria lista vazia e a tela
   mostraria catálogo vazio ao voltar o filtro para "todas". Espaços nas pontas
   são digitagem, não parte do nome.
3. **Não existe índice funcional em `lower(brand)`.** `idx_products_brand`
   (db/004, parcial `WHERE brand IS NOT NULL`) não é usado pela expressão.
   Com 384 produtos o plano é irrelevante; um índice funcional seria migration
   (`db/027`), e o card proíbe criá-la. Registrado como dívida consciente, não
   como esquecimento.
4. **`brand_origem` não é filtro.** O card pede filtro por `brand` e por
   `brand_status`. Filtrar por origem ("só o que veio de dicionário") é outra
   pergunta, e não foi pedida — `brand_status` já separa decidido de não
   decidido.
5. **`/products/list` continua congelada.** Ela é a superfície v1 que existe
   para não quebrar quem itera o array cru; ganhar campo ali repetiria a decisão
   do G06 pela metade. Os campos novos vivem só na descoberta.
6. **`Product` não ganhou os campos.** `GET /products/{id}`, `POST`, `PUT` e
   `DELETE` devolviam `Product` (quatro campos) — essas quatro rotas saíram da
   API em 2026-12-04 (D1 = A, ver
   [`2026-12-04-remocao-superficie-morta-produtos.md`](./2026-12-04-remocao-superficie-morta-produtos.md));
   `Product` continua sendo o formato de `/products/list` e `/products/search`.
   Expor procedência no então `PUT`
   devolveria `null` para produto que tem procedência no banco (o `RETURNING`
   não relê o que não foi escrito), o que seria mentira no fio.
7. **Nenhuma escrita.** A carga de marca é `scripts/carregar_brand.py` (já
   publicado, com verify e rollback). Esta entrega só lê.

---

## 5. Dados do canônico: o que é medido e o que não é

O card registra a carga no lote `6c80e2b8-ad17-4d9d-ddbc-80be3aa2d8d6`:
**281 produtos com marca** (231 `derivado` + 50 `informado`), **103
`sem_marca`**, **0 pendentes**, **178 marcas distintas**, auditoria com 384
eventos.

O banco canônico **não existe neste host** (o container `home_shopper-db` não
está aqui — só há bancos descartáveis), então essas cifras são as do card e não
foram reconferidas ao vivo por esta entrega. O que foi provado aqui é o
comportamento da rota contra um banco criado do zero pela cadeia `db/*.sql` +
seeds, com fixture sintética: 281/103/178 são o volume esperado, não uma
asserção de teste.

Consequências verificáveis no canônico, se os números do card estiverem certos:

- `GET /products?brand_status=sem_marca` devolve 103 linhas (com `brand` e
  `brand_origem` nulos);
- `GET /brands` devolve **no máximo** 178 linhas — menos se houver grafias da
  mesma marca em caixas diferentes (o agrupamento por `lower()` as une);
- `GET /products?brand=<qualquer marca da lista>` devolve exatamente o
  `product_count` daquela linha.

---

## 6. Testes

`tests/test_api_product_brand.py` — 23 testes, quatro camadas:

1. **ASGI, banco stubado (5):** `/products?brand=` e `/brands` públicos, com
   `get_connection()` sem `user_id`; `422` de `brand_status` inválido **sem tocar
   no banco**; formato no fio dos produtos (oito chaves, `brand`/`brand_origem`
   nulos em `sem_marca`, `derivado`/`com_marca` no produto com marca);
   `/brands` devolvendo `{brand, product_count}`; `/products/list` ainda com
   exatamente quatro campos.
2. **Integração, banco descartável, papel dono (12):** duas marcas diferentes
   devolvem conjuntos **disjuntos** de tamanhos 2 e 1 (é a prova de que o filtro
   filtra); o mesmo recorte com cinco grafias (maiúscula, minúscula, com
   espaços); marca inexistente é página vazia com `matched = 0`;
   `brand_status=sem_marca` devolve só os decididos (nem o legado nem o
   pendente); `brand_status=pendente` isola o não avaliado; o produto legado sai
   com marca e os dois campos nulos; sem filtro o conjunto é o mesmo de antes;
   `brand=""`/`brand="   "` não filtram; `brand` + `brand_status` combinam por
   AND. Em `GET /brands`: contagem por marca (2, 1, 1), grafias em caixas
   diferentes viram **uma** linha, produtos sem marca não criam opção (a soma
   das contagens do token é 4, não 8), lista ordenada por nome sem nome vazio.
3. **Query string → FastAPI → SQL → psycopg2 (3):** `?brand=` com espaço
   codificado; `?brand_status=sem_marca`; `/brands` alcançável pela rota.
4. **Integração, `hs_app` + RLS (2):** o papel da aplicação, sem `app.user_id`,
   lê o mesmo filtro de marca e a mesma lista.

Testes existentes ajustados: `tests/test_api_products_catalog.py` — as linhas do
dublê ganharam `brand_origem`/`brand_status`, porque o `SELECT` da rota passou a
projetá-los (o dublê espelha a projeção; nenhuma asserção do G06 mudou).

---

## 7. Evidência de execução

Gate completo (`./scripts/run_tests.sh` — shell Django, cadeia `db/*.sql` em
banco limpo, provas SQL, guard de dado pessoal, suíte Python), **exit code 0**:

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
ok db/001_schema.sql ... ok db/026_product_brand.sql
ok seeds/2026-10-05-categories-and-attributes.sql
db/025 reaplicado 2x sem efeito estrutural: 729 objetos; md5=2822f90b32aa561900981210bc73e430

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
guard: OK -- 280 arquivo(s) do indice verificado(s), nenhum padrao bloqueado

=== suite Python ===
Ran 521 tests -- OK (declarados: 521, zero pulados)

=== GATE VERDE ===
shell Django | banco limpo: cadeia db/*.sql + seeds | provas SQL | guard | suite Python
```

Os 23 testes novos passando isolados contra um banco descartável próprio:

```
Ran 23 tests in 1.715s
OK
```

E o catálogo e a segurança que já existiam, no mesmo banco (compatibilidade —
`test_api_products_catalog`, `test_api_security` e `test_hard2_get_connection`):

```
Ran 74 tests in 8.619s
OK
```

**Onde o gate rodou, e por quê.** O passo 0 (`shell Django`) inclui
`test_protected_trees_are_byte_identical_to_base`, que compara `api/` e
`design_system/` com o `HEAD`: com `api/main.py` alterado e **não commitado** —
e este card está autorizado **sem commit** — aquele teste reprova por desenho.
Para não commitar no repositório do projeto e não afrouxar guard nenhum, a
execução acima foi feita numa **cópia descartável** do repositório, no mesmo
commit-base `42601b1`, fora da árvore do projeto (diretório de scratch da
sessão), com o código e os testes desta entrega copiados byte a byte da worktree
e commitados **só nessa cópia**. O histórico do repositório do projeto não
recebeu commit algum: a worktree segue em `42601b1`, com `api/main.py` e os dois
arquivos de teste modificados e este contrato não rastreado.

---

## 8. O que esta entrega não faz

- Não escreve marca: carga é `scripts/carregar_brand.py`.
- Não cria migration: o schema de `db/026` já cobre tudo o que a rota lê.
- Não altera `frontend/`, `design_system/` nem `docs/SPRINTS.md`.
- Não expõe `brand_lote`, `brand_updated_at`, `brand_updated_by` — são
  metadados de auditoria da carga (quem, quando, em que lote), não rótulo de
  tela; a auditoria completa é `product_brand_audit`.
- Não ordena por marca nem por contagem: `sort` continua `name`/`category`.
  Ordenar a descoberta por marca é outra decisão de tela e não foi pedida.

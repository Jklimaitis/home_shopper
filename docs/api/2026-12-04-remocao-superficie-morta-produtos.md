# Remoção da superfície morta de produto (D1 = A)

Data: 2026-12-04 · Decisão de Jonas: **D1 = A** — remover, não telar
Branch: `fix/remover-superficie-morta-produtos` · Autorização: "d1 - A" no chat
Origem: varredura de brechas de 2026-12-04 classificou as quatro rotas como
**brecha real** (achados 19–22, `governanca/fila-noturna/2026-12-04-primeira-passada.md`).

## 1. O que saiu

| Operação removida | Antes | Por que sai |
|---|---|---|
| `GET /products/{product_id}` | detalhe de um produto, sem autenticação | nenhum consumidor no shell (`frontend/shell/api_client.py`), nos serviços ou nos scripts; o shell usa `/products/search` e `/products` (v2) |
| `POST /products` | criação administrativa com `require_catalog_admin` | nenhum chamador: a curadoria cria produto por `POST /catalog/requests/{id}/apply` e ajusta por `/products/{id}/edit` |
| `PUT /products/{product_id}` | reescrita de nome, marca e unidade | idem; `/products/{id}/edit` é o caminho real e valida categoria, eixos e medida |
| `DELETE /products/{product_id}` | **exclusão física** de produto | idem, e era o único caminho de apagar catálogo — sem o soft-delete (`merged_into`) que a fusão usa. Manter a rota era manter um jeito de apagar histórico que nenhuma tela oferece |

Também saíram, por serem usados só por elas: o modelo `ProductCreate` e a tabela
`UNIT_CONVERSION` de `api/main.py`. `Product` **fica** (é o formato de
`/products/list` e `/products/search`).

## 2. O que fica no lugar

| Necessidade | Superfície que responde hoje |
|---|---|
| ver um produto | `GET /products` (v2, com filtros e página) ou `GET /products/list` (v1 congelada) |
| procurar por nome | `GET /products/search?q=` |
| criar produto a partir de pedido de catálogo | `POST /catalog/requests/{id}/apply` (curadoria) |
| corrigir nome/marca | `POST /products/{product_id}/curation` |
| corrigir categoria, eixos e medida | `POST /products/{product_id}/edit` |
| juntar duplicados | `POST /products/{survivor_id}/merge` (soft-delete em `merged_into`) |

Nenhuma dessas rotas mudou de contrato nesta entrega.

## 3. Consumidores auditados antes de remover

`grep -rn` por `POST /products`, `PUT /products`, `DELETE /products` e
`/products/{product_id}` em `api/`, `frontend/`, `services/`, `scripts/`,
`tests/` e `docs/`, excluindo `.venv`: os únicos acertos fora da própria
definição das rotas eram **testes** que provavam o gate de admin. Nenhum
consumidor de aplicação, nenhum script de operação, nenhuma tela.

## 4. Provas ajustadas, não apagadas

- `tests/test_api_security.py` — as provas de 401/403 antes de qualquer conexão
  passaram a usar as rotas de curadoria e de fusão (as que sobraram com
  `require_catalog_admin`). A prova de que o admin **chega ao serviço** virou
  teste de rota com o serviço stubado; a escrita real continua provada em
  `tests/test_catalog_curation.py` e em `tests/test_product_merge.py`.
- O caso de 422 manteve o formato padrão do FastAPI; o caso de detalhe não
  redigido passou a usar `store_ids` da rota de preços (valida antes da conexão).
- `tests/test_session_expiry.py` — o 403 que preserva a sessão usa a rota de
  curadoria.
- O helper `request()` dos testes agora separa `?query` do caminho; antes a
  query string era sempre vazia e nenhum teste a exercitava por essa via.

## 5. Efeito medido

- OpenAPI do serviço: 44 rotas → 40.
- Varredura de brechas (`scripts/varrer_brechas.py`): os achados de rota sem
  consumidor no BFF caem de 10 para 5 — quatro saíram nesta entrega e uma,
  `POST /price-alerts/*/read`, deixou de ser órfã quando o BFF passou a
  consumi-la (`c365c03`). Ficam as de LGPD (exportação), ingestão assíncrona e
  as duas de `price_refs`, que viraram feed do export.

## 6. Risco e rollback

Nenhuma migração e nenhuma escrita de dado. O rollback é `git revert` do
commit de merge, que devolve as quatro rotas exatamente como estavam. O risco
real é externo ao repositório: qualquer cliente fora do código (um script
pessoal, um bookmark de `/docs`) que chamasse essas rotas passa a receber 404.
Não há registro de tal cliente; se aparecer, a rota volta pelo revert.

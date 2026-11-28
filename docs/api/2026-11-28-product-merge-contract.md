# Contrato da fusão de produtos duplicados — `POST /products/{survivor_id}/merge`

Data: 2026-11-28 · Task: `t_0c024ced` (MERGE — serviço + rota) · Branch: `wt/t_0c024ced`
Base: `fe4ff76` (merge de `db/030`, card `t_4daa17b0`; a branch foi avançada por
fast-forward para ele, então a migração é pré-requisito **versionado**, não mais
um arquivo solto na árvore). `db/030` **não** está aplicado no banco canônico.
Desenho aprovado por Jonas (P1–P4 = A). **Sem commit/push/merge/deploy** —
nenhum deles nesta branch.
Testes permanentes: card filho `t_2a9a08df`.

Este documento descreve o que a entrega faz **nesta branch**, provado por
execução contra banco descartável (35 asserções de serviço + 13 de rota por
ASGI) — não uma intenção.

---

## 1. O que a operação faz

Funde N produtos duplicados em um survivor, **numa transação só**, movendo
tudo o que apontava para os duplicados:

| Tabela | O que muda | Colisão |
|---|---|---|
| `presentations` | `product_id` → survivor | forma idêntica (`uk_presentations_form`) é **colapsada** no form do survivor |
| `presentation_sources` | `presentation_id` → form do survivor (só no colapso) | — (`uk_presentation_sources_store_key` é global) |
| `presentation_identifiers` | `presentation_id` → form do survivor (só no colapso) | — (`uk_presentation_identifiers_gtin` é global) |
| `line_items` | par `(presentation_id, product_id)` → survivor | — |
| `staging_lines` | par `(presentation_id, product_id)`, e `product_id` sozinho quando não há apresentação | — |
| `price_refs` | `product_id` → survivor | mesma `(titular, loja, data)`: a linha do survivor fica, a do duplicado sai (derivada, recalculável) |
| `price_alerts` | `product_id` → survivor; `price_ref_id` religado quando a observação colide | — |
| `product_attributes` | `product_id` (+ `category_id` do survivor) → survivor | mesmo atributo com valor igual é redundante (linha do duplicado sai); com valor diferente é **409** |
| `products` | duplicado ganha `merged_into` + `merged_at` (soft-delete) | `merged_into` inexistente ou auto-fusão: recusado pelo banco |
| `audit_log` | uma linha `UPDATE` por duplicado (antes/depois + contadores) | — |

`product_brand_audit` **não é re-apontado**: é trilha histórica imutável
(`db/026`) — diz de quem era a marca quando ela foi escrita.

Nada é apagado de verdade: o duplicado continua existindo, apontando para o
survivor. Reverter é `UPDATE products SET merged_into = NULL, merged_at = NULL`
(os dois juntos, `ck_products_merged_coerente`) e re-apontar as linhas de volta
pelo mesmo caminho; o que é apenas derivado (`price_refs`) volta na próxima
execução de `scripts/load_price_refs.py`.

## 2. Autorização e conexão

- **`require_catalog_admin`**: só o admin do catálogo (Jonas) funde produtos.
  Sem token → **401**; token de não-admin → **403**.
- A rota abre `get_admin_connection()` (`DB_USER`, o mesmo papel das migrações),
  e não `get_connection()`: `line_items`, `price_refs`, `price_alerts` e
  `staging_lines` estão sob RLS por titular (`db/020`) e a fusão re-aponta a
  compra de **outras pessoas**. O papel da aplicação (`hs_app`) não enxerga
  essas linhas. A conexão administrativa existe só para esta rota, é criada
  dentro dela e é fechada no `finally`.
- **Pré-requisito de deploy:** esse papel tem de ser superusuário ou ter
  `BYPASSRLS`. `db/020` usa `FORCE ROW LEVEL SECURITY` e as policies são
  `TO hs_app`; um papel administrativo comum (sem bypass) é negado por padrão
  em `line_items`/`audit_log` e a fusão falharia no primeiro `UPDATE`. No
  `docker-compose.yml` o `DB_USER` é o `POSTGRES_USER` do cluster — hoje,
  satisfeito. Se um dia o papel admin deixar de ser superusuário, ele precisa
  de `BYPASSRLS` explícito.
- **A transação carrega o ator.** `line_items` tem gatilho de auditoria
  (`tr_line_items_audit`, `db/003`) que assina a linha com
  `current_setting('app.user_id')`. A conexão administrativa não passa por
  `set_config` (não há titular único: a fusão atravessa vários), então o
  serviço faz `set_config('app.user_id', <admin>, true)` no início da
  transação — sem isso os `UPDATE`s de `line_items` entrariam em `audit_log`
  com `user_id = NULL`. O ajuste é local à transação e não vaza para outra
  conexão. Ator ausente/malformado não assina (o gatilho faz `::UUID`, e um
  valor inválido derrubaria a fusão inteira com `22P02`).
- Import de `get_admin_connection` é local à função de propósito: os dublês de
  `database` usados pelos testes das outras rotas só têm `get_connection`.

## 3. A superfície

### 3.1 Requisição

```
POST /products/{survivor_id}/merge
Authorization: Bearer <access token de admin do catálogo>

{"duplicate_ids": ["<uuid>", "<uuid>"]}
```

`duplicate_ids` é `list[UUID]` com `min_length=1` — lista vazia ou UUID
malformado é **422 do Pydantic, antes de qualquer conexão**. Ids repetidos são
deduplicados (a fusão acontece uma vez).

### 3.2 Resposta `200`

```json
{
  "survivor": {"id": "...", "name": "...", "brand": null,
               "base_unit": "G", "category_id": "..."},
  "merged": [{"id": "...", "name": "..."}],
  "merged_at": "2026-11-28T06:12:03.481912+00:00",
  "counts": {
    "presentations_moved": 1, "presentations_collapsed": 2,
    "presentation_sources": 1, "presentation_identifiers": 1,
    "line_items": 2, "staging_lines": 2,
    "price_refs": 1, "price_refs_collapsed": 1,
    "price_alerts": 1,
    "product_attributes": 1, "product_attributes_collapsed": 1
  }
}
```

`merged_at` é o mesmo instante para todos os duplicados da chamada (uma
transação, uma decisão). `counts` tem o conjunto **fixo** de chaves acima em
toda resposta; zero significa "nada a mover", nunca "não medido".

## 4. Contratos de erro

| Status | Quando | Detalhe |
|---|---|---|
| 401 | sem `Authorization` (ou token inválido/expirado) | `Autenticacao obrigatoria` / `Token invalido ou expirado` |
| 403 | autenticado, fora de `CATALOG_ADMIN_USER_IDS` | `Escrita no catalogo nao autorizada` |
| 404 | `survivor_id` ou qualquer id de `duplicate_ids` desconhecido | `Produto não encontrado: <id>` |
| 409 | `base_unit` diverge entre survivor e duplicado | nomeia as duas unidades |
| 409 | `brand` não-nula nos dois e diferente | nomeia as duas marcas |
| 409 | apresentações idênticas com `factor_base` divergente | nomeia as duas apresentações e os fatores |
| 409 | mesmo atributo com valores conflitantes (inclusive entre dois duplicados da mesma chamada) | nomeia o atributo |
| 409 | duplicado com atributo que a categoria do survivor não declara, ou survivor sem categoria e duplicado com atributos | nomeia o atributo |
| 409 | survivor ou duplicado **já fundido** | aponta o survivor final |
| 409 | constraint não prevista (última barreira) | detalhe traz o nome da constraint |
| 422 | `survivor_id ∈ duplicate_ids` (auto-fusão) | `... auto-fusão` |
| 422 | `duplicate_ids` vazio / UUID malformado | Pydantic |

Nenhum erro deixa estado: a rota faz `rollback` em `MergeError` e em
`IntegrityError`, e o `finally` fecha a conexão (transação aberta é desfeita no
close).

## 5. Decisões tomadas nesta entrega (e o porquê)

1. **Movimento de apresentação em instrução única.** `line_items` e
   `staging_lines` têm FK composta para `presentations (id, product_id)`.
   Trocar o produto da apresentação e o da linha em instruções separadas quebra
   a FK em qualquer ordem (pai primeiro: FK recusa; filho primeiro: o trigger
   `compute_base_price` não acha o fator). Um statement com CTEs que alteram
   dados resolve os dois lados: os gatilhos de FK são `AFTER ROW` e disparam no
   fim, com o par novo já existente. Verificado no banco antes de codificar.
2. **`base_price` não é reescrito.** A apresentação leva o próprio
   `factor_base`; o trigger recalcula `unit_price / factor_base` com o mesmo
   divisor. Formas idênticas com fatores diferentes → 409 em vez de colapsar
   (colapsar seria reescrever preço histórico, proibido pelo padrão de
   `db/005`).
3. **`price_refs` colidente.** É tabela derivada (`v_price_aggregation` →
   `scripts/load_price_refs.py`). A linha do survivor fica; a do duplicado sai.
   Os `line_items` que a originaram já foram movidos, então nada se perde: a
   próxima execução do loader recalcula a linha do survivor com o conjunto
   completo. O alerta que apontava para a linha removida é religado ao
   `price_ref_id` que ficou.
4. **Atributos.** Valor igual nos dois produtos é redundância (a linha do
   duplicado sai, o fato continua no survivor); valor diferente é 409 — escolher
   um seria inventar dado. `category_id` acompanha o produto, como a FK composta
   exige; atributo não declarado na categoria do survivor é 409, não 500 de FK.
5. **Marca do duplicado não é copiada.** Se o survivor não tem marca e o
   duplicado tem, a marca do survivor continua nula: escrita de marca tem
   procedência e caminho auditado próprios (`db/026`), e adotar valor de um
   produto que está saindo do catálogo seria uma escrita sem `lote`/`autor`.
   Registrar como frente separada, se for o caso.
6. **Fusão em cadeia não é resolvida aqui.** `db/030` não proíbe A→B→C (CHECK
   não enxerga outra linha). A rota recusa fundir em um survivor que já foi
   fundido (409 apontando o survivor final) em vez de seguir a cadeia em
   silêncio.
7. **`app.user_id` na transação.** Não é conforto: sem ele, `tr_line_items_audit`
   grava `user_id = NULL` em cada linha movida. Medido no probe antes da
   correção: 11 `UPDATE`s de `line_items` auditados, todos sem ator; depois,
   todos assinados pelo admin que chamou a rota.

## 6. Verificação executada

- **Serviço**, container `postgres:16-alpine` descartável com a cadeia
  `db/*.sql` aplicada: 35 asserções, todas PASS — movimento/colapso de
  apresentações, `presentation_sources`/`presentation_identifiers`, `line_items`
  e `staging_lines` (inclusive sem apresentação), `price_refs` colidente e
  livre, relink de `price_alerts`, atributos redundante/exclusivo,
  `product_brand_audit` intacto, auditoria por duplicado, ator no
  `line_items`, rollback do par, 409/422/404 de cada contrato e zero
  `line_item` órfão do par `(presentation_id, product_id)`.
- **Rota**, via ASGI contra banco real: 13 asserções, todas PASS — 401 sem
  token, 403 não-admin, 422 auto-fusão, 422 lista vazia, 404 id desconhecido,
  200 com corpo e contadores, `merged_into`/`merged_at` gravados no banco,
  `audit_log` com o ator do JWT e `line_items` auditado com esse mesmo ator
  (duplicado semeado com apresentação e `line_item` para haver o que mover).
- **Suíte permanente** `tests/test_product_merge.py` (card `t_2a9a08df`):
  28 testes em três camadas — rota com banco stubado (401/403/422 antes de
  qualquer conexão, 404 pela conexão administrativa), serviço em banco real
  (re-apontamento de todas as FKs, colapso sem duplicar `uk_presentations_form`,
  `base_price` preservado, `price_refs` colidente, alerta religado, atributos,
  `product_brand_audit` intacto, auditoria com ator, transação atômica e
  rollback) e rota via ASGI contra banco real (contrato no fio, 409, 404,
  `commit` da rota e auditoria assinada pelo JWT). Banco descartável **próprio**
  (`hs_product_merge_test_*`, `HS_PRODUCT_MERGE_TEST_DSN`), criado pelo gate e
  pela CI: a fusão escreve em `products` e a trilha de marca não pode ser
  apagada (`db/026` transforma DELETE em no-op), então as linhas ficariam no
  catálogo para sempre e deslocariam as contagens globais das outras classes.
- **A suíte morde**: quatro mutações do serviço (sem checagem de unidade/marca,
  sem religar `price_alerts`, sem remover atributo redundante, sem assinar
  `app.user_id`) deixam vermelho exatamente o teste que cobre aquela regra.
- **Gate** `./scripts/run_tests.sh`: os passos 1–6 ficam verdes nesta árvore —
  cadeia `db/*.sql` em banco limpo incluindo `db/030`, reaplicação no-op de
  `db/025`/`db/030`, os **quatro** bancos descartáveis, provas SQL nos limiares,
  133 constraints nomeadas, guard de dado pessoal e a suíte Python com
  **556 testes** (528 de antes + 28 deste card), zero pulados. O único passo
  vermelho sem commit é o passo 0: `frontend/shell`, que falha *apenas* em
  `test_protected_trees_are_byte_identical_to_base` porque `api/` está
  modificado e não commitado — guard do frontend, não defeito da entrega. Com
  `api/` idêntico ao `HEAD` (árvore principal, `fe4ff76`) os mesmos 159 testes
  do shell passam; na árvore suja são 158/159.

## 7. Fora de escopo (respeitando o card)

- Aplicar `db/030` no banco canônico — deploy separado.
- Dedupe automático (sugerir/executar fusões) — outra frente.
- Tela de desfazer a fusão: a consulta do grupo é
  `SELECT ... FROM products WHERE merged_into = :survivor` (índice parcial
  `ix_products_merged_into`), mas nenhuma UI foi criada.

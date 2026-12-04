# Busca por marca e candidato por nome canônico

Data: 2026-12-04 · Autor: Hermes Agent para Jonas · Status: **implementado e publicado**

Duas mudanças que nasceram da mesma investigação (busca por `maionese` e `helmans`
não achar produto cadastrado) e da camada 3 do matching descrita na §6.2.3 do PRD.

## 1. `GET /products` passa a casar nome **ou marca**

Antes: `q` casava só em `products.name`. `helmans` (a marca, que existe em dois
produtos) devolvia zero porque o nome do produto é `maion hellmanns`.

Depois: `q` casa em `p.name` **ou** `coalesce(p.brand, '')`, com o mesmo
`ILIKE ANY(patterns)` das formas expandidas. Vale também para
`GET /stores/{store_id}/products`, que usa o mesmo par de consultas.

Contrato afetado: `docs/api/2026-10-29-product-catalog-contract.md` §4 (§tabela de
superfícies) — a frase "`q` casa em `products.name`" vale agora para nome ou marca.
Nenhum campo da resposta mudou; só o alcance do filtro.

## 2. Candidato por nome canônico idêntico (camada 3a)

Antes: o matcher só consultava `presentation_identifiers` (GTIN) e
`presentation_sources` (frase aprendida). Um produto criado na curadoria **não**
virava candidato nem para a descrição que o originou — medido: 7 das 52 linhas
indecididas tinham produto com nome idêntico e nenhuma proposta.

Depois, um terceiro passo, sempre **proposta e nunca confirmação**:

```sql
SELECT pr.id, pr.product_id
  FROM products p
  JOIN presentations pr ON pr.product_id = p.id
 WHERE p.merged_into IS NULL
   AND lower(btrim(p.name)) = ANY(<formas do cupom>)
   AND (<unidade de venda nula> OR pr.sale_unit_recognized::text = upper(btrim(<unidade>)))
 ORDER BY pr.created_at
 LIMIT 2
```

- **uma** apresentação → `match_source = 'DESCRIPTION'`, confiança `0.8` (abaixo da
  frase aprendida, que é `0.9`), `note.reason = 'exact_name'`;
- **duas ou mais** → `NONE` com `note.reason = 'ambiguous_name'` e os candidatos,
  sem desempate automático — mesma regra da ambiguidade por descrição.

`match_source` continua `DESCRIPTION` (o enum `match_source` não ganhou valor
novo); a proveniência real vai em `note.reason`, que já é gravado em
`staging_lines.match_note` pela revisão.

## 3. Por que não confirma sozinho

A camada 5 do desenho admite match automático quando todos os atributos
coincidem. Nesta entrega **não** se usa isso: nome idêntico ainda pode ser
produto de outra marca ou de outra apresentação, e o custo de um vínculo errado
é silencioso (preço no produto errado). O gatilho para reavaliar é medir a
precisão do candidato na revisão — se a taxa de aceite for alta e estável, a
confirmação automática entra como decisão própria.

## 4. Provas

- `tests/test_synonyms.py` (9): expansão, formas e teto de variantes.
- `tests/test_api_products_catalog.py`: `q` casa em marca e o termo vai expandido.
- `tests/test_matcher.py` (16): candidato por nome (confiança `0.8`), ambiguidade
  de duas apresentações (`ambiguous_name`), e os casos antigos intactos.
- Medido no serviço real após o seed: `maionese` 0 → 1; `requeijao` 0 → 5;
  `biscoito` 2 → 13; `chocolate` 5 → 21.
- Correção de dado: `brand` de dois produtos passou de `helmans` para `hellmanns`.

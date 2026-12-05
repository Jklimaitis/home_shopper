# Preço pago na comparação (última compra por loja)

Data: 2026-12-04 · Autor: Hermes Agent para Jonas · Status: **implementado e publicado**
Decisão de Jonas: mostrar, na Tela 2, **quanto foi pago** no produto — além do preço por
unidade-base, que continua sendo o número de comparação.

## 1. Por que não é atributo da referência

`price_refs` guarda **um preço por (titular, produto, loja, data, unidade-base)**, e esse preço é a
**média ponderada por quantidade** (`v_price_aggregation`, ADR-0003 §5):

```
base_price = sum(base_price × quantity) / sum(quantity)
```

Quando duas embalagens diferentes do mesmo produto foram compradas na mesma loja no mesmo dia, a
ref é uma só. Um campo `pack_price` ali seria um número que não corresponde a nenhuma compra —
mentira silenciosa, do tipo que estraga a confiança no histórico.

## 2. O que a rota entrega

`GET /products/{product_id}/prices` ganha, **por loja**, o campo `last_purchase` (ou `null`):

```json
{
  "store_id": "…", "store_name": "Pirueta Comercial Ltda",
  "price": 0.00799000, "base_unit": "G", "samples": 3,
  "last_purchase": {
    "date": "2026-10-31", "quantity": 1.0, "unit_price": 24.9,
    "paid_total": 24.9, "sale_unit": "UN",
    "content_kind": "FIXED", "content_quantity": 400, "content_unit": "ML",
    "multipack_quantity": null
  }
}
```

- **Fonte:** `line_items` (`quantity`, `unit_price`, `line_total`), ligada a `purchase_notes`
  (`store_id`, `purchase_date`) e `presentations` (conteúdo/embalagem). **Não** é a média da ref.
- **Recorte:** a compra mais recente **dentro da mesma janela e do mesmo `as_of`** da rota.
  Fora da janela, `last_purchase` é `null` — e a tela não inventa número.
- **Recorte por titular:** `pn.user_id` vai como parâmetro e a conexão é a da aplicação com RLS.
- **Uma linha por loja:** `DISTINCT ON (store_id)` com `ORDER BY purchase_date DESC, line_no DESC`.
  Se a mesma loja tem duas compras na janela, vale a mais recente — é o que a pessoa lembra.

## 3. Como a tela mostra

- O número grande continua sendo `R$ 0,007990/G` (unidade-base) — é o **único comparável** entre
  embalagens de tamanhos diferentes.
- Abaixo, em texto secundário: `última compra: 400 ml · R$ 24,90 · 31/10/2026`.
- Peso variável usa a quantidade pesada: `última compra: 0,38 kg · R$ 6,84 · 23/10/2026`.
- Quantidade grande sobe de escala: `1000 ML` → `1 L`, `2500 G` → `2,5 kg`; `500 ml` e `380 g` ficam como estão.
- `last_purchase` ausente → a linha não mostra o texto (não aparece "R$ 0,00").

O que **não** entra: "economia", "quanto daria para economizar", ranking por valor absoluto —
P02 continua respeitado. O valor pago é informação de contexto; a comparação é a unidade-base.

## 4. Provas

- `tests/test_api_product_prices.py`: payload da última compra (quantidade e total) e ausência
  devolvendo `null` em vez de zero.
- `frontend/shell/tests_compare.py`: texto com embalagem fixa, com peso variável e ausência vazia.
- Medição no serviço real: `last_purchase` presente para produto com linha de nota na janela.

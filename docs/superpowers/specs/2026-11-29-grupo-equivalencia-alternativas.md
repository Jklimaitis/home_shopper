# Grupo de equivalência: “alternativas de compra” — proposta

**Status:** desenho aprovado em **P01–P07 = A** (Jonas, 2026-11-29). **Fase 1
feita:** `db/033` aplicado no canônico e o eixo `product_type` de Laticínios
entrou como seed. **Nenhuma família criada e nenhum produto vinculado** — isso é
a fase 2 (curadoria). A aprovação do desenho não revoga R2/R5 da spec de
equivalência (ver §1): a família é um nível novo de “alternativas”, não produto
canônico.

## 1. O problema, medido

No catálogo de hoje existem **5 marcas de leite integral 1L** como produtos
distintos (`Hércules`, `Jussara`, `Letti A2`, `Muai A2`, `Tirol`) — e nenhuma
delas pode ser comparada com as outras:

| Produto | Lojas com referência |
|---|---|
| leite tirol 1l integ | 2 (Sendas R$ 3,95 · ref. 19/10/2025; Sacolão R$ 4,49 · ref. 01/06/2026) |
| leite hercules 1l in | 1 |
| leite jussara 1l int | 1 |
| leite letti a2 1l in | 1 |
| leite muai a2 1l int | 1 |

A tela responde *“este leite está mais barato nesta loja que na outra”*. A
pergunta que se faz no mercado — *“qual leite integral 1L está mais barato
hoje?”* — não tem resposta.

**Por que hoje não responde:** `products` tem `brand` como coluna e a chave
única é `uk_products_name_brand UNIQUE (name, brand)`; o matcher só une por
GTIN ou descrição exata. Marca é identidade do produto, de propósito.

**Contradição que eu havia registrado — e a correção.** Eu disse que o
`CONTEXT.md` (que define produto canônico por conteúdo e variante, sem citar
marca) contradizia a implementação. **Está errado**: a regra operativa não é o
glossário, é a spec **ratificada** de 2026-10-01
(`docs/superpowers/specs/2026-10-01-product-equivalence-by-category.md`), que
lista **marca [global]** como atributo relevante de Laticínios (R2, R5) e traz o
exemplo literal:

> `LEITE ITAMBÉ INTEGRAL 1L` ≠ `LEITE HERC INTEGRAL 1L` — **NÃO-MATCH** (R2)

Ou seja: **marca separa produto canônico por decisão**, e o código está coerente
com ela. Esta proposta **não revoga** R2 nem o exemplo 6: a identidade canônica
continua como está. O que ela acrescenta é um nível **acima** — “alternativas de
compra” — que não é “mesmo produto”, e por isso nunca pode ser rotulado assim.


## 2. O que já existe e serve (não é preciso inventar)

1. **`category_attributes` — 14 linhas já declaram os eixos por categoria.**
   Laticínios: `fat_content` TEXT e `lactose_free` BOOLEAN. Mercearia:
   `product_type` + `variant`. Bebidas: `type`. Carnes: `cut`, `seasoning`,
   `species`. Higiene/Limpeza: `product_type` + `variant`. Hortifruti:
   `variety`. Padaria: `type`.
2. **`product_attributes` já tem a integridade certa — e está vazia (0 linhas).**
   `UNIQUE (product_id, attribute)`, FK `(product_id, category_id)` →
   `products(id, category_id)` e FK `(category_id, attribute)` →
   `category_attributes`. Ou seja: um valor só pode existir se a categoria
   declarou aquele eixo. A máquina de variantes está pronta e sem uso.
3. **`presentations.content_quantity/content_unit` + `factor_base`** já
   normalizam tamanho: comparar 1 L com 500 ml é aritmética que existe.
4. **Vocabulário de comparação já definido** (`api/main.py`): `COMPARISON`,
   `SINGLE_STORE_OBSERVATION`, `NO_FRESH_STORE`, `MIXED_UNITS`, mais a regra
   P07 (uma loja = observação, nunca “melhor preço”; empate destaca todos) e a
   janela `window_days`/`as_of` que termina na última observação.

## 3. O eixo que falta para o nível de alternativas

**Laticínios não declara um eixo de “tipo”** (`product_type`: leite, queijo,
iogurte, manteiga). Isso **não é defeito da spec**: a identidade canônica separa
leite de queijo pela própria descrição do item, e a Decisão D2 (2026-10-05)
enxugou os eixos de propósito — o atributo removido foi `flavor`, e nenhuma
categoria foi hiper-especificada no MVP.

Mas o nível de **alternativas** precisa desse eixo: sem ele, um queijo
“integral” e um leite “integral” seriam candidatos à mesma família. Proposta:
acrescentar `product_type` TEXT **apenas** em Laticínios, com valor usado **só
pelo agrupamento de alternativas** — a identidade canônica continua decidida
pelos eixos de hoje. É dado (`INSERT` em `category_attributes`), não DDL, e o
próprio seed de 2026-10-05 registra que ampliar a lista é data, não migração.


## 4. Desenho

### 4.1 Entidades (migração `db/033`, aditiva)

- **`product_family`** — `id`, `category_id`, `label` (“Leite integral”),
  `created_at`, `created_by`. `UNIQUE (category_id, lower(label))`.
- **`product_family_attribute`** — `family_id`, `category_id`, `attribute`,
  `value_text`, `value_boolean`, FKs para `category_attributes`. É o
  **snapshot dos eixos que definem a família**: a regra fica escrita na
  própria família, e não depende de o produto-semente ser editado depois.
- **`products.family_id`** UUID NULL, FK → `product_family(id)` ON DELETE SET
  NULL. Uma coluna, não uma tabela de membros: um produto tem **uma** identidade
  canônica; a FK torna impossível pertencer a duas.
- **`v_family_incoherent_members`** — membro cujos atributos atuais divergem do
  snapshot da família (ou que perdeu um eixo). O healthcheck lê essa view; a
  tela mostra a inconformidade em vez de comparar preço errado.

### 4.2 Regras de equivalência (o coração — e onde se erra)

- **Entra quem tem TODOS os eixos da categoria preenchidos e iguais** ao
  snapshot da família. Valor ausente **não** é “igual”: é fora.
- **Não separam**: marca, tamanho, tipo de embalagem, preço. (Tamanho é
  resolvido por `factor_base` na hora de comparar.)
- **Separam**: `product_type` (leite × bebida láctea × leite em pó × queijo),
  `fat_content` (integral × semidesnatado × desnatado), `lactose_free`,
  `variant` (A2, orgânico quando for linha própria).
- **Nunca automático.** O sistema **propõe** candidatos (mesma categoria +
  mesmos valores de eixo + mesma `base_unit`, ordenados por nome) e um humano
  confirma. Motivo: equivalência falsa produz “mais barato” falso, com cara de
  dado confiável — o custo do erro é alto e invisível.
- **Produto fundido (`merged_into`) não entra**; família apontando para fundido
  é inconformidade.

### 4.3 Comparação: API e tela

- **Continua igual** `GET /products/{id}/prices`: mesma marca, entre lojas.
- **Novo** `GET /families/{family_id}/alternatives?window_days=&as_of=&store_ids=`
  — por membro, o preço fresco por loja, normalizado por `base_unit`, com a
  `factor_base` da apresentação. Estados: `ALTERNATIVES` (≥2 membros com preço
  fresco na **mesma** unidade-base), `SINGLE_MEMBER`, `NO_FRESH_STORE`,
  `MIXED_UNITS` (G × ML nunca viram média), `INCOHERENT`.
- `lowest` só existe em `ALTERNATIVES`; empate destaca **todos** (P07
  preservada). Nenhum agregado mistura preço por marca com preço por família.
- **Tela:** dois blocos separados — *“Esta marca”* e *“Alternativas
  equivalentes (outras marcas)”*. O segundo nunca é chamado de “o mesmo
  produto” e sempre mostra a data da referência (a do Tirol no Sendas é de
  out/2025: isso muda a leitura).

### 4.4 Preenchimento dos atributos (o trabalho de verdade)

384 produtos: Laticínios 48, Mercearia 116, Hortifruti 80, Limpeza 41,
Bebidas 40, Carnes 22, Higiene 14, Padaria 12.

- **Método:** derivação por token do nome (`integral`, `desn`, `sem lactose`,
  `leite`, `queijo`, `iogurte`) → planilha de revisão → carga com
  `--dry-run`/`--apply`/`--verify`, no molde do que já foi feito para marca
  (`db/026`: `origem` derivado × informado, lote de auditoria, rollback).
- **Nunca escrever sem dry-run e auditoria**; valor duvidoso fica vazio (fora de
  família) em vez de adivinhado.
- **Piloto:** Laticínios completo (48). Meta: ≥40 com eixo completo e as 5
  marcas de leite integral na mesma família.
- **Depois:** Mercearia (116) — arroz, feijão, café, óleo, açúcar: maior retorno
  de comparação por quilo/litro.

### 4.5 Fases (cada uma prova uma coisa)

1. **Schema** (`db/033`) + eixos de Laticínios + auditoria. Prova: migração
   idempotente, self-check, nenhum produto alterado.
2. **Família piloto do leite integral** (5 produtos) + rota de leitura + bloco
   na tela. Prova: a tela diz “alternativa mais barata” com preço por litro e
   uma data, sem chamar de mesmo produto.
3. **Atributos de Mercearia** + famílias de arroz/feijão/café. Prova:
   ≥60% das linhas das notas revisadas caem em alguma família.
4. **Opcional:** alerta de “alternativa mais barata” — só depois de 2 e 3, e
   com decisão própria (o alerta atual é por produto).

### 4.6 Riscos e mitigação

- **Equivalência falsa** (o maior): todos os eixos obrigatórios, confirmação
  humana, `v_family_incoherent_members`, rótulo explícito na tela.
- **Unidade divergente** (G × ML): `MIXED_UNITS`, sem média nem “mais barato”.
- **Referência velha**: a janela já limita; a tela mostra a data em cada linha.
- **Tela confusa**: dois blocos, sem total misto, sem “economia” agregada.
- **Manutenção**: editar produto que está em família pode invalidar a
  equivalência → validação na escrita + healthcheck na view.
- **Escopo explosivo**: família é curada; não vira “agrupar tudo
  automaticamente” nem mexe no matcher, que continua conservador.

## 5. Decisões

**Respondidas por Jonas em 2026-11-29:** P01=A · P02=A · P03=A · P04=A · P05=A ·
P06=A · P07=A.

- **P01 — modelo:** **A** `product_family` + `products.family_id` + snapshot de
  eixos (aprovado); B) tabela de membros N:N.
- **P02 — entrada na família:** **A** sistema propõe, humano confirma
  (aprovado); B) automático por atributos iguais.
- **P03 — preenchimento dos atributos:** **A** derivação por token + revisão em
  planilha (aprovado); B) só à mão.
- **P04 — escopo do piloto:** **A** Laticínios/leite primeiro (aprovado);
  B) Laticínios + Mercearia de uma vez.
- **P05 — rótulo na tela:** **A** “alternativa equivalente (outra marca)”
  (aprovado); B) “mesmo produto, outra marca”.

**Abertas:**

- **P06 — apresentações:** A) normalizar por unidade-base, 1 L × 500 ml
  comparáveis (**recomendado**); B) só mesma apresentação.
- **P07 — eixo `product_type` em Laticínios:** A) acrescentar como dado, usado
  **só** pelo agrupamento de alternativas, sem tocar na identidade canônica
  (**recomendado**); B) não acrescentar e aceitar que leite e queijo possam ser
  propostos como alternativas, dependendo só da curadoria.


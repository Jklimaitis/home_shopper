# Classificação dos 384 produtos nas 8 categorias (TASK-DM-034)

**Status:** PROPOSTA — seed no branch do card, **canônico intocado**; a aplicação
no canônico é passo separado, com go do Jonas.
**Card:** `t_3d5001a0` · **Board:** `home_shopper`
**Branch:** `home_shopper/t_3d5001a0-task-dm-034-classificar-os-384-produtos`
**Data:** 2026-10-06

---

## 1. Resultado

Os **384 produtos** do catálogo foram classificados a partir da evidência verbatim
do cupom (`presentation_sources.description_raw`). **384 com categoria, 0 sem categoria** —
a decisão final do Jonas de 2026-10-06 deu destino aos 26 que estavam em aberto, e o seed
passou a **abortar** se algum produto ficar sem categoria ou se o mapeamento não cobrir o
catálogo inteiro.

| Categoria | Produtos |
|---|---:|
| Laticínios | 50 |
| Carnes | 22 |
| Mercearia | 118 |
| Bebidas | 42 |
| Hortifruti | 80 |
| Padaria | 14 |
| Limpeza | 44 |
| Higiene | 14 |
| *(sem categoria)* | 0 |
| **Total** | **384** |

A contagem de **Higiene (14)** bate exatamente com o balde medido em 2026-10-05 no canônico
pela decisão D7 §4 (`docs/decisions/2026-10-05-escopo-8-categorias-limpeza-higiene.md`)
— corroboração independente da fronteira usada aqui. A de **Limpeza (44)** é aquele balde
de 34 mais os **10 itens** que a decisão de 2026-10-06 mandou para lá (§4.2 e §4.3).

Os **22** de `Carnes` incluem os **5 produtos de ovo** (§4.1) — não são sobra de
"proteína animal" por semelhança.

## 2. Método e rastreabilidade

1. Os 384 nomes foram lidos do canônico (`select name from products`), com `base_unit`,
   o texto verbatim do cupom e o código observado (`observed_code`) por nota.
2. Cada linha do seed carrega **nome canônico → categoria → justificativa**; a
   justificativa cita o texto do cupom e, quando decisivo, o código observado/EAN.
3. A fronteira de Limpeza/Higiene vem da decisão **D7** (ACEITA, Jonas, 2026-10-05).
   A das 6 categorias alimentares vem do `PRD.md` §6.2.2 e da spec aceita
   `docs/superpowers/specs/2026-10-01-product-equivalence-by-category.md`.
4. A tabela de classificação foi validada contra o banco: 384 nomes, 0 faltando, 0 sobrando,
   0 duplicado (`validate_classification.py`), e o seed contra a mesma lista de nomes
   (`coverage.py`).

## 3. A regra do "tipo é diferente" foi respeitada

Nenhum produto foi fundido ou classificado por parecer com outro. As quatro linhas
apontadas pelo Jonas continuam distintas e todas em **Hortifruti**:

| Produto | Evidência do cupom | Categoria |
|---|---|---|
| `MAMAO PAPAYA KG` | `MAMAO PAPAYA KG` | Hortifruti |
| `MAMAO FORMOSA KG` | `MAMAO FORMOSA KG` · `MAMAO FORMOSA kg` | Hortifruti |
| `CEBOLA KG` | `CEBOLA KG` · `CEBOLA kg` | Hortifruti |
| `CEBOLA ROXA KG` | `CEBOLA ROXA KG` | Hortifruti |

`CEBOLA ROXA KG` é Hortifruti por ser cebola *in natura* — não porque "parece" `CEBOLA KG`.
As duas linhas continuam separadas no catálogo.
O mesmo critério vale para os itens que entraram nesta rodada e se parecem:
`PAP TOAL SNOB CLA 2U` e `TOALHA PAP SNOB C/2` **continuam duas linhas** e foram para
**Mercearia** pela mesma regra de classe de produto (papel-toalha), não por semelhança de
nome entre si.

## 4. As decisões de 2026-10-06 para os 26 que estavam em aberto

**0 de 384 produtos sem categoria.** A rodada anterior deixava 26 como NULL; o Jonas
decidiu todos. Nenhum é placeholder e nenhum ficou sem destino.

### 4.1 Os 5 ovos → `Carnes`

A pergunta foi respondida pelo Jonas em 2026-10-06 (card `t_e1fae368`, comentário de
01:55):

> "Ovo é considerado Proteína - entra junto com Bovinos, Aves"

Bovinos e Aves são `Carnes`, então ovo entra em `Carnes`. Cada linha do seed cita essa
decisão na justificativa.

| Produto | Evidência do cupom |
|---|---|
| `ovo org c ftoca 20un` | "OVO ORG C FTOCA 20UN" |
| `ovos faz.toca org.caip.tp.gde.verm.20un` | "OVOS FAZ.TOCA ORG.CAIP.TP.GDE.VERM.20un" |
| `ovos ito caip c/10` | "OVOS ITO CAIP C/10" |
| `ovos ito caip verm` | "OVOS ITO CAIP VERM" |
| `ovos raiar org.caip.t.gde.verm.20un` | "OVOS RAIAR ORG.CAIP.T.GDE.VERM.20un" |

**`provoleta` foi medida e NÃO entra aqui.** O coordenador pediu a medição: o casamento
com OVO/OVOS é substring dentro da palavra (`pr-o-v-o-leta`); a grafia verbatim do cupom é
a palavra nua `PROVOLETA`, sem nenhum outro token (medido em `presentation_sources.
description_raw`, 1 fonte). É queijo fresco → `Laticínios`, onde já estava. **São 5 ovos,
não 6**, e a contagem de `Carnes` é **22**, não 23.

**Consequência de modelagem (registro, não decisão nova):** `Carnes` declara
`species`, `cut` e `seasoning` (`category_attributes`). `cut` e `seasoning` não se
aplicam a ovo; pela semântica de três estados da spec de equivalência
(`docs/superpowers/specs/2026-10-01-product-equivalence-by-category.md`, seção
"Semântica de três estados"), atributo declarado que não se aplica ao produto vira
*desconhecido* falso. É o mesmo efeito que motivou o NULL anteriormente — a
categoria agora é decisão do dono, e o ponto fica aqui registrado para o card de
equivalência decidir se `cut`/`seasoning` precisam de exceção para ovo.

### 4.2 `ALCOOL COOPER 1L CLA` → `Limpeza`

A D7 §4 registrou este item entre os casos-limite que ela não resolveu. O Jonas resolveu em
2026-10-06:

> "esse é considerado produto de Limpeza. Álcool para bebidas NUNCA vem escrito dessa forma"

O cupom traz `ALCOOL COOPER 1L CLA`: `1L` e `CLA` são a grafia de **álcool cristal
doméstico**. Álcool de bebida aparece no cupom como `ALCOOL DE BEBIDA`/`ETANOL`/cerveja/vinho,
nunca `CLA 1L`. A linha do seed cita essa decisão na justificativa.

| Produto | Evidência do cupom | Categoria |
|---|---|---|
| `alcool cooper 1l cla` | "ALCOOL COOPER 1L CLA" (1L + CLA = cristal doméstico) | Limpeza |

### 4.3 Os 20 itens que estavam sem categoria → `Mercearia`/`Limpeza`

O Jonas decidiu em 2026-10-06 que **nenhum fica NULL** e deu destino a cada um. A linha
do seed cita a decisão e o texto do cupom.

#### 11 → `Mercearia`

| Produto | Justificativa |
|---|---|
| `bicarbona kitano 80g` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): bicarbonato é item de mercearia; cupom "BICARBONA KITANO 80G" |
| `carvao 5kg` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): carvão é item de mercearia; cupom "CARVAO 5KG" |
| `chiksupre300gr` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): leitura do Jonas do texto do cupom — "Chiken Supreme 300GR" (nuggets); cupom "CHIKSUPRE300GR" (SEARA, 300 g, R$ 9,90) |
| `filtro aroma max 103` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): filtro de café é item de mercearia; cupom "FILTRO AROMA MAX 103" |
| `filtro melitta papel gde.103 30un` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): filtro de café é item de mercearia; cupom "FILTRO MELITTA PAPEL GDE.103 30un" |
| `guard kitch 22,7x22,` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): guardanapo é item de mercearia; cupom "GUARD KITCH 22,7X22," |
| `l.seki espatula b un` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): utensílio de cozinha é item de mercearia; cupom "L.SEKI ESPATULA B UN" |
| `pap mant faci 7,5x30` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): papel-manteiga é item de mercearia; cupom "PAP MANT FACI 7,5X30" |
| `pap toal snob cla 2u` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): papel-toalha é item de mercearia; cupom "PAP TOAL SNOB CLA 2U" |
| `pq premium 400g` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): leitura do Jonas do texto do cupom — "Pão de Queijo Premium 400g"; cupom "PQ PREMIUM 400G" |
| `toalha pap snob c/2` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): papel-toalha é item de mercearia — mesma classe de "PAP TOAL SNOB CLA 2U"; ⚠ este item NÃO estava nomeado na lista do coordenador e é a única inferência desta rodada (relatório §4.3); cupom "TOALHA PAP SNOB C/2" |

#### 9 → `Limpeza`

| Produto | Justificativa |
|---|---|
| `hidrost blister 50ml` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): sanitizante à base de hipoclorito de sódio para higienização de alimentos; cupom "HIDROST BLISTER 50ML" |
| `prot fog facili c/12` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino; ajuste posterior do dono: os dois protetores de fogão ficam juntos em Limpeza): protetor de fogão; cupom "PROT FOG FACILI C/12" |
| `prot wyda mol 27x27` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino; ajuste posterior do dono: os dois protetores de fogão ficam juntos em Limpeza): protetor de boca de fogão; cupom "PROT WYDA MOL 27X27" (Wyda, 27x27) |
| `qa lv rp cc` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): "Lava Roupa Concentrado"; cupom "QA LV RP CC" |
| `sac 58x70cm cinza` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): sacola/embalagem; cupom "SAC 58X70CM CINZA" (R$ 0,25 a unidade) |
| `sacola biopl.reut.cza.` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): sacola/embalagem reutilizável; cupom "SACOLA BIOPL.REUT.CZA." |
| `sacola biopl.reut.vde.` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): sacola/embalagem reutilizável; cupom "SACOLA BIOPL.REUT.VDE." |
| `sacola ret b4u 35x40` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): sacola/embalagem; cupom "SACOLA RET B4U 35X40" |
| `sacola verde sp 48x5` | decisão do Jonas de 2026-10-06 (os 20 que a decisão D7 §4 listava fora das 8 passam a ter destino): sacola/embalagem; cupom "SACOLA VERDE SP 48X5" |

### 4.4 Pontos registrados para o Jonas (não são erro do seed)

- **`toalha pap snob c/2` não estava nomeado em nenhuma das listas do coordenador.** As
  listas dos 26 nomeavam 25 itens; este sobrou. Como ele é papel-toalha — a mesma classe de
  `pap toal snob cla 2u`, que a decisão mandou para `Mercearia` — ficou em **Mercearia**.
  É a **única inferência** desta rodada; se o destino correto for outro, é 1 linha de dados.
- **Os dois protetores de fogão ficaram juntos em `Limpeza`** (ajuste do dono sobre a
  transcrição anterior, que punha `prot wyda mol 27x27` em `Mercearia`): `prot fog facili
  c/12` e `prot wyda mol 27x27`.
- **Ovos e atributos de `Carnes`** (§4.1): `cut`/`seasoning` não se aplicam a ovo e gerariam
  *desconhecido* falso se exigidos sem exceção. Ponto para o card de equivalência, não para
  este.

### Leitura para o Jonas

- **Os 26 resolvidos.** 5 ovos → `Carnes`; `ALCOOL COOPER 1L CLA` → `Limpeza`; os 20
  restantes → 11 `Mercearia` + 9 `Limpeza`. Total: **384 classificados, 0 NULL**, e o seed
  agora **aborta** se sobrar qualquer produto sem categoria (§1 e §6).
- **`provoleta` medido: NÃO é ovo** (grafia verbatim `PROVOLETA`, queijo fresco) → segue em
  `Laticínios`; `Carnes` fica com **22**, não 23.
- **Um ponto para confirmar** (§4.4): o papel-toalha `toalha pap snob c/2`, que não aparecia
  em nenhuma das listas, foi para `Mercearia` pela mesma regra do `pap toal snob cla 2u`.

## 5. Como aplicar

```
# em base descartável primeiro (dump do canônico restaurado em container novo):
docker exec -i <container> psql -U home_shopper -d <db> -v ON_ERROR_STOP=1 \
    -f - < seeds/2026-10-06-product-category-classification.sql
```
Pré-requisito: `seeds/2026-10-05-categories-and-attributes.sql` na versão D7
(8 categorias / 14 declarações). Essa versão **já está na `main`** (PR #7, commit
`d7265db`) e o canônico está nela desde 2026-10-06; só uma cópia de branch cortado antes
do PR #7 ainda tem 6 categorias / 10 declarações. Sem as 8 categorias o seed aborta com
mensagem explícita.

## 6. Verificação executada (2026-10-06)

Container descartável `hs-dm034r4` (`postgres:16-alpine`), canônico **apenas lido**
(`pg_dump`, `select`). Log: `/home/jonask/.local/share/hermes-ops/t_3d5001a0/round4_impl/verify_r4.log`
(a seção `ADENDO` do mesmo log traz os dois negativos refeitos e a convergência B).

| Prova | Resultado |
|---|---|
| Cadeia CI (`db/001`..`db/014`, 14 arquivos, em banco novo) + `tests/smoke_test.sql` | **rc=0**, 11 blocos `RESULT: PASS`, 0 `FAIL`, 0 `ERROR` — inalterada (o seed vive em `seeds/`, fora do glob `db/`) |
| Cobertura 1:1 dos 384 nomes do mapeamento contra o canônico | 384 produtos no banco · 384 linhas no mapeamento · **0 faltando, 0 sobrando, 0 duplicado** (`coverage.py` lê o seed como texto e `validate_classification.py`, ambos rc=0) |
| Forma das 384 linhas do seed | 384 linhas · 0 categoria inválida · 0 justificativa vazia · 0 nome duplicado · **0 sem categoria** (`seed_rows_check.py`, rc=0); 383 das 384 citam a grafia do cupom entre aspas — a 384ª (`milho verde 750g`) cita o código interno da loja (8226), que é evidência de cupom da mesma natureza |
| Seed aplicado sobre clone do canônico (384 produtos, 8 categorias, 14 declarações) | **rc=0**; `INSERT 0 384`, `UPDATE 384`; `NOTICE: classificação OK: 384 classificados, 0 sem categoria, de 384` |
| Contagem por categoria medida no clone | **Mercearia 118** · Hortifruti 80 · Laticínios 50 · **Limpeza 44** · Bebidas 42 · **Carnes 22** · Higiene 14 · Padaria 14 · sem categoria **0** (soma 384) |
| Idempotência (run 2) | `UPDATE 0`, auto-check OK — reexecutar não altera nada |
| Convergência A (3 produtos com categoria errada e reaplicação) | `ovo org c ftoca 20un` → `Bebidas`, `sacola verde sp 48x5` → `Bebidas` e `abacate kg` → `Carnes`; reaplicar devolve `Carnes`, `Limpeza` e `Hortifruti`; auto-check OK |
| Convergência B (produto mapeado devolvido a NULL e reaplicação) | `sacola verde sp 48x5` a NULL → reaplicar: `UPDATE 1`, NOTICE OK, NULL volta a **0** e o produto volta a `Limpeza` — NULL de produto mapeado é reparado, não tolerado |
| Teste negativo 1 (cadeia `db/` em banco novo, **0 categorias**) | rc=3, aborta: `ERROR: as 8 categorias da decisão D7 não estão presentes (0 encontradas)`; 0 produtos classificados depois do aborto — o seed não classifica parcialmente em silêncio |
| Teste negativo 2 (produto no catálogo que o mapeamento **não cobre**) | inserido 1 produto novo (catálogo 384 → 385) e reaplicado → rc=3, aborta: `ERROR: o catálogo tem 385 produto(s) e este mapeamento cobre 384: atualize o mapeamento antes de aplicar`; transação revertida (384 seguem classificados, o novo segue NULL) — nenhuma categoria vazia é tolerada |
| `tests/smoke_test.sql` sobre o clone do canônico, **antes × depois** do seed | rc=3 nas duas pontas, saída **idêntica** (ordenada; único `ERROR` é o pré-existente `more than one row returned by a subquery used as an expression`, linha 30) → **sem regressão**. A falha é pré-existente e é a razão documentada de o seed de categorias viver fora de `db/` |
| Canônico `home_shopper-db` | `products=384`, `categories=8`, `category_attributes=14`, `products.category_id IS NOT NULL = 0` — **intocado** |
| Medição que sustenta as decisões (`presentation_sources.description_raw`, canônico) | `provoleta` → grafia nua `PROVOLETA` (não é ovo) · 5 ovos com grafia própria · `alcool cooper 1l cla` → `ALCOOL COOPER 1L CLA` |
| `python3 scripts/guard_dados_sensiveis.py` | `guard: OK -- 90 arquivo(s) verificado(s), nenhum dado pessoal`, rc=0 |

## 7. Dependência e hotspot registrados

- **`seeds/2026-10-05-categories-and-attributes.sql`** — o hotspot **deixou de existir**: a
  versão D7 (8 categorias / 14 declarações) **já está na `main`** (PR #7, commit `d7265db`),
  e o canônico está em 8/14. Este branch foi **rebasado em `origin/main`** (`d7265db`), então
  a cópia 6/10 que existia aqui por ter sido cortado de `19015a2` não existe mais: worktree e
  `main` estão na mesma versão. Quem aplicar os seeds em ordem usa a versão da `main`; não há
  nada pendente de outro card bloqueando este. O arquivo não foi tocado aqui — é de outro card.
- **`products.category_id` no canônico continua NULL nos 384** — a aplicação é o passo
  seguinte, com go do Jonas.
# Classificação dos 384 produtos nas 8 categorias (TASK-DM-034)

**Status:** PROPOSTA — seed no branch do card, **canônico intocado**; a aplicação
no canônico é passo separado, com go do Jonas.
**Card:** `t_3d5001a0` · **Board:** `home_shopper`
**Branch:** `home_shopper/t_3d5001a0-task-dm-034-classificar-os-384-produtos`
**Data:** 2026-10-06

---

## 1. Resultado

Os **384 produtos** do catálogo foram classificados a partir da evidência verbatim
do cupom (`presentation_sources.description_raw`). **358** ficaram com categoria e
**26** ficaram deliberadamente sem categoria (`category_id` NULL), listados no §4.

| Categoria | Produtos |
|---|---:|
| Laticínios | 50 |
| Carnes | 17 |
| Mercearia | 107 |
| Bebidas | 42 |
| Hortifruti | 80 |
| Padaria | 14 |
| Limpeza | 34 |
| Higiene | 14 |
| *(sem categoria)* | 26 |
| **Total** | **384** |

A contagem de **Limpeza (34)** e **Higiene (14)** bate exatamente com o balde medido em
2026-10-05 no canônico pela decisão D7 §4 (`docs/decisions/2026-10-05-escopo-8-categorias-limpeza-higiene.md`)
— corroboração independente da fronteira usada aqui.

## 2. Método e rastreabilidade

1. Os 384 nomes foram lidos do canônico (`select name from products`), com `base_unit`,
   o texto verbatim do cupom e o código observado (`observed_code`) por nota.
2. Cada linha do seed carrega **nome canônico → categoria → justificativa**; a
   justificativa cita o texto do cupom e, quando decisivo, o código observado/EAN.
3. A fronteira de Limpeza/Higiene vem da decisão **D7** (ACEITA, Jonas, 2026-10-05).
   A das 6 categorias alimentares vem do `PRD.md` §6.2.2 e da spec aceita
   `docs/superpowers/specs/2026-10-01-product-equivalence-by-category.md`.
4. A tabela de classificação foi validada contra o banco: 384 nomes, 0 faltando, 0 sobrando,
   0 duplicado (`validate_classification.py`).

## 3. A regra do "tipo é diferente" foi respeitada

Nenhum produto foi fundido ou classificado por semelhança de nome. As quatro linhas
apontadas pelo Jonas continuam distintas e todas em **Hortifruti**:

| Produto | Evidência do cupom | Categoria |
|---|---|---|
| `MAMAO PAPAYA KG` | `MAMAO PAPAYA KG` | Hortifruti |
| `MAMAO FORMOSA KG` | `MAMAO FORMOSA KG` · `MAMAO FORMOSA kg` | Hortifruti |
| `CEBOLA KG` | `CEBOLA KG` · `CEBOLA kg` | Hortifruti |
| `CEBOLA ROXA KG` | `CEBOLA ROXA KG` | Hortifruti |

`CEBOLA ROXA KG` é Hortifruti por ser cebola *in natura* — não porque "parece" `CEBOLA KG`.
As duas linhas continuam separadas no catálogo.

## 4. Não classificados (category_id NULL)

**26 de 384** produtos. Nenhum é placeholder: cada um tem um motivo.
A regra do card é não forçar, e `products.category_id` aceita NULL por desenho.

### Fora das 8 pela decisão D7 §4 (13)

| Produto | Motivo |
|---|---|
| `bicarbona kitano 80g` | listado fora das 8 pela decisão D7 §4 (bicarbonato); cupom "BICARBONA KITANO 80G" |
| `carvao 5kg` | listado fora das 8 pela decisão D7 §4 (carvão); cupom "CARVAO 5KG" |
| `filtro aroma max 103` | listado fora das 8 pela decisão D7 §4 (filtro de café); cupom "FILTRO AROMA MAX 103" |
| `filtro melitta papel gde.103 30un` | listado fora das 8 pela decisão D7 §4 (filtro de café); cupom "FILTRO MELITTA PAPEL GDE.103 30un" |
| `guard kitch 22,7x22,` | listado fora das 8 pela decisão D7 §4 (guardanapo); cupom "GUARD KITCH 22,7X22," |
| `pap mant faci 7,5x30` | listado fora das 8 pela decisão D7 §4 (papel-manteiga); cupom "PAP MANT FACI 7,5X30" |
| `pap toal snob cla 2u` | listado fora das 8 pela decisão D7 §4 (papel-toalha); cupom "PAP TOAL SNOB CLA 2U" |
| `sac 58x70cm cinza` | listado fora das 8 pela decisão D7 §4 (sacola/embalagem; R$ 0,25 a unidade); cupom "SAC 58X70CM CINZA" |
| `sacola biopl.reut.cza.` | listado fora das 8 pela decisão D7 §4 (sacola/embalagem); cupom "SACOLA BIOPL.REUT.CZA." |
| `sacola biopl.reut.vde.` | listado fora das 8 pela decisão D7 §4 (sacola/embalagem); cupom "SACOLA BIOPL.REUT.VDE." |
| `sacola ret b4u 35x40` | listado fora das 8 pela decisão D7 §4 (sacola/embalagem); cupom "SACOLA RET B4U 35X40" |
| `sacola verde sp 48x5` | listado fora das 8 pela decisão D7 §4 (sacola/embalagem); cupom "SACOLA VERDE SP 48X5" |
| `toalha pap snob c/2` | listado fora das 8 pela decisão D7 §4 (papel-toalha); cupom "TOALHA PAP SNOB C/2" |

### Ovos — nenhuma das 8 categorias os cobre (5)

| Produto | Motivo |
|---|---|
| `ovo org c ftoca 20un` | ovos: nenhuma das 8 categorias os cobre (Laticínios = leite/iogurte/queijo); cupom "OVO ORG C FTOCA 20UN" |
| `ovos faz.toca org.caip.tp.gde.verm.20un` | ovos: nenhuma das 8 categorias os cobre; cupom "OVOS FAZ.TOCA ORG.CAIP.TP.GDE.VERM.20un" |
| `ovos ito caip c/10` | ovos: nenhuma das 8 categorias os cobre; cupom "OVOS ITO CAIP C/10" |
| `ovos ito caip verm` | ovos: nenhuma das 8 categorias os cobre; cupom "OVOS ITO CAIP VERM" |
| `ovos raiar org.caip.t.gde.verm.20un` | ovos: nenhuma das 8 categorias os cobre; cupom "OVOS RAIAR ORG.CAIP.T.GDE.VERM.20un" |

### Utilidade doméstica fora da lista de Limpeza (2)

| Produto | Motivo |
|---|---|
| `l.seki espatula b un` | utensílio de cozinha, não consumível — fora das 8; cupom "L.SEKI ESPATULA B UN" |
| `prot fog facili c/12` | protetor de fogão (utilidade doméstica não listada em Limpeza) — fora das 8; cupom "PROT FOG FACILI C/12" |

### Texto do cupom não identifica o produto (5)

| Produto | Motivo |
|---|---|
| `chiksupre300gr` | texto do cupom não identifica o produto (SEARA, 300 g, R$ 9,90); não classificar por semelhança de nome; cupom "CHIKSUPRE300GR" |
| `hidrost blister 50ml` | texto do cupom não identifica o produto (50 ml, blister); cupom "HIDROST BLISTER 50ML" |
| `pq premium 400g` | texto do cupom não identifica o produto (400 g, R$ 14,90); não classificar por semelhança de nome; cupom "PQ PREMIUM 400G" |
| `prot wyda mol 27x27` | texto do cupom não identifica o produto (Wyda, 27x27); fora das 8; cupom "PROT WYDA MOL 27X27" |
| `qa lv rp cc` | texto do cupom abreviado não identifica o produto; cupom "QA LV RP CC" |

### Caso-limite deixado aberto pela decisão D7 §4 (1)

| Produto | Motivo |
|---|---|
| `alcool cooper 1l cla` | caso-limite deixado explicitamente aberto pela decisão D7 §4 (limpeza × higiene); cupom "ALCOOL COOPER 1L CLA" |

### Leitura para o Jonas

- **Ovos (5 produtos)** são a única lacuna de escopo real: `Laticínios` é definida no
  PRD como *leite, iogurte, queijo*, e os atributos declarados dela (`fat_content`,
  `lactose_free`) não se aplicam a ovo. Classificá-los ali criaria *desconhecido* falso
  nesses dois atributos. Se a decisão for que ovos entram em `Laticínios`, é **1 linha
  de dados** neste seed (5 nomes mudam de NULL para `Laticínios`).
- **`ALCOOL COOPER 1L CLA`** é o caso-limite que a própria D7 §4 deixou em aberto.
- Os 5 textos não identificáveis (`CHIKSUPRE300GR`, `PQ PREMIUM 400G`, `QA LV RP CC`,
  `HIDROST BLISTER 50ML`, `PROT WYDA MOL 27X27`) precisam de revisão humana/ingestão — não
  foram adivinhados por semelhança de nome.

## 5. Como aplicar

```
# em base descartável primeiro (dump do canônico restaurado em container novo):
docker exec -i <container> psql -U home_shopper -d <db> -v ON_ERROR_STOP=1 \
    -f - < seeds/2026-10-06-product-category-classification.sql
```
Pré-requisito: `seeds/2026-10-05-categories-and-attributes.sql` na versão D7
(8 categorias / 14 declarações) — o canônico já está nessa versão desde 2026-10-06.
Sem as 8 categorias o seed aborta com mensagem explícita.

## 6. Verificação executada (2026-10-06)

Container descartável `hs-dm034` (`postgres:16-alpine`), canônico **apenas lido** (`pg_dump`, `select`).
Log: `/home/jonask/.hermes/profiles/knuckles/cache/scratch/verify_dm034.log`.

| Prova | Resultado |
|---|---|
| Cadeia CI (`db/001`..`db/013` em banco novo) + `tests/smoke_test.sql` | **rc=0**, 11 blocos `RESULT: PASS`, 0 `FAIL` — inalterada (o seed vive em `seeds/`, fora do glob `db/`) |
| Seed aplicado sobre clone do canônico (384 produtos, 8 categorias, 14 declarações) | **rc=0**; `INSERT 0 384`, `UPDATE 358`; `NOTICE: classificação OK: 358 classificados, 26 sem categoria, de 384` |
| Contagem por categoria medida no clone | Mercearia 107 · Hortifruti 80 · Laticínios 50 · Bebidas 42 · Limpeza 34 · sem categoria 26 · Carnes 17 · Higiene 14 · Padaria 14 |
| Idempotência (run 2) | `UPDATE 0` / `UPDATE 0`, auto-check OK — reexecutar não altera nada |
| Convergência | `abacate kg` corrompido para `Carnes` → reaplicar o seed devolve `Hortifruti`; auto-check OK |
| Teste negativo (só as 6 categorias antigas) | aborta: `ERROR: as 8 categorias da decisão D7 não estão presentes (6 encontradas)` — o seed não classifica parcialmente em silêncio |
| `tests/smoke_test.sql` sobre o clone do canônico, **antes × depois** do seed | rc=3 nas duas pontas, saída **idêntica** (`more than one row returned by a subquery used as an expression`, linha 30) → **sem regressão**. A falha é pré-existente e é a razão documentada de o seed de categorias viver fora de `db/` |
| Canônico `home_shopper-db` | `products=384`, `categories=8`, `products.category_id IS NOT NULL = 0` — **intocado** |
| `python3 scripts/guard_dados_sensiveis.py` | `guard: OK -- 88 arquivo(s) verificado(s), nenhum dado pessoal`, rc=0 |

## 7. Dependência e hotspot registrados

- **`hotspot: seeds/2026-10-05-categories-and-attributes.sql`** — a versão com as 8 categorias
  (decisão D7) **não está na `main`**: ela vive no branch do card `t_8d36d150` (TASK-DM-029).
  A `main` (e este worktree) ainda têm o seed de **6 categorias / 10 declarações**, enquanto o
  canônico já está com **8 / 14**. Quem aplicar os seeds em ordem num catálogo novo vai bater no
  abort explícito deste seed até o DM-029 entrar. Não foi corrigido aqui: é arquivo de outro card.
- **`products.category_id` no canônico continua NULL nos 384** — a aplicação é o passo seguinte,
  com go do Jonas.

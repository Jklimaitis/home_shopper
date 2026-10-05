# Conciliação fontes × carga existente — PILOT-D

**Data**: 2026-10-05 (-03)
**Executor**: knuckles
**Pais**: PILOT-B (fontes preservadas) e PILOT-C (critérios de conciliação)
**Critério aplicado**: `docs/operations/receipt-audit-acceptance.md` (PILOT-C)
**Conclusão**: **`partial`**

Este relatório contém apenas metodologia, identificadores não pessoais, contagens
e agregados. Nenhuma chave de acesso, CPF, URL de consulta ou segredo. O
detalhamento por compra e por posição de linha, com os valores de origem, está no
artefato privado (caminhos na seção final).

---

## 1. Objetivo e escopo

Comparar, compra por compra e linha por linha, as fontes preservadas por PILOT-B
com os dados carregados no banco de desenvolvimento, aplicando os critérios de
PILOT-C — **sem alterar nenhum dado**. Não houve DML, DDL, loader, migration,
commit, push nem mudança de configuração.

## 2. Bases e fontes confrontadas

| Conjunto | O que é | Notas | Linhas |
|---|---|---|---|
| Fonte **preservada** | cópia de arquivo de origem localizado (PILOT-B) | 11 | 467 |
| Fonte **reconstruída** | gerada de `precos` por D2=(c) do TASK-DB-005 | 4 | 106 |
| Total de insumos | | **15** | **573** |

Bases confrontadas (mesmo schema, coluna a coluna):

- **`home_shopper-db`** — base **canônica** (D1=(A), `docs/decisions/2026-10-05-canonical-database.md`).
- **`preco-pg` / `precos`** — rede de segurança, mantida; usada como **contraprova**.

O card autorizava o container `preco-pg`; a decisão D1=(A) de 2026-10-05 definiu
`home_shopper-db` como canônico e o handoff aprovado de PILOT-B pede a conciliação
**contra a base canônica**. A conciliação foi executada contra as duas: o resultado
é **idêntico** (seção 7). Reporta-se o canônico.

## 3. Verificação obrigatória do modo de transação

Primeira leitura, antes de qualquer consulta de negócio, nos dois containers:

```sql
BEGIN READ ONLY;
SHOW transaction_read_only;      -- esperado: on
SELECT count(*) FROM purchase_notes;
ROLLBACK;
```

Resultado em ambos: `transaction_read_only = on`, `purchase_notes = 15`. Como o
modo veio `on`, a conciliação prosseguiu. Todas as demais leituras também rodaram
em `BEGIN READ ONLY; … ROLLBACK;`. Nenhuma transação de escrita foi aberta.

## 4. Comandos utilizados

```bash
# smoke test de modo de transação (nos dois containers)
docker exec -i <container> psql -U <user> -d <db> -v ON_ERROR_STOP=1 \
  -c "BEGIN READ ONLY;" -c "SHOW transaction_read_only;" \
  -c "SELECT count(*) FROM purchase_notes;" -c "ROLLBACK;"

# export somente-leitura das tabelas confrontadas (CSV) -> area privada
docker exec -i <container> psql -U <user> -d <db> -q -v ON_ERROR_STOP=1 \
  -c "BEGIN READ ONLY;" \
  -c "COPY (SELECT ... FROM <tabela> ORDER BY id) TO STDOUT WITH (FORMAT csv, HEADER true);" \
  -c "ROLLBACK;"

# conciliacao (Decimal em Python; nenhuma chave completa gravada)
python3 /home/jonask/.local/share/home_shopper/private/receipt-audit/pilot_d/reconcile.py \
        <dir_csv_do_banco> <saida.json>

# recontagem do manifesto de PILOT-B por codigo
python3 /home/jonask/.local/share/home_shopper/private/receipt-audit/pilot_b_inventory.py

# guard de dados sensiveis
python3 scripts/guard_dados_sensiveis.py
```

O motor de conciliação lê as fontes e os CSVs exportados e compara campo a campo.
Dinheiro em `NUMERIC` no banco e `Decimal` em Python; nunca float. Os valores são
serializados como string decimal para não perder precisão no JSON.

## 5. Contagens antes e depois

| Medida | Antes | Depois |
|---|---|---|
| Compras (`purchase_notes`) — canônico | 15 | 15 |
| Compras — `precos` | 15 | 15 |
| Linhas (`line_items`) — canônico | 573 | 573 |
| Linhas — `precos` | 573 | 573 |
| `sum(line_total)` | 6275.60 | 6275.60 |

Recontagem do manifesto por código (`pilot_b_inventory.py`): **11/467 preservadas
+ 4/106 reconstruídas = 15/573**, 13 chaves distintas e 2 notas sem chave,
0 sobreposição, manifesto **CONFERE**, exit 0. As contagens não mudaram: nenhuma
linha foi alterada. Igualdade de totais não é usada como prova de identidade do
lote — a correspondência é verificada por chave (seção 6).

## 6. Método de correspondência

- **Compra**: casada por `access_key` (44 dígitos) quando presente na fonte; as
  duas notas sem chave casaram pela chave natural (`cnpj` + `purchase_date`).
  Resultado: **15 de 15 notas casadas** (13 por chave, 2 por chave natural),
  15 notas do banco consumidas, 0 sobras de um lado ou do outro.
- **Linha**: comparada **por posição** (`line_no`), sem deduplicar, inclusive
  quando descrição ou produto se repetem. 573 de 573 posições correspondidas;
  0 posição extra no banco, 0 posição faltante.
- Cada campo monetário recebeu classificação independente; a classificação da
  linha é a pior entre os campos; a da compra, a pior entre as linhas.

## 7. Resultado por conceito e por campo

Duas leituras, derivadas dos mesmos campos:

- **literal** — pior caso sobre **todos** os campos, incluindo lacunas de
  modelagem do schema (leitura estrita do PILOT-C).
- **dados** — pior caso apenas sobre os campos de **valor** que o schema e o
  loader efetivamente carregam (fidelidade da carga).

| Campo / conceito | match | rounding_warning | mismatch | missing_source |
|---|---:|---:|---:|---:|
| `access_key` | 15 | 0 | 0 | 0 |
| `purchase_date` | 15 | 0 | 0 | 0 |
| `amount_paid` (valor pago) | 15 | 0 | 0 | 0 |
| `issuer_cnpj` | 15 | 0 | 0 | 0 |
| `soma_das_linhas` | 15 | 0 | 0 | 0 |
| `quantity` | 573 | 0 | 0 | 0 |
| `unit_price` | 573 | 0 | 0 | 0 |
| `line_total` | 573 | 0 | 0 | 0 |
| `description_raw` | 573 | 0 | 0 | 0 |
| `sale_unit` | 573 | 0 | 0 | 0 |
| `product_name_norm` | 573 | 0 | 0 | 0 |
| `line_total` × `quantity×unit_price` (§3) | 569 | **4** | 0 | 0 |
| `total_bruto` (sem coluna no banco) | 0 | 0 | 4 | 11 |
| `discount_total` (sem coluna no banco) | 0 | 0 | 4 | 11 |
| `troco` (sem coluna no banco) | 11 | 0 | 4 | 0 |
| `tributos` (sem coluna no banco) | 8 | 0 | 7 | 0 |
| `payment_method` (coluna não populada) | 0 | 0 | 11 | 4 |
| `store_name` (nome de exibição do loader) | 4 | 0 | 11 | 0 |
| `factor_base` (derivado no loader) | 0 | 0 | 573 | 0 |
| `discount_line` (default do banco) | 0 | 0 | 573 | 0 |
| `total_bruto − discount = amount_paid` | 4 | 0 | 0 | 11 |

Agregado por compra e por linha:

| Escopo | literal | dados |
|---|---|---|
| Compras | 4 `mismatch`, 11 `missing_source` | 14 `match`, 1 `rounding_warning` |
| Linhas | 573 `mismatch` | 569 `match`, 4 `rounding_warning` |
| Global | `missing_source` | `rounding_warning` |

A leitura **dados** é a que mede a fidelidade da carga: **todo valor que a fonte
declara e que o schema carrega casa exatamente** — `amount_paid`, `quantity`,
`unit_price`, `line_total`, `description_raw`, `sale_unit`, `product_name_norm`,
`purchase_date`, `issuer_cnpj`, `access_key` e `soma_das_linhas`, sem uma única
divergência. A leitura **literal** é dominada por lacunas de modelagem
(`missing_source` do que a fonte não declara e `mismatch` do que o banco não
modela), que não são divergência de dado.

## 8. Divergências classificadas

1. **Arredondamento de um centavo — 4 linhas, todas na mesma nota (Sendas,
   2025-10-19).** `line_total` da fonte é **R$ 0,01 menor** que
   `round(quantity × unit_price, 2)` nas posições 21, 26, 27 e 79. Registradas
   como `rounding_warning` (§3): permanecem visíveis, nenhum valor foi ajustado.
   Nenhum valor do banco foi alterado — a diferença é da própria fonte.
2. **Diferença entre soma das linhas e valor pago — 4 notas com apoio da fonte.**
   Nas notas de Cia Brasileira de Distribuição (2025-09-18), Seara (2025-11-05),
   Sendas (2025-10-19) e Atacadao (2026-06-01) a soma das linhas excede o valor
   pago em R$ 8,00, R$ 4,00, R$ 7,38 e R$ 1,00 — exatamente o `discount`
   declarado na fonte, e a relação `total_bruto − desconto = valor_pago` fecha em
   4 de 4. Classificadas como desconto **com apoio da fonte**, conforme §2.
3. **Nome de loja (`store_name`) — 11 notas.** O banco grava o nome canônico de
   exibição do loader (`STORE_MAP`, versionado em `scripts/load_receipts.py`),
   que difere textualmente do `issuer_name` impresso na fonte
   (ex.: `SONDA SUPERMERCADOS EXP.E IMP.` → `Sonda`). A identidade é o `cnpj`,
   que casa em **15 de 15**. É uma transformação **documentada**, não silenciosa;
   marcada no artefato com `basis = display_name`.

## 9. Divergências não classificadas e lacunas estruturais

Nada abaixo é divergência de carga: são campos que a fonte declara e o schema não
modela, ou que o loader deriva. Ficam registrados para não serem confundidos com
perda de dado. Nenhum valor foi recalculado para "fechar" diferença.

- **Conceitos sem coluna no banco**: `total_bruto` (declarado em 4 de 15),
  `discount_total` (4 de 15), `troco` (4 de 15), `tributos` (7 de 15).
  `purchase_notes` tem apenas `amount_paid`; os demais conceitos do §2 não têm
  coluna. Classificados `mismatch` (banco não declara) quando a fonte os declara.
- **`payment_method`**: existe a coluna, mas o loader não a popula — **NULL em 15
  de 15**. A fonte declara meios de pagamento em 11 notas; classificados `mismatch`
  (banco não declara). Em 4 notas reconstruídas a fonte não declara o conceito.
- **`factor_base`**: a fonte não declara fator de conversão; o loader o deriva da
  unidade (`KG`/`L` → 1000, demais → 1). O valor derivado **confere com o banco em
  573 de 573** linhas, mas, por §4.3, "fator ausente na fonte" é `mismatch`.
- **`discount_line`**: a fonte não declara desconto por linha; a coluna tem
  default `0.00`. Por §4.5, "ausente na fonte, presente no banco" é `mismatch`.
  Nenhuma linha tem desconto por linha não nulo.
- **1 diferença não classificada**: na nota reconstruída Frigo Carrao (2026-04-11),
  a soma das linhas excede o valor pago em **R$ 15,79** e a fonte reconstruída
  **não declara desconto** que a explique. Sem apoio da fonte, permanece
  **não classificada** (§2) e visível no artefato — não foi rotulada como desconto.

## 10. Cobertura, procedência e o limite de `validated`

Todas as 15 notas do banco têm insumo e casaram por chave. Mas a procedência é
**mista**: **11 notas/467 linhas** vêm de fonte **preservada**; **4 notas/106
linhas** vieram de **reconstrução a partir de `precos`** (D2=(c) do TASK-DB-005).

Uma fonte reconstruída de `precos` **não é prova independente** de identidade
contra a carga: ela nasceu do próprio dado que se quer auditar, e o loader a
carregou de volta. Ela pode confirmar **forma e contagem**, não **identidade**.

Por isso, a condição §5.1 ("100% das compras do manifesto têm fonte **preservada**
e legível") **não é satisfeita**: 4 de 15 notas (26,7% das notas, 106 de 573
linhas) não têm fonte preservada. A cobertura de fonte **preservada** segue
**11 de 13** notas com chave. Nenhum julgamento de qualidade dessas 4 notas é
feito aqui — a lacuna de origem foi fechada por decisão (D2=(c)), não por nova
busca, e essa distinção é justamente a que impede `validated`.

## 11. Conclusão

**`partial`.**

- A fidelidade da carga está demonstrada para **todo valor que a fonte declara e
  o schema carrega**: 15 de 15 notas e 573 de 573 linhas, com 0 `mismatch` de
  valor. As únicas diferenças de valor são 4 arredondamentos de R$ 0,01,
  dentro da tolerância e explicitados.
- A conclusão **não** pode ser `validated` porque a condição §5.1 falha: 4 das 15
  notas têm insumo **reconstruído**, não fonte preservada, e não valem como prova
  independente de identidade (aviso de procedência deixado pelo PILOT-B).
- A conclusão **não** é `blocked`: a cobertura é suficiente para interpretar os
  dados (0 linha `missing_source`, 0 divergência de contagem, 0 `mismatch` em
  campo obrigatório de negócio), e todas as divergências remanescentes estão
  explicadas — são lacunas de modelagem do schema, não perda de dado.

### Checklist dos critérios de aceite

- [x] Todas as consultas em `READ ONLY`, com o modo verificado na primeira.
- [x] Nenhuma linha alterada; contagens de compras e linhas iguais antes e depois
      (15/573), e `sum(line_total)` igual (6275.60).
- [x] Cobertura parcial **não** recebeu conclusão `validated` (ficou `partial`).
- [x] `python3 scripts/guard_dados_sensiveis.py` passa (ver seção 12).
- [x] 0 diferença descartada: os 4 arredondamentos de R$ 0,01 permanecem visíveis.
- [x] Diferença soma das linhas × valor pago só foi rotulada como desconto com
      apoio da fonte; a que não tem apoio (Frigo Carrao, R$ 15,79) ficou
      não classificada.
- [x] Nenhum valor de origem ajustado; nenhuma conversão aplicada na conciliação.

## 12. Guard de dados sensíveis

```
python3 scripts/guard_dados_sensiveis.py
guard: OK -- <N> arquivo(s) verificado(s), nenhum dado pessoal
```

O relatório não contém chave de acesso (nenhuma sequência de 44 dígitos), CPF,
URL de consulta nem segredo. No artefato privado as referências de origem também
estão mascaradas (`basis` + `sha256` truncado), não em claro.

## 13. Artefatos

Área privada `/home/jonask/.local/share/home_shopper/private/receipt-audit/`:

| Artefato | Conteúdo |
|---|---|
| `reconciliation.json` | comparação por compra e por posição de linha: classificações, origem de cada campo, valores em string decimal |
| `pilot_d/db/<base>/*.csv` | export somente-leitura das tabelas confrontadas (entrada do motor) |
| `pilot_d/reconcile.py`, `pilot_d/summarize.py` | motor de conciliação e resumo sanitizado |
| `pilot_d/reconciliation_precos.json` | contraprova contra `precos` |
| `checkpoints/PILOT-D.json` | checkpoint: consultas, resultados agregados e lacunas |

## 14. Fora de escopo / pendências registradas

- DML, DDL, loader, correções da carga, migrations, ADRs, commit, push, deploy.
- As decisões abertas do §6 do PILOT-C seguem abertas e não foram resolvidas
  aqui — em particular a #2 (diferença de contagem `precos` × inventário) está
  agora explicada por procedência: 467 preservadas + 106 reconstruídas = 573.
- A diferença não classificada de R$ 15,79 (Frigo Carrao, reconstruída) fica
  registrada para tratamento futuro; não foi corrigida nem reclassificada.
- `preco-pg` permanece como rede de segurança; não foi alterado nem apagado.

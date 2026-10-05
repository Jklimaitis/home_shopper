# Inventário de fontes privadas — PILOT-B

**Data**: 2026-10-02 (revisado em 2026-10-05; lacuna de fonte fechada na rodada 4)
**Executor**: knuckles
**Área privada**: `/home/jonask/.local/share/home_shopper/private/receipt-audit/`

## Revisão de 2026-10-02 e correção aplicada

A primeira entrega foi reprovada na revisão do Robotinik por três defeitos, todos
corrigidos aqui e reconferidos por leitura direta dos arquivos:

1. **Contagem de linhas.** A prosa dizia 473; a soma correta é **467**. O número errado
   aparecia só em texto escrito à mão, enquanto a tabela por nota já somava 467. Uma
   das onze notas (6 linhas) estava contada duas vezes na prosa. Reproduzir com:

   ```bash
   python3 - <<'PY'
   import json, pathlib
   total = 0
   for p in sorted(pathlib.Path('/home/jonask/.local/share/home_shopper/private/receipt-audit/sources').glob('*.json')):
       d = json.loads(p.read_text())
       for r in (d if isinstance(d, list) else [d]):
           total += len(r.get('items') or [])
   print(total)  # 467
   PY
   ```

2. **`source_group`.** Os sete arquivos estavam marcados como `loader`, sem evidência. A
   lista `RECEIPTS` do loader não tem nenhum nome de arquivo em comum com os arquivos
   preservados, e `source: "QRCODE"` registra o método de extração, não o grupo de
   seleção. Todos passaram para `unclassified`, com a justificativa registrada no
   manifesto.

3. **Cobertura parcial (estado de 2026-10-02, resolvido na rodada 4).** O banco tem 13
   notas com chave de acesso; as fontes preservadas cobriam 11. As duas ausentes eram
   entradas do próprio loader e ficaram registradas como lacuna nomeada no manifesto.
   Pelo contrato do piloto, cobertura parcial gerou **bloqueio** e manteve a conciliação
   (PILOT-D) fechada: este relatório não foi concluído como se o inventário estivesse
   completo. A lacuna foi fechada por reconstrução autorizada — ver "Cobertura de fontes"
   e "Nota do TASK-DB-005", no fim deste documento.

**Lacuna de origem (2026-10-02, resolvida na rodada 4).** A busca exigida pelo card
apontava para `home_shopper_private_receipt_probe/`, caminho que não existe onde foi
indicado. O que foi preservado veio do cache de extração por QR code, que não é a mesma
coisa que os insumos do loader. As duas notas sem fonte (2026-04-11 e 2026-06-18)
ficaram sem origem localizada — localizá-las exigiria ampliar o escopo de busca, não
autorizado neste piloto. A decisão do Jonas no TASK-DB-005 (D2=(c)) fechou essa lacuna
**por reconstrução** a partir de `precos`, não por nova busca; ver a seção de cobertura.

## Correção da rodada 3 (2026-10-05)

Três pontos, todos conferidos por código nesta data:

1. **Contagem dos campos ausentes.** A tabela de lacunas dizia `reported_total` 6,
   `discount` 6, `change` 7, `total_taxes` 6. A contagem por registro é **7, 7, 7 e 4**.
   O número antigo não vinha de leitura por código como os demais. Recalculado com
   `pilot_b_inventory.py` (caminho na seção de comandos); a definição usada está na
   própria seção de lacunas.
2. **Origem do script de contagem.** O comando registrado apontava para o scratch do
   perfil, que é volátil — o arquivo já havia sido removido na poda. O script foi
   reescrito e passou a ficar na área privada, que é a área durável do piloto.
3. **Rotulagem do emissor.** A tabela por emissor agrupava duas grafias de `issuer_name`
   sem avisar. Agora há nota explícita; nenhum valor de origem foi normalizado.

A rodada 3 não altera nenhuma contagem de notas ou linhas: 7 arquivos, 11 notas, 467
linhas, com hashes conferidos nos dois lados.

## Resumo

Inventário das fontes **preservadas** (cópia de arquivo de origem localizado):

- **7 arquivos** localizados no cache do Hermes (workspace `20260930_221642_89800c`)
- **11 notas distintas** por identidade conferida (access_key)
- **467 linhas** de itens no total
- **0 arquivos ilegíveis**
- **0 notas sem access_key**

Insumos **reconstruídos** de `precos` (TASK-DB-005, D2=(c)): **4 arquivos, 4 notas,
106 linhas**.

Total de insumos: **11 arquivos, 15 notas, 573 linhas** (13 notas com chave + 2 sem
chave), com procedência mista.

## Origem dos arquivos

Todos os arquivos **preservados** foram encontrados em:

```
/mnt/c/Users/Jonas/AppData/Local/hermes/cache/browser-use/workspace/20260930_221642_89800c/
```

Este é um cache de extração do Hermes no Windows, localizado por busca no sistema. Não há evidência de que seja o diretório `home_shopper_private_receipt_probe/` mencionado no card, nem de que estes arquivos tenham sido produzidos pelo `populate_db.py`: a lista `RECEIPTS` do loader não tem nenhum nome de arquivo em comum com os sete preservados. Os registros trazem `source: "QRCODE"`, que identifica o método de extração, não o processo nem o grupo de seleção. O vínculo com o lote carregado no banco é a `access_key`, verificado nota a nota.

## Cobertura por nota (fontes preservadas)

| # | Arquivo | Emissor | Número | Série | Data | Linhas | Total |
|---|---------|---------|--------|-------|------|--------|-------|
| 1 | cia_brasileira.json | CIA BRASILEIRA DE DISTRIBUICAO | 143973 | 116 | 18/09/2025 | 21 | 230.23 |
| 2 | decoded.json | SACOLAO VILA CARRAO LTDA | 44700 | 2 | 26/12/2025 | 17 | 169.60 |
| 3 | receipt_4.json | SACOLAO VILA CARRAO LTDA | 37971 | 2 | 07/11/2025 | 54 | 449.08 |
| 4 | receipt_5.json | SEARA ALIMENTOS LTDA | 40798 | 13 | 05/11/2025 | 13 | 311.70 |
| 5 | receipts_2_3.json | SACOLAO VILA CARRAO LTDA | 46419 | 3 | 08/12/2025 | 58 | 520.53 |
| 6 | receipts_2_3.json | SACOLAO VILA CARRAO LTDA | 39333 | 2 | 16/11/2025 | 28 | 238.86 |
| 7 | sendas.json | SENDAS DISTRIBUIDORA S/A | 14160 | 18 | 19/10/2025 | 88 | 1095.88 |
| 8 | nfs_decoded.json | SONDA SUPERMERCADOS EXP.E IMP. | 46496 | 207 | 10/05/2026 | 56 | 711.46 |
| 9 | nfs_decoded.json | SACOLAO VILA CARRAO LTDA | 90723 | 6 | 01/06/2026 | 48 | 446.23 |
| 10 | nfs_decoded.json | SACOLAO VILA CARRAO LTDA | 87951 | 5 | 10/06/2026 | 78 | 700.27 |
| 11 | nfs_decoded.json | CIA BRAS. DE DISTRIBUICAO | 211342 | 102 | 01/06/2026 | 6 | 40.56 |

O campo `Total` é `amount_payable` da nota. `amount_paid` tem o mesmo valor em todos os
11 registros.

## Cobertura por emissor (fontes preservadas)

| Emissor | Notas | Linhas |
|---------|-------|--------|
| SACOLAO VILA CARRAO LTDA | 6 | 283 |
| CIA BRASILEIRA DE DISTRIBUICAO | 2 | 27 |
| SENDAS DISTRIBUIDORA S/A | 1 | 88 |
| SEARA ALIMENTOS LTDA | 1 | 13 |
| SONDA SUPERMERCADOS EXP.E IMP. | 1 | 56 |

**Nota**: a linha `CIA BRASILEIRA DE DISTRIBUICAO` agrupa duas grafias de `issuer_name`
presentes nas fontes — `CIA BRASILEIRA DE DISTRIBUICAO` (nota 143973) e
`CIA BRAS. DE DISTRIBUICAO` (nota 211342). O agrupamento é apenas de apresentação; os
valores de origem não foram normalizados.

## Cobertura por grupo de seleção (fontes preservadas)

| Grupo | Arquivos | Notas | Linhas |
|-------|----------|-------|--------|
| unclassified | 7 | 11 | 467 |
| briefing | 0 | 0 | 0 |
| loader | 0 | 0 | 0 |

Nenhum arquivo pôde ser atribuído a `briefing` ou `loader` com evidência. A justificativa
de cada atribuição está em `source_group_evidence`, por arquivo, no manifesto. Os 4
arquivos reconstruídos também ficam em `unclassified`, com a mesma justificativa — não são
insumo de briefing nem arquivo da lista `RECEIPTS` do loader.

## Campos disponíveis

Conferido registro a registro em 2026-10-05. Todos os 11 registros preservados possuem:

- `issuer_name`, `issuer_cnpj`
- `items` (lista de itens)
- `items_count`, `expected_count`
- `amount_payable`, `amount_paid`
- `payment` (lista de métodos)
- `note_number`, `note_series`
- `emission`
- `authorization_protocol`
- `access_key`
- `receipt_label`
- `source`, `source_url`

Campos em itens (todos os 467 itens, sem exceção):

- `line_no`, `description_raw`, `observed_code`
- `quantity`, `sale_unit`, `unit_price`, `line_total`

Os 4 registros reconstruídos têm um subconjunto desse esquema (o que o loader lê):
`access_key` (2 de 4; 2 sem chave), `issuer_cnpj`, `issuer_name`, `receipt_label`,
`purchase_date`, `amount_paid` e `items[]` com `line_no`, `description_raw`, `sale_unit`,
`quantity`, `unit_price`, `line_total`. Não trazem `payment`, `note_number`, `note_series`,
`authorization_protocol`, `source`, `source_url`, `observed_code`, `items_count` nem
`expected_count`.

## Campos ausentes (lacunas)

Definição usada: **campo não informado** é o campo presente no registro com valor
`null`. Nenhum dos 11 registros preservados omite a chave do campo; a ausência é sempre
de valor. Contagem recalculada por código em 2026-10-05 com `pilot_b_inventory.py`:

| Campo | Registros sem valor (de 11 preservados) | Observação |
|-------|--------------------|------------|
| `reported_total` | 7 de 11 | valor `null` em 7 registros |
| `discount` | 7 de 11 | valor `null` em 7 registros |
| `change` | 7 de 11 | valor `null` em 7 registros |
| `total_taxes` | 4 de 11 | valor `null` em 4 registros |

Nos 4 registros reconstruídos, os quatro campos acima estão ausentes em **4 de 4** (o
esquema reconstruído não os carrega). Total no conjunto de 15 notas: `reported_total` 11
de 15, `discount` 11 de 15, `change` 11 de 15, `total_taxes` 8 de 15.

**Nota**: as lacunas são por registro, não por arquivo. Em arquivos com várias notas
(`receipts_2_3` com 2, `nfs_decoded` com 4), o campo `missing_fields` do manifesto lista
a **união** das ausências do arquivo; a contagem por nota é a desta tabela.

## Formatos encontrados

- **Container de nota única**: 5 arquivos preservados (cia_brasileira, decoded, receipt_4, receipt_5, sendas)
- **Container de múltiplas notas**: 2 arquivos preservados (receipts_2_3 com 2 notas, nfs_decoded com 4 notas)
- **Formato `items`**: todos os 11 registros preservados e todos os 4 reconstruídos usam `items` (lista de objetos)
- **Formato `lines`**: não encontrado em nenhuma fonte

## Comandos de verificação

```bash
# Notas, linhas, hashes, campos ausentes e cruzamento preservado x reconstruido
python3 /home/jonask/.local/share/home_shopper/private/receipt-audit/pilot_b_inventory.py

# Verificação de hashes das fontes preservadas
sha256sum /home/jonask/.local/share/home_shopper/private/receipt-audit/sources/*.json

# Guard de dados sensíveis
python3 scripts/guard_dados_sensiveis.py
```

O script da primeira linha imprime a tabela por conjunto, os totais, a contagem dos campos
ausentes, a sobreposição entre preservados e reconstruídos e compara com o manifesto
(falha com saída diferente de zero se houver divergência).

## Integridade

Todos os 7 arquivos **preservados** foram copiados com sucesso para:

```
/home/jonask/.local/share/home_shopper/private/receipt-audit/sources/
```

Os hashes SHA-256 da origem e da cópia coincidem para todos os arquivos, e conferem com
os do manifesto. Os originais foram preservados no cache do Hermes.

Para os 4 arquivos **reconstruídos** (`sources/recovered/`) não existe arquivo de origem a
comparar: o `sha256` registrado no manifesto é o do artefato gerado. A integridade deles é
conferida por ausência de sobreposição com o conjunto preservado (0 chave, 0 par
cnpj+data) e pelas contagens (4 arquivos / 4 notas / 106 linhas), calculadas por código.

## Cobertura de fontes (rodada 4, 2026-10-05)

O inventário de **fontes preservadas** — arquivos de origem localizados e copiados — cobre
7 arquivos, 11 notas e 467 linhas (tabelas acima). A busca por arquivos com `access_key`
em todo o cache do Hermes no Windows retorna exatamente estes 7 (mais dois falsos
positivos de biblioteca):

```bash
grep -rl --include="*.json" "access_key" /mnt/c/Users/Jonas/AppData/Local/hermes/cache/
```

Os insumos do loader antigo (`frigo_carrao_1.json`, `sacolao_2025_37971.json`,
`sacolao_7.json`) não existem em nenhum caminho do escopo autorizado de busca. A cobertura
parcial, conforme o contrato, gerou **bloqueio**.

**Fechamento da lacuna por decisão.** A decisão do Jonas no TASK-DB-005 (D2=(c),
2026-10-05) fechou a lacuna **por reconstrução**, não por nova busca:
`scripts/recover_missing_inputs.py` gerou as 4 notas faltantes a partir de `precos` em
`.../sources/recovered/` (0600). Os 4 arquivos reconstruídos são insumos de procedência
indireta, não fontes preservadas:

| Arquivo reconstruído | Nota | Linhas |
|---|---|---|
| recovered_2026_01_11_sonda.json | Sonda, 2026-01-11 (sem chave) | 18 |
| recovered_2026_04_11_frigo_carrao.json | Frigo Carrao, 2026-04-11 (chave mascarada 352604…0010) | 6 |
| recovered_2026_06_18_sacolao_vila_carrao.json | Sacolao Vila Carrao, 2026-06-18 (chave mascarada 352606…2443) | 37 |
| recovered_2026_09_25_sacolao_vila_carrao.json | Sacolao Vila Carrao, 2026-09-25 (sem chave) | 45 |

Conferido por código (`pilot_b_inventory.py`): 0 sobreposição de chave ou de par (cnpj+data)
entre preservados e reconstruídos; 11 + 4 = **15 notas**; 467 + 106 = **573 linhas**; 13
chaves distintas e 2 notas sem chave. As 4 reconstruídas usam o formato `items` e o mesmo
esquema de campos que o loader versionado lê.

**Estado da cobertura.** Completa no nível de insumo (nenhuma nota sem insumo), com
procedência mista: 11 notas preservadas + 4 reconstruídas. A cobertura de fonte
**preservada** continua 11 de 13 notas com chave. A distinção importa para a conciliação
(PILOT-D): as 4 reconstruídas vieram do próprio `precos` e não são prova independente de
identidade contra a carga — a conciliação não pode concluir `validated` apenas com base
nelas.

## Próximos passos

1. PILOT-C (tails): definir critérios de conciliação — concluído e aceito.
2. PILOT-B (knuckles): lacuna de fonte fechada por reconstrução autorizada (TASK-DB-005,
   D2=(c)). Inventário entregue para revisão do Robotinik. Nada nele força o manifesto a
   conter 15 notas: as 11 preservadas seguem como estão, e as 4 reconstruídas entram em
   conjunto próprio, com procedência separada.
3. PILOT-D (knuckles): conciliar as 15 notas (11 preservadas + 4 reconstruídas) contra a
   base canônica `home_shopper-db`, registrando que as 4 reconstruídas não são prova
   independente de identidade contra a carga.

## Nota do TASK-DB-005 (2026-10-05) — a lacuna de fonte foi resolvida por decisão

Este inventário continua válido **como inventário das fontes preservadas**: 7 arquivos,
11 notas, 467 linhas, `unclassified`, cobertura de fonte preservada parcial. Nada aqui foi
reescrito.

O que mudou é a decisão do Jonas no card `TASK-DB-005`
([`docs/decisions/2026-10-05-canonical-database.md`](../decisions/2026-10-05-canonical-database.md)):
D1 = (A) `home_shopper-db` é canônico e **D2 = (c)** — em vez de ampliar o escopo de busca
(que este piloto não autoriza), as 4 notas sem fonte foram **reconstruídas a partir de
`precos`** com `scripts/recover_missing_inputs.py`, em
`.../private/receipt-audit/sources/recovered/` (0600).

Distinção de procedência que importa para a conciliação (PILOT-D):

| Fonte | Notas | Linhas | Procedência |
|---|---|---|---|
| preservada (este inventário) | 11 | 467 | arquivo de origem no cache do Hermes |
| reconstruída de `precos` | 4 | 106 | banco ad-hoc `precos` (não é o insumo original) |
| total que o loader carrega | **15** | **573** | — |

Ou seja: a **cobertura de fonte preservada não subiu** (segue 11/13 notas com chave); o que
existe agora é o conjunto completo de insumos, com 4 deles de procedência indireta. A
base canônica `home_shopper-db` foi carregada e confere com `precos` por hash de conteúdo
(ver §1.2 da decisão).

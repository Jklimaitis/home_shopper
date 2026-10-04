# Inventário de fontes privadas — PILOT-B

**Data**: 2026-10-02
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

3. **Cobertura parcial não foi bloqueada.** O banco tem 13 notas com chave de acesso; as
   fontes preservadas cobrem 11. As duas ausentes são entradas do próprio loader e
   estão registradas como lacuna nomeada no manifesto e na seção de cobertura abaixo.

**Lacuna que permanece aberta.** A busca exigida pelo card apontava para
`home_shopper_private_receipt_probe/`, caminho que não existe onde foi indicado. O que
foi preservado veio do cache de extração por QR code, que não é a mesma coisa que os
insumos do loader. As duas notas sem fonte (2026-04-11 e 2026-06-18) continuam sem
origem localizada. Localizá-las exige ampliar o escopo de busca, o que não está
autorizado neste piloto.

## Resumo

- **7 arquivos** localizados no cache do Hermes (workspace `20260930_221642_89800c`)
- **11 notas distintas** por identidade conferida (access_key)
- **467 linhas** de itens no total
- **0 arquivos ilegíveis**
- **0 notas sem access_key**

## Origem dos arquivos

Todos os arquivos foram encontrados em:

```
/mnt/c/Users/Jonas/AppData/Local/hermes/cache/browser-use/workspace/20260930_221642_89800c/
```

Este é um cache de extração do Hermes no Windows, localizado por busca no sistema. Não há evidência de que seja o diretório `home_shopper_private_receipt_probe/` mencionado no card, nem de que estes arquivos tenham sido producedos pelo `populate_db.py`: a lista `RECEIPTS` do loader não tem nenhum nome de arquivo em comum com os sete preservados. Os registros trazem `source: "QRCODE"`, que identifica o método de extração, não o processo nem o grupo de seleção. O vínculo com o lote carregado no banco é a `access_key`, verificado nota a nota.

## Cobertura por nota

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

## Cobertura por emissor

| Emissor | Notas | Linhas |
|---------|-------|--------|
| SACOLAO VILA CARRAO LTDA | 6 | 283 |
| CIA BRASILEIRA DE DISTRIBUICAO | 2 | 27 |
| SENDAS DISTRIBUIDORA S/A | 1 | 88 |
| SEARA ALIMENTOS LTDA | 1 | 13 |
| SONDA SUPERMERCADOS EXP.E IMP. | 1 | 56 |

## Cobertura por grupo de seleção

| Grupo | Arquivos | Notas | Linhas |
|-------|----------|-------|--------|
| unclassified | 7 | 11 | 467 |
| briefing | 0 | 0 | 0 |
| loader | 0 | 0 | 0 |

## Campos disponíveis

Todos os 11 registros possuem:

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

Campos em itens (todos os 467 itens):

- `line_no`, `description_raw`, `observed_code`
- `quantity`, `sale_unit`, `unit_price`, `line_total`

## Campos ausentes (lacunas)

| Campo | Registros sem o campo | Observação |
|-------|---------------------|------------|
| `reported_total` | 6 de 11 | Não informado em alguns recibos |
| `discount` | 6 de 11 | Não informado em alguns recibos |
| `change` | 7 de 11 | Não informado em alguns recibos |
| `total_taxes` | 6 de 11 | Não informado em alguns recibos |

**Nota**: Os campos acima estão ausentes apenas em alguns registros. Nenhum registro está completo de todos os campos financeiros. As lacunas são por registro, não por arquivo.

## Formatos encontrados

- **Container de nota única**: 5 arquivos (cia_brasileira, decoded, receipt_4, receipt_5, sendas)
- **Container de múltiplas notas**: 2 arquivos (receipts_2_3 com 2 notas, nfs_decoded com 4 notas)
- **Formato `items`**: todos os 11 registros usam `items` (lista de objetos)
- **Formato `lines`**: não encontrado em nenhum arquivo

## Comandos de verificação

```bash
# Contagem de notas e linhas
python3 /home/jonask/.hermes/profiles/knuckles/cache/scratch/pilot_b_inventory.py

# Verificação de hashes
sha256sum /home/jonask/.local/share/home_shopper/private/receipt-audit/sources/*.json

# Guard de dados sensíveis
python3 scripts/guard_dados_sensiveis.py
```

## Integridade

Todos os 7 arquivos foram copiados com sucesso para:

```
/home/jonask/.local/share/home_shopper/private/receipt-audit/sources/
```

Os hashes SHA-256 da origem e da cópia coincidem para todos os arquivos. Os originais foram preservados no cache do Hermes.

## Cobertura parcial

Este inventário cobre **apenas** os arquivos já existentes no cache do Hermes. Não houve busca em:

- Downloads
- Google Drive
- Portal fiscal
- Outros diretórios do Windows

A cobertura é **parcial** por definição. O inventário não pretende ser exaustivo, mas sim documentar o que está disponível para a conciliação (PILOT-D).

## Próximos passos

1. PILOT-C (tails): definir critérios de conciliação
2. PILOT-D (knuckles): conciliar fontes com carga existente (após PILOT-B e PILOT-C)

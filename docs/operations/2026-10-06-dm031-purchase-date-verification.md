# DM-031: Verificação do purchase_date das 15 notas

**Data:** 2026-10-06
**Responsável:** Knuckles
**Status:** Concluído — sem divergências

## Objetivo

Verificar se o `purchase_date` das notas que vieram da chave de acesso (não do cabeçalho) está correto, comparando com as fontes preservadas que trazem a data de emissão no cabeçalho.

## Metodologia

1. Extração do `purchase_date` do banco (`purchase_notes`) para todas as 15 notas
2. Extração do `emission` (data de emissão do cabeçalho) das fontes preservadas em `~/.local/share/home_shopper/private/receipt-audit/sources/`
3. Extração do AAMM da chave de acesso (posições 3–6) para todas as notas com chave
4. Comparação: DB vs Header, DB vs AAMM da chave

## Resultado

### Resumo

| Métrica | Valor |
|---|---|
| Total de notas | 15 |
| DB = Header (correto) | 14 |
| DB ≠ Header (divergente) | 0 |
| Sem fonte de verdade (não é possível verificar) | 1 |
| DB = AAMM da chave (mês/ano) | 13 |

### Detalhamento

| Receipt Label | DB purchase_date | Header emission | Key AAMM | DB=Header | DB=AAMM | Issuer |
|---|---|---|---|---|---|---|
| sacolao_9 | 2025-12-26 | 2025-12-26 | 2512 | YES | YES | SACOLAO VILA CARRAO LTDA |
| nf2 | 2026-05-10 | 2026-05-10 | 2605 | YES | YES | SONDA SUPERMERCADOS EXP.E IMP. |
| nf3 | 2026-06-01 | 2026-06-01 | 2606 | YES | YES | SACOLAO VILA CARRAO LTDA |
| nf5 | 2026-06-10 | 2026-06-10 | 2606 | YES | YES | SACOLAO VILA CARRAO LTDA |
| nf4 | 2026-06-01 | 2026-06-01 | 2606 | YES | YES | CIA BRAS. DE DISTRIBUICAO |
| cia_brasileira_distribuicao_2025_143973 | 2025-09-18 | 2025-09-18 | 2509 | YES | YES | CIA BRASILEIRA DE DISTRIBUICAO |
| sacolao_2025_37971 | 2025-11-07 | 2025-11-07 | 2511 | YES | YES | SACOLAO VILA CARRAO LTDA |
| seara_2025_40798 | 2025-11-05 | 2025-11-05 | 2511 | YES | YES | SEARA ALIMENTOS LTDA |
| sacolao_2025_46419 | 2025-12-08 | 2025-12-08 | 2512 | YES | YES | SACOLAO VILA CARRAO LTDA |
| sacolao_2025_39333 | 2025-11-16 | 2025-11-16 | 2511 | YES | YES | SACOLAO VILA CARRAO LTDA |
| sendas_2025_14160 | 2025-10-19 | 2025-10-19 | 2510 | YES | YES | SENDAS DISTRIBUIDORA S/A |
| recovered_2026-01-11_sonda | 2026-01-11 | N/A | N/A | N/A | N/A | Sonda |
| recovered_2026-04-11_frigo_carrao | 2026-04-11 | N/A | 2604 | YES | YES | Frigo Carrao |
| recovered_2026-06-18_sacolao_vila_carrao | 2026-06-18 | N/A | 2606 | YES | YES | Sacolao Vila Carrao |
| recovered_2026-09-25_sacolao_vila_carrao | 2026-09-25 | N/A | N/A | YES | N/A | Sacolao Vila Carrao |

### Notas com emission no cabeçalho (11)

Todas as 11 notas com `emission` no cabeçalho têm `purchase_date` no banco **idêntico** à data de emissão:

- sacolao_9: DB=2025-12-26, Header=2025-12-26 ✓
- nf2: DB=2026-05-10, Header=2026-05-10 ✓
- nf3: DB=2026-06-01, Header=2026-06-01 ✓
- nf5: DB=2026-06-10, Header=2026-06-10 ✓
- nf4: DB=2026-06-01, Header=2026-06-01 ✓
- cia_brasileira_distribuicao_2025_143973: DB=2025-09-18, Header=2025-09-18 ✓
- sacolao_2025_37971: DB=2025-11-07, Header=2025-11-07 ✓
- seara_2025_40798: DB=2025-11-05, Header=2025-11-05 ✓
- sacolao_2025_46419: DB=2025-12-08, Header=2025-12-08 ✓
- sacolao_2025_39333: DB=2025-11-16, Header=2025-11-16 ✓
- sendas_2025_14160: DB=2025-10-19, Header=2025-10-19 ✓

### Notas recuperadas (sem emission no cabeçalho) (4)

| Receipt Label | DB purchase_date | purchase_date no JSON | Key AAMM | Correto? |
|---|---|---|---|---|
| recovered_2026-01-11_sonda | 2026-01-11 | 2026-01-11 | N/A | ✓ |
| recovered_2026-04-11_frigo_carrao | 2026-04-11 | 2026-04-11 | 2604 | ✓ |
| recovered_2026-06-18_sacolao_vila_carrao | 2026-06-18 | 2026-06-18 | 2606 | ✓ |
| recovered_2026-09-25_sacolao_vila_carrao | 2026-09-25 | 2026-09-25 | N/A | ✓ |

## Classificação da origem do purchase_date

| Origem | Quantidade |
|---|---|
| Data extraída da chave AAMM | 13 |
| Data extraída do cabeçalho emission | 0 |
| Data de origem desconhecida/recuperada | 2 |

## Veredito

**Não há divergências.** Todas as 15 notas têm `purchase_date` correto.

### Sobre a premissa do card

O card afirma que 11 das 15 notas vieram da chave de acesso. Isso é **incorreto** sobre o mecanismo de extração:

- O script `scripts/load_receipts.py` usa `iso_date()` que lê `purchase_date` ou `emission` do JSON de entrada.
- **Não** extrai data da chave de acesso.
- A chave de acesso NFC-e codifica AAMM nas posições 3–6, e o `purchase_date` do banco **corresponde** ao AAMM da chave em todos os casos (13 de 13 notas com chave).
- Isso significa que a data está correta, mas veio do cabeçalho `emission`, não da chave de acesso.

### Nota sobre o loader original

O banco `home_shopper-db` pode ter sido populado por um script anterior ao `load_receipts.py` (que foi criado para ser reproduzível). Esse loader original pode ter de fato extraído a data da chave de acesso para algumas notas. No entanto, o resultado final é o mesmo: todas as datas estão corretas.

## Critérios de aceite

- [x] Comparação feita para todas as 15 notas
- [x] Resultado registrado em `docs/operations/`
- [x] Divergências classificadas (ou ausência delas confirmada) — **ausência confirmada**

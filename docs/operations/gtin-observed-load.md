# Carga do GTIN observado — `presentation_identifiers` (TASK-DM-011)

**Data**: 2026-10-05 (-03)
**Executor**: knuckles
**Card**: `t_71b8fe5c` (TASK-DM-011)
**Decisão base**: **J2** — `presentation_identifiers` guarda N GTINs por apresentação
e `products.ean` foi removido
(`docs/decisions/2026-10-05-apresentacoes-forma-mapeamento-gtin.md`)
**Conclusão**: **`done`** — **129 GTIN válidos** carregados; **265 códigos rejeitados**,
com motivo contado; **0 conflito** de associação; guard e smoke test passando.

Este relatório contém metodologia, contagens e identificadores **não pessoais**
(GTIN é código de barras de produto, dado público). Nenhuma chave de acesso,
CPF, valor de compra ou segredo.

---

## 1. Objetivo

Dar **caminho de carga** ao `observed_code` das fontes preservadas, hoje sem destino:
a tabela `presentation_identifiers` existia e estava **vazia**. O caminho aprovado de
enriquecimento pelo Open Food Facts é chaveado por GTIN — sem essa carga a decisão J2
não tem onde gravar. Este card **não** consulta o Open Food Facts; ele só valida o que
a nota **declara** e grava o que é GTIN de verdade.

## 2. Regra de aceitação (duas travas independentes)

Um `observed_code` só entra em `presentation_identifiers` se passar nas **três**
condições:

1. **Formato** — `^[0-9]{8,14}$` (o CHECK que o DDL aprova). Abaixo de 8 dígitos é
   fragmento de leitura; nunca é completado.
2. **Comprimento de GTIN** — `8`, `12`, `13` ou `14`. Um código de `9`/`10`/`11`
   dígitos **não é GTIN**, quaisquer que sejam os dígitos.
3. **Dígito verificador** — o mod-10 GS1 confere. O DV é **conferido, nunca
   inferido**: DV errado é leitura ruim, não valor a consertar.

Nada é preenchido, completado ou adivinhado. O código bruto que falha permanece
apenas na fonte privada, para auditoria.

## 3. Números medidos sobre a fonte

Fonte: `/home/jonask/.local/share/home_shopper/private/receipt-audit/sources`
(11 arquivos; 4 deles **reconstruídos**, sem `observed_code`).

| Medida | Valor |
|---|---:|
| Linhas com `observed_code` | **467** |
| Valores distintos | **329** |
| Comprimentos presentes (linhas) | 1–7, 11, 12, 13 dígitos |
| Comprimentos presentes (valores distintos) | 1–7, 11, 12, 13 dígitos |

Distribuição por comprimento:

| Comprimento | Linhas | Valores distintos |
|---:|---:|---:|
| 1–7 dígitos | 223 | 158 |
| 11 dígitos | 42 | 42 |
| 12 dígitos | 8 | 5 |
| 13 dígitos | 194 | 124 |

Todos os 467 valores são **numéricos** (nenhum caractere não-dígito).

## 4. Resultado — aceitos e rejeitados por motivo

| Resultado | Linhas | Distintos |
|---|---:|---:|
| **Aceitos** (formato + comprimento + DV) | **202** | **129** |
| Rejeitado — `short_or_malformed` (1–7 dígitos: ruído) | 223 | 158 |
| Rejeitado — `invalid_length` (11 dígitos: não é GTIN) | 42 | 42 |
| Rejeitado — `check_digit` (DV mod-10 falha) | 0 | 0 |
| **Total** | **467** | **329** |

Aceitos por comprimento: 13 dígitos = 194 linhas / 124 distintos; 12 dígitos = 8
linhas / 5 distintos.

**Duplicidade:** os 202 aceitos correspondem a **129 GTIN distintos** — a diferença de
**73** é o mesmo GTIN repetido em linhas de notas diferentes (43 GTIN aparecem em mais
de uma linha). Cada GTIN vira **uma** linha na tabela
(`uk_presentation_identifiers_gtin`); as 73 repetições são colapsadas e contadas.

**Associação:** todo GTIN aceito veio de uma única emissora — CNPJ
**43.041.337/0001-50** (SACOLAO VILA CARRAO), nas notas `sacolao_9`,
`sacolao_2025_37971`, `sacolao_2025_46419`, `sacolao_2025_39333`, `nf3` e `nf5`. Os
demais emissores usam código interno de loja, não código de barras. **0 conflito**: em
nenhum caso um mesmo GTIN aponta para duas formas comerciais — o que
`uk_presentation_identifiers_gtin` recusaria.

### O teto de 43,3% mede presença, não validade — e calhou de bater

O aviso do card era que só ~171 valores tinham comprimento plausível e que a base real
de enriquecimento ficaria "bem abaixo" do teto de 43,3% (202/467). Medido: **202/467 =
43,3%** permanecem aceitos, porque **todos** os códigos de comprimento de GTIN (12/13)
também passaram no DV — **0 falha de dígito verificador**. Nenhum código de 11 dígitos
passou (não é comprimento de GTIN) e nenhum fragmento curto foi promovido. Ou seja: o
teto continua sendo 202 linhas, mas agora é **202 linhas válidas**, não apenas
presentes.

## 5. Decisões de carga

- **`reviewed = false` (recomendação b):** **não se aplica** — ver §6.
- **Procedência:** registrada no SQL gerado (comentário por valor: nota de origem e
  linha) e neste relatório; a tabela **não tem** coluna de proveniência (§6).
- **Idempotência:** `ON CONFLICT ON CONSTRAINT uk_presentation_identifiers_gtin DO
  NOTHING`. Reexecutar não duplica.
- **Base já carregada:** a seção de identificadores é emitida **depois** de todas as
  formas existirem e resolve a forma pela **mesma tupla** que a linha usou. Assim a
  mesma carga funciona numa base nova **e** numa base cujas notas já foram importadas
  (onde o insert da nota é pulado). Isso foi testado (§7).
- **Conflito:** um GTIN que apontasse para duas formas **interrompe a geração**
  (`ValueError`), em vez de escolher uma em silêncio. Não ocorre neste lote.

## 6. Lacuna registrada — a tabela não tem coluna de proveniência/revisão

`presentation_identifiers` tem **apenas** `(id, presentation_id, gtin, created_at)`.
Não existe coluna `reviewed` nem `source_ref`. Portanto:

- A recomendação **(b)** ("carregar com `reviewed = false`") **não é expressável**:
  não há coluna. O vínculo é mecânico por construção — nenhuma linha carrega marca de
  revisão humana —, mas isso é ausência, não um campo marcado.
- A "procedência registrada" do escopo foi cumprida no **artefato de carga** (SQL
  gerado) e neste relatório, não **dentro da tabela**.

Se o time quiser procedência/revisão **persistidas na tabela**, é um DDL — decisão do
Jonas, fora do escopo deste card (que proíbe inventar código). **Não foi adicionada
coluna.** Fica como pendência explícita, não silenciosa.

## 7. Provas executadas

**a) Banco de ensaio novo** (container `hs-dm011`, `postgres:16-alpine`): schema
`db/001`–`005` aplicado, loader aplicado. Resultado:
`identifiers = 129`, `distinct = 129`, `presentations = 384`, `products = 384`,
`sources = 393`, `lines = 573`, `notes = 15` — idêntico ao canônico nos agregados.

**b) Conferência campo a campo:** 129 GTIN no banco × 129 GTIN esperados das fontes.
`missing = 0`, `extra = 0`, `product mismatches = 0`, `db gtins failing format/DV = 0`.
Cada GTIN caiu no produto (forma) que a própria linha indica.

**c) Base já carregada, sem identificadores:** identificadores zerados e loader
reexecutado. As 15 notas foram puladas por duplicidade (`skip duplicate note`) e, ainda
assim, **129/129** identificadores voltaram — prova de que a seção não depende do
insert da nota.

**d) Idempotência:** reexecução do loader no canônico → continua **129**, sem
duplicata; `presentations`, `sources`, `line_items` e `purchase_notes` inalterados.

**e) Canônico (`home_shopper-db`), pelo caminho do loader:**

| Medida | Antes | Depois |
|---|---:|---:|
| `presentation_identifiers` | 0 | **129** |
| `presentation_identifiers` distintas | 0 | 129 |
| `presentations` | 384 | 384 |
| `presentation_sources` | 393 | 393 |
| `line_items` | 573 | 573 |
| `purchase_notes` | 15 | 15 |

A carga canônica reemitiu o loader (notas puladas por duplicidade) e inseriu **apenas**
os 129 identificadores. Nenhuma outra contagem mudou.

**f) Testes e guard:**

```
python3 -m unittest discover -s tests -p 'test_*.py'   -> Ran 40 tests  OK
tests/smoke_test.sql (schema novo)                     -> 32 PASS / 0 FAIL
python3 scripts/guard_dados_sensiveis.py               -> OK, nenhum dado pessoal
```

Units novas em `tests/test_load_receipts.py`: aceitação de GTIN-8/12/13, rejeição de
fragmento curto, de comprimento inexistente, de DV errado, seção emitida só com código
válido, proveniência no comentário e recusa de conflito.

**g) Código inferido:** nenhum. Nenhum dígito preenchido, nenhuma re-OCR, nenhum GTIN
completado.

## 8. Arquivos alterados

| Arquivo | Mudança |
|---|---|
| `scripts/load_receipts.py` | validação `classify_observed_code` / `gtin_check_digit_ok`; seção de carga em `presentation_identifiers` após todas as formas; resumo por motivo |
| `tests/test_load_receipts.py` | `TestGtinValidation`, `TestGtinConflict` e asserções da seção de identificadores |
| `docs/operations/gtin-observed-load.md` | este relatório |

## 9. Fora de escopo / pendências

- Consulta ao Open Food Facts — etapa separada (decisão do card).
- Coluna de procedência/revisão em `presentation_identifiers` — DDL, decisão do Jonas
  (§6).
- Os bancos de ensaio (`hs-dm011`, `hs-dm011-smoke`) foram **derrubados** na mesma
  execução. `preco-pg` permanece intacto.

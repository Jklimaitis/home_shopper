---
status: accepted
numero: 6
criado: 2026-09-30
revisado: 2026-12-04
---

# ADR-0006: Ingestão síncrona isolada, idempotência e a fronteira do que é uma compra

Este documento registra a terceira via do pipeline — as outras duas já estão em
[ADR-0002](0002-association-review-and-consolidation.md) (associação e revisão) e
[ADR-0003](0003-units-base-price-and-aggregation.md) (unidades e agregação). Esta é sobre
**como o trabalho entra no sistema e o que significa reprocessar**.

> **Revisão de 2026-12-04 — a decisão 1 mudou, com número.** O rascunho de 2026-09-30 descartava
> o processamento síncrono assumindo **OCR de foto**: uma nota de 56 linhas levaria minutos e o
> trabalho se perderia se a conexão caísse. O produto mudou de entrada em 2026-11-29 (PDF da
> consulta da SEFAZ, com camada de texto) e o `README` desta decisão envelheceu junto. Medido no
> caminho real: **`POST /receipts` com PDF de 175 KB e 32 itens responde em 204 ms de mediana**
> (196–208 ms, 5 amostras; a leitura já roda em **subprocesso isolado**, com timeout e um slot
> único), e a leitura sozinha custa 198–229 ms em notas de 26 a 73 itens. Fila, `202` e polling
> não compram nada para um quinto de segundo. **A decisão 1 passa a ser: ingestão síncrona com
> leitura isolada.** As decisões 2 a 6 continuam valendo como estão.

## Contexto

Uma compra chega de três maneiras, com confiabilidades muito diferentes:

| Origem | Como chega | O que pode dar errado |
|---|---|---|
| `QRCODE` | link da SEFAZ | rede instável, HTML que muda, timeout |
| `SEFAZ` | consulta por chave | chave digitada errada, emitente fora do ar |
| `OCR` | foto do cupom | leitura errada de dígito, item partido em dois |
| `MANUAL` | digitação humana | tudo, mas é lento |
| `IMPORT` | arquivo XML | grande; o caso das 11 notas |

A extração é **demorada e imperfeita**. Uma nota real tem 43 a 59 linhas e nenhuma delas
tinha EAN; 10 a 14 linhas por nota exigem revisão manual. Fazer isso no ciclo da requisição
significa timeout para o usuário e trabalho jogado fora se a requisição morrer no meio.

E há um segundo problema, menos visível: **o mesmo cupom chega mais de uma vez.** Retry de
job, duplo clique, reimportação de um XML, o usuário que fotografa de novo. Sem idempotência,
cada repetição vira uma compra duplicada no histórico — e o histórico de gasto é a coisa que
o usuário mais não quer ver errada.

## Decisão

### 1. Ingestão síncrona com leitura isolada (revisado em 2026-12-04)

`POST /receipts` recebe o PDF e responde **quando a nota já está em staging**. A leitura do
documento **não roda no processo da API**: `parse_nfce_pdf` dispara
`python -m services.nfce_pdf_worker` em subprocesso, com timeout (`PDF_TIMEOUT_SECONDS`),
ambiente mínimo e **um slot único** — a segunda leitura simultânea recebe `NfcePdfBusyError`
(429) em vez de disputar CPU com a API.

O que a decisão original de 2026-09-30 queria proteger era (a) trabalho pesado fora do processo
que atende e (b) não perder trabalho se a conexão cair. Os dois estão atendidos de outro jeito: a
leitura roda fora, e a escrita acontece **antes** da resposta — se a requisição morrer, nada foi
gravado pela metade.

Medição de 2026-12-04 (mesmo caminho da produção, papel `hs_app`, RLS ativa):

| medida | valor |
|---|---|
| `POST /receipts` completo (multipart + leitura isolada + checagem de idempotência) | **204 ms** de mediana (196–208, 5 amostras) |
| leitura do PDF sozinha, 26 a 73 itens | 198–229 ms |
| nota reenviada (já ingerida) | 409 em 204 ms — nada é escrito |

**Gatilho de revisão, explícito:** p95 acima de **2 s**, PDF de muitas páginas (o limite atual é
20), ou ingestão em lote de dezenas de notas. Acontecendo qualquer um, a fila com `202` e
`GET /receipts/{job_id}` volta à mesa com o desenho desta ADR.

A regra de negócio não mudou: **upload concluído significa documento recebido, não nota
aprovada.** `staging_receipts.status` nasce `PENDING` e nada entra em `purchase_notes` ou
`price_refs` antes da revisão humana.

*Estado: implementado e em uso — 4 notas em staging, 3 consolidadas.*

### 2. Idempotência por chave de origem, por usuário

Duas barreiras, em camadas distintas:

```sql
-- camada 1: a nota nem chega a ser extraída duas vezes
CREATE UNIQUE INDEX uq_staging_receipts_source
    ON staging_receipts (user_id, source, source_ref_norm)
    WHERE source_ref_norm <> '';

-- camada 2: a compra consolidada não duplica
CREATE UNIQUE INDEX uq_purchase_notes_access_key
    ON purchase_notes (user_id, access_key) WHERE access_key IS NOT NULL;
```

`user_id` está nas duas porque o índice é por pessoa: reprocessar o cupom de uma pessoa não
deve falhar por causa do cupom de outra.

A camada 1 é **parcial** (`source_ref_norm <> ''`) porque uma nota digitada à mão não tem
referência, e o valor padrão de `lower(coalesce(source_ref, ''))` seria string vazia — sem a
condição, todas as notas manuais de um usuário colidiriam na mesma chave.

A camada 2 cobre o caso em que a nota foi **consolidada** e o job roda de novo. Uma chave de
NFC-e é a identidade natural do documento: uma nota por usuário.

*Estado: implementado. `uq_staging_receipts_source` e `uq_purchase_notes_access_key` estão no
schema e o reenvio da mesma nota responde **409** com ponteiro para a fila (teste de rota).*

### 3. Retry é esperado; duplicidade não é

`attempts` conta tentativas e `error_message` guarda o diagnóstico. Um job que falha é
tentado de novo; um job que **passa** duas vezes não pode produzir duas compras.

A consequência é o porquê de `staging_receipts.source_ref` ser declarado como "a chave de
acesso, a URL da SEFAZ, o id do upload" e nada mais: ele é a **chave de idempotência**, e seu
formato determina o que pode ser deduplicado. Uma URL de consulta com token de sessão não é
deduplicável, e o sistema precisa saber disso em vez de tentar.

*Estado: as colunas existem (`attempts`, `error_message`) e a falha de leitura vira erro na
resposta — com a ingestão síncrona não há job para tentar de novo. Política de retry continua
não implementada, e só passa a fazer sentido se o gatilho de revisão da decisão 1 disparar.*

### 4. Consolidação em transação por lote

O [ADR-0002](0002-association-review-and-consolidation.md) recomenda consolidar parcialmente:
itens resolvidos entram, pendentes ficam para revisão posterior. Duas exigências:

- **Transação por lote.** Uma falha reverte o lote, sem afetar lotes anteriores. Consolidação
  parcial não pode ser confundida com gravação incompleta por erro — a diferença precisa ser
  visível, não implícita.
- **Sem duplicidade na consolidação posterior.** Quando os itens pendentes forem resolvidos,
  eles entram **na mesma compra**: não se recria o cabeçalho, não se duplica linha, e o total
  pago **não é contado de novo**.

O vínculo único entre nota importada e compra consolidada é
`purchase_notes.staging_receipt_id` (`ON DELETE SET NULL`, para o registro original
sobreviver). Ele é o que torna a consolidação posterior possível sem duplicar.

*Estado: implementado. `POST /staging/receipts/{id}/consolidate` consolida em transação; a linha
aprovada que não pode entrar vira bloqueio nomeado e a nota continua `IN_REVIEW`. Reabrir linha
decidida (`…/lines/{id}/reopen`) devolve a nota para revisão com trilha em `audit_log`.*

### 5. O checksum é o critério de aceitação do job, não o matcher

`staging_receipts` carrega `total_gross`, `total_computed` e `divergence_cents`, e o trigger
`tr_staging_lines_checksum` recalcula a soma das linhas a cada mudança, excluindo linhas
descartadas.

A checagem é o que fecha o loop: se a soma das linhas extraídas bater com o total declarado
no cupom, a extração provavelmente leu certo. Se não bater, a nota **vai para revisão
humana** — não é consolidada, não é descartada, fica pendente com o valor da divergência
visível.

O que o job **não** decide: se um item é o mesmo produto que outro. Isso é
[ADR-0002](0002-association-review-and-consolidation.md). Misturar as duas responsabilidades é
o que faz um sistema de ingestão parecer que sabe mais do que sabe.

*Estado: implementado e testado, e medido no banco canônico: **4 de 4** notas em staging com
`divergence_cents = 0`.*

### 6. A nota completa é a unidade financeira, mesmo consolidada parcialmente

Se a consolidação é parcial, a conferência financeira continua sobre a **nota inteira**. Não
se compara o total fiscal com a soma do subconjunto consolidado — isso reportaria divergência
em toda nota com pendência.

O total pago é registrado uma única vez, no cabeçalho, quando cabeçalho e totais estiverem
validados. Comparações e análises por produto usam apenas as linhas elegíveis e **indicam
cobertura incompleta**.

Três notas reais também apresentam diferença entre total bruto e valor pago, e duas trazem
valores de rodapé sem rótulo — `300,00` e `54,32` cuja soma é o total, mas cuja atribuição é
ambígua. Nesses casos `amount_paid` fica `NULL` em vez de receber um palpite. Um total de
pagamento errado é pior que um total ausente.

*Estado: a consolidação parcial existe (progresso por nota, cobertura incompleta visível na
leitura) e `amount_paid` continua `NULL` quando a atribuição é ambígua, em vez de receber palpite.*

## Alternativas consideradas

### Processamento síncrono na requisição — **adotado em 2026-12-04, com leitura isolada**

A versão de 2026-09-30 descartava esta alternativa porque assumia OCR: uma nota com 56 linhas não
terminaria dentro de um timeout razoável. Com a entrada por **PDF com camada de texto**, a leitura
custa ~200 ms e o caminho completo 204 ms (medido). O que a fila protegeria — trabalho perdido por
queda de conexão — não acontece, porque a escrita é anterior à resposta e não há estado parcial:
ou a nota entra inteira em staging, ou não entra.

### Confiar apenas no id do job para idempotência

Mais simples. Descartado: o id do job é novo a cada tentativa, então a deduplicação nunca
acerta. A idempotência precisa de uma identidade do **documento**, não do processamento.

### Índice único em `source_ref` sem o filtro parcial

Simplifica. Descartado: `source_ref_norm` de uma nota manual é string vazia, e todas as
notas manuais de um usuário colidiriam numa chave só. O filtro `WHERE source_ref_norm <> ''`
é o que separa "tem identidade deduplicável" de "não tem".

### Deduplicar por (usuário, data, total, loja)

Funciona paraReceipts sem chave. Descartado: duas compras reais no mesmo dia na mesma loja
podem ter o mesmo total com frequência baixa mas suficiente para acontecer, e a falha seria
silenciosa: o usuário perde uma compra do histórico sem nenhum aviso.

### Descartar a nota quando o checksum não fecha

Simples. Descartado: um erro de OCR em um dígito torna a nota inteira inutilizável, quando o
real é um dígito. O caminho é pendente com a divergência visível, não descarte.

### Consolidação apenas integral, espera resolver tudo

Simplifica o estado. Descartado: uma única linha ambígua de 56 impede usar 42 itens já
resolvidos. A parcialidade entrega valor antes, ao custo de precisar indicar cobertura
incompleta — o que é honesto, desde que a interface diga.

## Consequências

**Positivas**

- Upload responde rápido e o trabalho pesado não se perde.
- Reprocessar é seguro: nem a extração nem a consolidação duplicam.
- O checksum dá um critério objetivo para "a extração provavelmente leu certo".
- Consolidação parcial entrega comparação antes de a nota estar 100% resolvida.

**Negativas e riscos**

- `202 Accepted` exige uma noção de estado que o usuário precisa ver: pendente, em revisão,
  concluído, com erro. Sem isso, a resposta assíncrona vira "cadê meu recibo?".
- Reprocessar uma nota **já consolidada** precisa de caminho explícito — os dois índices
  protect, mas nenhum diz o que fazer quando o segundo processamento chega. Isso é uma
  decisão de UX tanto quanto de código.
- O checksum fecha a extração, não o significado. Uma nota pode fechar o total e ainda ter
  itens associados ao produto errado.
- `source_ref` guarda dado pessoal quando é chave de acesso ou URL da SEFAZ. Ele fica no
  staging, que é usuário-isolado, mas o caminho de expurgo é o mesmo da
  [ADR-0005](0005-privacy-minimisation-and-erasure.md).
- Duas notas com `amount_paid` ambíguo ficam sem total pago. Precisa ser visível para o
  usuário, não um `NULL` silencioso no banco.

## O que este documento não decide

- Tecnologia da fila e do worker (Celery, arq, Dramatiq; Redis ou RabbitMQ) — **não se aplica
  enquanto a decisão 1 for síncrona**; volta junto com o gatilho de revisão.
- Política de retry: número de tentativas, backoff, quando desistir e notificar.
- Se o usuário pode cancelar um job em andamento.
- O que a interface mostra durante o processamento.
- Como tratar uma nota cuja consolidação parcial foi depois completada — se o histórico de
  "nota completa" é reconstruído ou se a cobertura parcial é permanente e visível.
- Se `source_ref` deve ser **criptografado** em repouso, já que pode ser chave de acesso.

## Pontos pendentes de revisão

- Se `source_ref` (chave de acesso / URL) deve ser cifrado em repouso.
- Política de retry: tentativas, backoff, desistência.
- Comportamento quando um segundo processamento chega para uma nota já consolidada.
- Como a interface representa pendente, parcial e completo sem mentir sobre a cobertura.
- Definição de "sucesso" do job: só o checksum, ou também uma verificação de cobertura de
  produtos.
- Expurgo de `source_ref` após a consolidação.

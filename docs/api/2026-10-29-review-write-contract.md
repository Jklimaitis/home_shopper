# Contrato HTTP de escrita da fila de revisão — G13 (P09 = A)

Data: 2026-10-29 · Task: `t_42004b00` (TASK-FE-G13) · Branch: `wt/t_42004b00`
Decisão aplicável: **P09 = A** (DEC-HS-FRONTEND-20261029-01 r1) — confirmação
como etapa no detalhe da nota, com resumo, bloqueios reais e CTA "Consolidar
itens aprovados"; **sem** ação em massa por confiança e **sem** descarte
implícito.
**Atualização 2026-12-15:** a decisão de Jonas ("Pode começar pelo A então")
acrescentou `POST /staging/receipts/{receipt_id}/confirm-proposals`, que
confirma em lote **somente** linhas pendentes que já têm vínculo proposto pelo
matcher (produto + apresentação); decisão arbitrária continua uma a uma e o
descarte implícito continua inexistente. Ver
[`../decisions/2026-12-15-auto-confirmacao-deterministica-e-unidade-por-loja.md`](../decisions/2026-12-15-auto-confirmacao-deterministica-e-unidade-por-loja.md).
Consumidor: TASK-FE-006 (revisão e confirmação da nota).

Este documento é o contrato que faltava (lacuna **G13** da especificação de
quatro telas). Ele descreve o que a API entrega **hoje** na `main` + esta
branch, não uma intenção: as quatro operações abaixo estão implementadas em
`api/main.py`, exercitadas por `tests/test_api_review_write.py` e publicadas no
`/openapi.json` do serviço.

---

## 1. Estado antes desta entrega

| Operação | Antes | Depois |
|---|---|---|
| Ler a fila | `GET /staging/receipts` | inalterado |
| Ler o detalhe | `GET /staging/receipts/{receipt_id}/lines` | inalterado (o corpo agora é reusado pela escrita) |
| Decidir uma linha | **não existia** — só `services.consolidation.apply_review_decision` | `PATCH /staging/receipts/{receipt_id}/lines/{line_id}` |
| Ver o resumo da consolidação | **não existia** | `GET /staging/receipts/{receipt_id}/consolidation` |
| Consolidar a nota | **não existia** — só `services.consolidation.consolidate_receipt` | `POST /staging/receipts/{receipt_id}/consolidate` |

O serviço existia e estava testado; o que não existia era **rota consumível
pelo navegador**. As rotas chamam o serviço — nenhuma regra de negócio foi
reescrita na camada HTTP.

---

## 2. Autorização

- Toda rota exige `Authorization: Bearer <access_token>` (JWT `type=access`).
  Sem token ou token inválido: **401**.
- O escopo é do **titular dono da nota**. Ele vai no SQL como parâmetro
  (`WHERE id = %s AND user_id = %s`), não como filtro aplicado depois de ler —
  a lição do achado ING-01 — e a conexão da aplicação (`hs_app`) tem RLS por
  `app.user_id` como segunda barreira.
- **403 é opaco**: a nota não existe **ou** é de outro titular respondem o
  mesmo corpo (`{"detail": "Nota não disponível para este titular"}`). A rota
  de escrita não responde "esse id existe?" a quem tem token válido.
  A leitura mantém 404 pelo mesmo motivo (`{"detail": "Recibo não encontrado"}`).

---

## 3. As rotas

### 3.1 `PATCH /staging/receipts/{receipt_id}/lines/{line_id}` — decisão por linha

Uma linha por requisição. Não existe payload com lista de linhas: não há ação
em massa, nem "as de confiança", nem decisão inferida.

Corpo (JSON, discriminado por `decision`; os três formatos são exclusivos):

```json
{ "decision": "CONFIRMED", "product_id": "<uuid>", "presentation_id": "<uuid>" }
{ "decision": "NO_MATCH",  "reason": "produto sem equivalente no catalogo" }
{ "decision": "SKIPPED" }
```

| Campo | Obrigatório em | Regra |
|---|---|---|
| `decision` | todas | `CONFIRMED` \| `NO_MATCH` \| `SKIPPED` |
| `product_id` / `presentation_id` | `CONFIRMED` | UUIDs válidos; o par tem de ser coerente (FK composta) |
| `reason` | `NO_MATCH` | texto de 1 a 1000 caracteres, sem espaços em branco apenas |

Efeito por decisão:

| `decision` | Grava | `reviewed` | Sai da fila? |
|---|---|---|---|
| `CONFIRMED` | vínculo produto/apresentação + procedência (`match_source` preserva o que propôs; `MANUAL` quando não havia proposta) | `TRUE` | sim |
| `NO_MATCH` | motivo em `match_note`, vínculo limpo + **solicitação de catálogo** (`catalog_write_requests`, status `OPEN`) | `TRUE` | sim |
| `SKIPPED` | **só** o estado (D1: "pular grava"); vínculo e `match_note` **preservados** | `FALSE` | **não** — continua devendo decisão |

Resposta `200` → **o mesmo corpo do `GET .../lines`** (`StagingReceiptLines`:
`receipt_id`, `progress`, `lines`). A tela substitui o estado que tem pelo que
o servidor devolve; não recalcula contador nenhum. O corpo só é devolvido
depois do `COMMIT`: `200` significa gravação persistida, não intenção.

### 3.2 `GET /staging/receipts/{receipt_id}/consolidation` — resumo da etapa de confirmação

Leitura. É a **única fonte dos bloqueios**: os mesmos que a consolidação
aplica (`services.consolidation.header_blockers`). Existe para a etapa de
confirmação mostrar "resumo, elegíveis/resolvidas/pendentes e bloqueios reais"
(R10) **antes** do CTA — sem que a tela reimplemente a regra de bloqueio (duas
verdades para a mesma regra: a tela diria "pode consolidar" quando o servidor
recusa).

```json
{
  "receipt_id": "…",
  "status": "IN_REVIEW",
  "store_known": true,
  "declared_date": "2026-10-07",
  "total_lines": 4,
  "confirmed_lines": 2,
  "pending_lines": 1,
  "no_match_lines": 1,
  "consolidated_line_count": 2,
  "purchase_note_id": "…",
  "blockers": [],
  "complete": false,
  "incomplete": true
}
```

- `pending_lines` = `PENDING + SKIPPED` não descartadas (o que ainda deve
  decisão). `total_lines` conta as não descartadas.
- `blockers` vazio **não** significa "consolidação concluída": significa que o
  cabeçalho não bloqueia. `complete` é a resposta sobre conclusão — e é falso
  enquanto houver linha devendo decisão ou linha aprovada fora da camada
  confiável.
- `consolidated_line_count` é um número **conhecido** (esta rota consulta a
  nota). Isso não muda o `progress.consolidated` do detalhe, que continua
  `null` = desconhecido/não consultado, nunca zero.

### 3.3 `POST /staging/receipts/{receipt_id}/consolidate` — consolidação da nota

Etapa **separada** da decisão (P09 = A). Sem corpo.

```json
{
  "receipt_id": "…",
  "written": true,
  "status": "IN_REVIEW",
  "blockers": [],
  "purchase_note_id": "…",
  "consolidated_lines": 2,
  "pending_lines": 1,
  "complete": false
}
```

- Entra **só** o que está `CONFIRMED` e elegível; `PENDING`/`SKIPPED` ficam em
  staging e a nota **não** é apresentada como concluída (decisão 1 de
  `t_11fea91d`; ADR-0002 "Consolidação parcial").
- O total pago é registrado **uma vez**, no cabeçalho da nota, e nunca
  rateado pelas linhas.
- **Idempotente (R11)**: repetir reaproveita a nota e não duplica linha nem
  total; a resposta converge para os mesmos `purchase_note_id` e
  `consolidated_lines`.
- **Nada é promovido ao catálogo global** (D3 / §13.9): `purchase_notes` e
  `line_items` são do titular. Produto, apresentação e sinônimo não são
  criados nem alterados por esta rota — nem pela confirmação.

---

## 4. Erros (por rota)

| Rota | 401 | 403 | 404 | 409 | 422 |
|---|---|---|---|---|---|
| `PATCH .../lines/{line_id}` | sem/inválido token | nota fora da autoridade do titular | linha não existe ou não é desta nota | linha já decidida · linha descartada · nota fora da revisão (`DONE`/`DISCARDED`) · vínculo produto/apresentação incoerente | payload inválido |
| `GET .../consolidation` | idem | — | nota não encontrada | — | — |
| `POST .../consolidate` | idem | nota fora da autoridade do titular | — | bloqueio de cabeçalho (`blockers`) · nenhuma linha aprovada | — |

Corpo do 409 da consolidação — é o que a tela mostra como "bloqueios reais":

```json
{
  "detail": {
    "message": "Consolidação bloqueada",
    "blockers": ["data declarada ausente (issued_at NULL): a revisao humana informa a data da nota, nunca a data da revisao"],
    "pending_lines": 1,
    "status": "IN_REVIEW"
  }
}
```

**Transação:** toda escrita acontece dentro de uma transação. Falha no meio do
lote reverte tudo — nunca sobra linha decidida pela metade, nem nota criada sem
as linhas, nem linha gravada por uma consolidação que respondeu erro.

---

## 5. Invariantes preservadas (não reabrir)

1. **D1** — `SKIPPED` é estado persistido (`db/008`), `reviewed = FALSE`. Pular
   **grava** e a linha continua em `lines_to_review`. Nenhum enum novo.
2. **D3 / §13.9** — nenhuma promoção ao catálogo global pela revisão. O "não é
   nenhum" abre solicitação `OPEN`; publicar é ato de aprovação, fora deste
   recorte.
3. **Sem ação em massa** por confiança e **sem descarte implícito**: não há rota
   que escreva `discarded`, e decidir linha descartada é 409.
4. **Contadores** (detalhe): `total` inclui descartadas; `lines_to_review =
   pending + skipped`; `resolved` não é `consolidated`; `consolidated = null`
   continua desconhecido, não zero.
5. `match_note` é texto do banco e pode ser JSON legado: vai cru e interpretado
   (`match_note_parsed`), e o adiamento não o apaga.

---

## 6. Decisões de contrato tomadas nesta entrega

1. **403 opaco para escrita** (e 404 para leitura): a classe do erro muda com a
   operação, o sigilo sobre a existência da nota não. Um único corpo para
   "não existe" e "é de outro titular".
2. **A resposta da escrita é o detalhe inteiro**, e não um fragmento da linha:
   a tela não tem como divergir do servidor em contador nenhum.
3. **A rota de leitura `.../consolidation` foi incluída** porque R10 exige os
   bloqueios na etapa de confirmação; a alternativa era duplicar
   `header_blockers` no cliente.
4. **`reason` é obrigatório e não vazio** no `NO_MATCH` — é a regra que o banco
   já impõe (`ck_staging_lines_no_match`); o 422 chega antes do 409.

## 7. O que este contrato NÃO faz

- Não decide em massa, não confirma "todos os candidatos de confiança".
- Não descarta linha (`discarded` não é estado de revisão e não tem rota).
- Não publica no catálogo global (nem cria produto/apresentação/sinônimo).
- Não desfaz decisão (não há rota de "voltar para pendente" neste recorte).
- Não promete "nota concluída" com linha pendente ou adiada.

---

## 8. Evidência

- Suíte completa: `python -m unittest discover -s tests -p 'test_*.py'` →
  **322 testes, OK, zero pulados** (297 antes desta entrega; 25 novos).
- `tests/test_api_review_write.py` — 25 testes em três camadas:
  - ASGI (banco stubado): 401/403/404/409/422 e a prova de que a recusa
    acontece **antes** de qualquer `UPDATE`;
  - integração (banco descartável): a decisão grava, `SKIPPED` persiste e
    continua devendo decisão, a consolidação não promove nada ao catálogo
    global, repetir não duplica, bloqueio não escreve nada;
  - integração com **`hs_app` + RLS**: a escrita funciona sob a policy do
    titular.
- Defeito encontrado e corrigido no caminho: `services/consolidation.py`
  desempacotava as linhas **por posição** (forma dos scripts) e a API conecta
  com `RealDictCursor`; o desempacotamento iterava as chaves e toda linha
  chegava como "descartada". Correção na fronteira (`services/cursors.py`),
  não no chamador.

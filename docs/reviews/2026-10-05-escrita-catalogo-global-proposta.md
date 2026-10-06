# Proposta — escrita no catálogo global (TASK-DM-016 / card de decisão `t_3c45bfcd`)

**Status:** **PROPOSTA — NÃO RATIFICADA.** Isto **não** é uma decisão do Jonas. A
decisão formal vive no card `t_3c45bfcd` (`TASK-DEC-D3`), que está **blocked**. Por
instrução do coordenador (Robotinik, 2026-10-05, durante a execução de `t_8c422349`),
este material **não** foi escrito em `docs/decisions/` enquanto `t_3c45bfcd` não sair de
blocked — para não vender como decidido o que ainda é recomendação.
**Data:** 2026-10-05
**Forma proposta:** FORMA 1 — escrita com aprovação.
**Alternativa descartada:** FORMA 2 (base/overlay por usuário).
**Implementação (em branch, não integrada):** `db/009_catalog_write_requests.sql`,
`tests/smoke_test.sql` (bloco N4).
**Card de execução:** `t_8c422349`.

---

## 0. O que este documento é, e o que não é

É: a proposta técnica de desenho para a escrita no catálogo compartilhado, com data, o
texto da forma escolhida e a consequência honesta — pronta para virar
`docs/decisions/2026-10-05-escrita-catalogo-global.md` assim que o Jonas ratificar.

Não é: uma decisão. Enquanto `t_3c45bfcd` estiver blocked, nada aqui é ratificado, e
nenhum PR de integração é aberto. **Se o Jonas escolher a FORMA 2 (overlay por
usuário), este card está errado na raiz e deve ser revertido, não adaptado** — a
estrutura abaixo assume base única e compartilhada.

## 1. Texto da decisão proposta

> **FORMA 1 — escrita com aprovação.** Somente responsável/administrador cria produto,
> apresentação e sinônimo COMPARTILHADO. O usuário comum abre uma **solicitação**
> (ticket) para criar, apresentar, sinonimar e ajustar; ele **não** escreve direto no
> catálogo global. A base continua **única e compartilhada**: não existe base por
> usuário nem overlay.
> **Data:** 2026-10-05.

### Por que (leitura de mercado, Robotinik 2026-10-05)

A forma 1 é o padrão de governança de PIM (Akeneo Shared Catalogs, Oracle PIM,
Salesforce Industries CPQ): papel de *data owner/steward*, intake, revisão, aprovação,
publicação. A forma 2 (overlay por usuário) existe em ecommerce como **customização de
exibição/preço** (Adobe Commerce Shared Catalog, Salesforce Shared Catalog rules) — não
como governança de identidade de produto. E o ADR-0004 já descarta a forma 2 por
escrito: *"Cada pessoa teria seu proprio products. Descartado: duplicaria a identidade
do mesmo item em N cadastros, e a comparação entre lojas passaria a depender de um
mapeamento entre catálogos privados que ninguém mantém."*

### O que a estrutura entrega

- **`catalog_write_requests`** — o ticket de intake/aprovação. `kind`
  (`PRODUCT`|`PRESENTATION`|`SYNONYM`|`ADJUSTMENT`), `payload JSONB`, `target_id`
  (para ajuste em item existente), `justification`, `status`
  (`OPEN`|`APPROVED`|`REJECTED`), `reviewed_by`, `review_note`, `created_at`,
  `decided_at`.
- **O portão é regra do banco, não convenção.** Uma linha `APPROVED` não existe sem
  revisor e sem data de decisão; uma linha `OPEN` não existe com revisor; um
  `ADJUSTMENT` exige alvo; e o `payload` não aceita e-mail, CPF nem chave de acesso de
  NFC-e — o `payload` é o que **vira catálogo compartilhado** quando aprovado, então
  dado pessoal nele vazaria para o catálogo de todos.
- **`v_catalog_write_queue`** — a fila de aprovação, com a contagem por `status` e
  `kind`.
- **Rastro que sobrevive à exclusão LGPD.** `requested_by` é FK `ON DELETE SET NULL`
  — a pessoa some, o ticket fica — e `requested_by_email` preserva a proveniência.
- **`synonyms.scope` documentado sem FK.** `scope IS NULL` = global; `scope = user_id`
  = privado. Nenhuma FK para `users` ainda: **se** apagar o usuário apaga ou mantém o
  sinônimo privado é decisão em aberto (card D3-follow), e uma FK agora a decidiria por
  acidente.

## 2. Consequência registrada (honestidade brutal)

Esta decisão resolve **contaminação alheia** (um erro de um usuário não reescreve o
catálogo de todos) e dá um **caminho à Ana** (persona 2.2, que não cadastra catálogo:
ela abre solicitação em vez de ficar bloqueada). Mas **cria uma fila de aprovação**.

Com **um único usuário real** — o próprio Jonas, PRD 9: não é SaaS — **o aprovador é o
próprio solicitante**. O portão é **cerimonial** até existir um segundo usuário real. O
risco 13.9 (custo recorrente de revisão) **não** é resolvido por esta decisão: ela troca
"cada um revisa a mesma linha" por "cada um espera um aprovador que hoje é ele mesmo".
Não vender a decisão como se ela removesse esse custo.

## 3. Uma decisão de engenharia dentro do desenho (declarada)

`reviewed_by` **não** tem FK para `users`, apesar da lista de colunas do card dizer
"(FK users, nullable)". Motivo: uma FK `ON DELETE SET NULL` faria o caminho de exclusão
LGPD **abortar** — apagar o revisor tentaria anular `reviewed_by` numa linha `APPROVED`
e o `CHECK` (`APPROVED` exige revisor) dispararia dentro da mesma instrução, quebrando
`DELETE FROM users`. É a **mesma classe de bug** já reproduzida duas vezes neste repo
(`audit_log.user_id`, ADR-0004 §5; e o ponteiro de proveniência de `db/006`), sempre
resolvida removendo a FK, nunca enfraquecendo o invariante. O revisor vira **metadado de
ator** (como `audit_log.user_id`), e `reviewed_by_email` guarda o rastro legível. O teste
N4 do `smoke_test.sql` prova: aprovação continua íntegra após `DELETE FROM users` do
revisor.

O `CHECK` de dado pessoal no `payload` espelha `scripts/guard_dados_sensiveis.py`
(inclusive `\y` para o CPF de 11 dígitos não disparar dentro de um GTIN de 13). É
**conservador de propósito**: um falso positivo manda o solicitante reescrever, que é a
direção segura (ADR-0004, "favorável à revisão").

## 4. Estado

- `db/009_catalog_write_requests.sql` **aplicado limpo em base descartável** (001→009),
  0 constraint sem nome, `smoke_test.sql` sem regressão (bloco N4 novo, tudo PASS).
- **Não integrado.** Sem PR. Sem `docs/decisions/` (por instrução do coordenador).
- **Bloqueio de ratificação:** `t_3c45bfcd`.

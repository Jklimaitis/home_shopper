# Briefing — saneamento dos textos que ainda dizem que o código da loja "nunca vira chave"

```yaml
id: HANDOFF-DOC-SANEAMENTO-20261012-01
revisao: 1
modo: operacional
origem: default
destinatario: robotinik
pedido_origem: "Jonas, 2026-10-12, sessão Desktop: 'podemos seguir: ... os 5 textos desatualizados que o Tails mapeou ...'"
projeto: home_shopper
checkout: /home/jonask/Projects/home_shopper
branch_base: fix/ingestao-nfce-onda-20261012
nota_canonica: /mnt/c/Users/Jonas/segundo-cerebro/projetos/home-shopper.md
coordenador: robotinik
executor: tails
board: home_shopper
card_id: null
idempotencia: home_shopper:doc-saneamento-candidato-20261012
canal_retorno: slack #operacao (C0C4SQUTH8A)
prazo: null
limite_runtime: null
limite_tentativas: null
```

## Objetivo

Fechar o saneamento documental do F1. O Tails corrigiu o comentário do schema, o glossário e a ADR
(commit `b759064`), mas ele mesmo mapeou **5 outros textos** que ainda afirmam que o código impresso
pela loja é apenas auxílio de leitura e **nunca vira chave de matching** — o que deixou de ser
verdade quando o candidato validado por GS1 foi autorizado. Some-se a isso um enum desatualizado no
ERD. Resultado observável: nenhum documento do projeto contradiz o comportamento aprovado.

## Decisões e propostas

- **Decisão aprovada** (Jonas, 2026-10-12): implementar o candidato por dígito verificador
  (commit `b4ef78c`) e reconciliar a documentação com ele (commit `b759064`, feito pelo próprio
  Tails no card `t_d7c0ce7a`).
- **Decisão aprovada** (Jonas, 2026-10-12): seguir com o saneamento dos textos restantes.
- **Proposta, não regra**: a redação exata de cada correção. Vale a mesma doutrina do F1: o código
  impresso **não** é identidade global; quando passa no crivo GS1 ele é **candidato revisável**,
  nunca descarte nem confirmação; e o vínculo permanece **pendente de revisão humana**.

## Escopo permitido

Documentação e comentário apenas. Os textos são os que o Tails mapeou no card `t_d7c0ce7a`;
**confira cada um pelo conteúdo, não pelo número da linha**, porque as linhas podem ter andado:

| Arquivo | O que corrigir |
|---|---|
| `PRD.md` (~linha 610) | texto que descreve `store_code` como auxílio de leitura que nunca vira chave de match |
| `docs/ERD.md` (~linha 154) | "emitter's 7-digit code, search aid only" |
| `docs/ERD.md` (~linha 380) | "The 7-digit code on the receipt" |
| `docs/superpowers/specs/2026-10-01-review-screen-ux.md` (~linha 90) | "Auxílio de leitura, nunca chave de match" |
| `README.md` (~linha 28) | "The 7-digit" |
| `docs/ERD.md` (~linha 80) | enum desatualizado: hoje aparece `PENDING, REVIEWED, NO_MATCH`; o real é `PENDING / CONFIRMED / NO_MATCH / SKIPPED` (db/008) |

## Fora de escopo

- Código, testes, schema (DDL), migrations, banco canônico, `.env`.
- Reescrever os textos históricos: a correção é **cirúrgica** — ajustar a afirmação que ficou
  falsa, preservando o resto da frase e o histórico.
- Commit na `main`, push, merge, publicação na Central, deploy.
- Criar cards adicionais (a materialização é do coordenador).
- Nota fiscal real, chave de acesso, CNPJ real ou dado pessoal.

## Fontes e estado observado

- F1 já corrigido: commit `b759064` (`db/002_schema.sql`, `CONTEXT.md`, ADR-0002) na mesma branch.
- Doutrina: `CONTEXT.md` (verbete "Candidato de vínculo"), ADR-0002 (exceção datada) e
  `db/008_review_state.sql` (os quatro estados reais de revisão).
- Mapa dos textos pendentes: card `t_d7c0ce7a`, entrega do Tails.
- Correção de `issued_at` (db/019) não afeta estes textos.

## Dependências e lacunas

- **Dependência**: a base é a branch da onda — na `main` o comportamento descrito ainda não existe.
- **Lacuna**: a redação final de cada ajuste é proposta, não decisão.
- **Lacuna**: `prazo: null`.

## Critérios de aceite

1. `git diff --stat` contém apenas os arquivos deste escopo.
2. Nenhum dos 5 textos afirma mais que o código impresso "nunca vira chave de matching"; cada um
   registra a exceção do candidato validado por GS1, pendente de revisão — com a mesma doutrina de
   `CONTEXT.md` e da ADR-0002.
3. O enum do ERD lista os quatro estados reais (`PENDING`, `CONFIRMED`, `NO_MATCH`, `SKIPPED`).
4. Nenhum outro conteúdo do mesmo arquivo é reescrito (correção cirúrgica, histórico preservado).
5. A entrega aponta arquivo, linha antes/depois e o commit.

## Validação e evidências

- `git diff --stat` e `git diff` restritos aos arquivos do escopo.
- Conferência de que cada texto corrigido mantém a coerência com `CONTEXT.md` (a fonte do verbete).
- Não há requisito de suíte verde (documentação); o guard textual precisa estar limpo.

## Autorizações

| Ação | Estado |
|---|---|
| Leitura e ACK | autorizado |
| Criação de card pelo coordenador | autorizado (pedido do Jonas de 2026-10-12) |
| Execução no escopo deste briefing | autorizado |
| Commit local na branch do card | autorizado |
| Push, merge na `main`, publicação, deploy | **não autorizado** |

## Retomada e retorno

- Checkpoint durável: este arquivo; entrega do F1 em `t_d7c0ce7a`.
- Próximo responsável: Tails produz o delta documental; Robotinik valida e materializa o card.
- Retorno: no canal onde a demanda chegou, com caminho do diff e commit.

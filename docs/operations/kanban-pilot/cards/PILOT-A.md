# PILOT-A — Conferir contrato operacional, ambiente e linha de base

Owner: `sonic`. Pai: nenhum. Filhos: PILOT-B, PILOT-C, PILOT-Q.

## Objetivo

Confirmar que o ambiente, as fontes de contexto e o contrato dos cards do piloto
estão corretos antes de qualquer card dependent começar.

## Fontes

- `docs/operations/kanban-pilot/README.md` (contrato comum).
- `docs/superpowers/plans/2026-10-02-durable-agent-operations.md`.
- `docs/superpowers/specs/2026-10-02-durable-agent-operations-design.md`.
- `AGENTS.md`, `CONTEXT.md`, `README.md` e `docs/` do checkout.
- Segundo Cérebro: `infraestrutura-e-integracoes/hermes-multiagents.md` e
  `infraestrutura-e-integracoes/operacao-trabalho-duravel.md`.
- Área privada `/home/jonask/.local/share/home_shopper/private/receipt-audit` já criada por Hermes.

## Workspace

`/mnt/c/Users/Jonas/Projects/home_shopper`. Ler documentos locais ainda sem commit;
preservar todas as alterações staged e untracked. Não executar `git stash`, `reset`,
`clean` nem commit.

## Entregável

Linha de base conferida e registrada em `docs/operations/durable-pilot-verification.md`,
na seção de linha de base, mais o checkpoint deste card.

Registrar: `git status --porcelain` e `git log -1`; estado do gateway e do backend
Desktop; existência dos perfis; saída de `hermes config get kanban`; lista do quadro
`home_shopper` com IDs, responsáveis, pais, bloqueios e limites; existência dos
diretórios privados com modos `0700`; e a afirmação de que nenhum worker está em
execução neste momento.

## Critérios de aceite

- Nenhum serviço reiniciado, nenhuma configuração alterada, nenhum card criado.
- Os seis cards do grafo estão `blocked`, com os pais corretos e nenhum run iniciado.
- Cada diretório privado existe com modo `0700`.
- A linha de base não contém segredo, chave de acesso, CPF nem URL de consulta.
- Qualquer divergência encontrada é registrada como bloqueio, não corrigida por conta própria.

## Fora de escopo

Banco de dados, fontes fiscais, alteração de perfil, modelo, permissão, serviço,
cron ou autostart. Criação ou arquivamento de cards.

## Checkpoint

`/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-A.json`, no formato do contrato comum.

## Handoff

Terminar com `kanban_request_review` apontando para `docs/operations/durable-pilot-verification.md`
e para o checkpoint, em `summary` e `metadata` sanitizados. Hermes confere os
arquivos antes de liberar qualquer dependente.
# Verificação do piloto de operação durável (home_shopper)

Documento de consolidating do piloto descrito em
`docs/superpowers/specs/2026-10-02-durable-agent-operations-design.md` e executado
conforme `docs/superpowers/plans/2026-10-02-durable-agent-operations.md`.
O contrato comum dos cards está em `docs/operations/kanban-pilot/README.md`.

## Linha de base registrada por Hermes

Verificado em 2026-10-02, antes de liberar qualquer card.

| Item | Estado observado |
|---|---|
| Quadro | `home_shopper` criado; quadro `default` permanece vazio e é o corrente |
| Cards | 6 cards, todos `blocked`, 7 links, 0 runs, 0 diagnósticos ativos |
| Bloqueio | 1 evento `blocked` por card, com `reason=initial_status` |
| Limites por card | `max_runtime=1800s`, `max_retries=1`, `completion_contract=local-only` |
| Workspace | `dir:` do checkout para A, B, C, D, E; `dir:` de `diagnostics` para Q |
| Gateway | `hermes-gateway.service` ativo, PID 338, sem reinício nesta etapa |
| Backend Desktop | `hermes-desktop-wsl.service` ativo, PID 336 |
| Perfis | `default`, `knuckles`, `robotinik`, `shadow`, `sonic`, `tails` presentes |
| Configuração Kanban | `dispatch_in_gateway: true`, `review_dispatch: true`, intervalo 60s, `auto_decompose: true`, `orchestrator_profile` vazio |
| Checkout | `main` em `001f798`, com alterações staged e untracked preexistentes preservadas |
| Área privada | `/home/jonask/.local/share/home_shopper/private/receipt-audit` com `sources`, `checkpoints` e `diagnostics` em modo `0700` |
| Container `preco-pg` | `exited`, `RestartPolicy=no`; não iniciado nesta etapa |
| Guard do repositório | 34 arquivos verificados, nenhum dado pessoal |
| Docs do piloto | 11 arquivos verificados: sem caractere fora do alfabeto latino, sem link quebrado, sem marcador pendente, sem espaço final |

Nenhum perfil, modelo, credencial, permissão, ferramenta de Bot Chat, agendamento,
autostart ou serviço foi alterado. Nenhum worker foi iniciado.

### Verificação do worker sonic (PILOT-A)

Verificado em 2026-10-02, durante a execução deste card.

| Item | Estado observado |
|---|---|
| `git status --porcelain` | 4 staged, 7 untracked — alterações preexistentes preservadas |
| `git log -1` | `001f798` na branch `main` |
| Gateway | Ativo via multiplexer do perfil default, PID 338 |
| Backend Desktop | Ativo, PID 336 |
| Perfis | 6 perfis presentes: `default`, `knuckles`, `robotinik`, `shadow`, `sonic`, `tails` |
| `hermes config get kanban` | `dispatch_in_gateway: true`, `review_dispatch: true`, `dispatch_interval_seconds: 60`, `auto_decompose: true`, `orchestrator_profile: ''` |
| Quadro `home_shopper` | 6 cards: A (`t_2ce62a44`), B (`t_8362ef43`), C (`t_37352f4a`), Q (`t_8d5a0e32`), D (`t_c7f03751`), E (`t_9b197370`) |
| Pais | B=[A], C=[A], Q=[A], D=[B,C], E=[D,Q] — corretos |
| Bloqueios | B, C, Q, D, E bloqueados; A liberado por Hermes |
| Runs | 0 runs em B, C, Q, D, E; 1 run em A (em execução) |
| Diretórios privados | `receipt-audit`, `sources`, `checkpoints`, `diagnostics` — todos `0700` |
| Workers em execução | Nenhum worker de outro card em execução; apenas o worker deste card (PID 28302) |
| Serviços | Nenhum serviço reiniciado, nenhuma configuração alterada, nenhum card criado |

## Mapa de cards

| Rótulo | Card | Responsável | Pais | Estado |
|---|---|---|---|---|
| PILOT-A | `t_2ce62a44` | `sonic` | — | bloqueado, liberado por Hermes |
| PILOT-B | `t_8362ef43` | `knuckles` | PILOT-A | bloqueado |
| PILOT-C | `t_37352f4a` | `tails` | PILOT-A | bloqueado |
| PILOT-Q | `t_8d5a0e32` | `sonic` | PILOT-A | bloqueado |
| PILOT-D | `t_c7f03751` | `knuckles` | PILOT-B, PILOT-C | bloqueado |
| PILOT-E | `t_9b197370` | `default` | PILOT-D, PILOT-Q | bloqueado |

O mapa canônico de IDs, chaves de idempotência e responsáveis vive em
`/home/jonask/.local/share/home_shopper/private/receipt-audit/cards.json`. Os placeholders `t_xxxxx` dos corpos de card são
substituídos por esse arquivo.

## Gates de liberação

Um card só é liberado depois de o anterior ser revisado por `robotinik` e conferido
por Hermes nos arquivos. A liberação usa `hermes kanban --board home_shopper unblock`
com motivo registrado.

| Card | Liberado quando | Conferido por |
|---|---|---|
| PILOT-A | plano e grafo aprovados | Hermes já liberou |
| PILOT-B | PILOT-A aceito | Hermes |
| PILOT-C | PILOT-A aceito | Hermes |
| PILOT-Q | PILOT-A aceito | Hermes |
| PILOT-D | PILOT-B e PILOT-C aceitos, com cobertura suficiente | Hermes |
| PILOT-E | PILOT-D e PILOT-Q aceitos | Hermes |

## Estado por etapa

Preenchido conforme cada entrega for revisada. As conclusões sobre o processo e
sobre os dados permanecem separadas.

| Card | Execuções | Revisão | Evidência | Conclusão |
|---|---|---|---|---|
| PILOT-A | 4 runs: Sonic x2, Robotinik x2 | aprovada | `docs/operations/durable-pilot-verification.md` + `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-A.json` | aprovada em 2026-10-02 |
| PILOT-B | 2: Knuckles entregou (run 5); revisão do Robotinik (run 13) caiu com código 1 | **não concluída** | `docs/operations/receipt-source-inventory.md` + `receipt-audit/manifest.json` | **bloqueada** |
| PILOT-C | 3: Tails x2 (runs 6 e 11) | aprovada (run 12) | `docs/operations/receipt-audit-acceptance.md` | aprovada em 2026-10-02 |
| PILOT-Q | 3: Sonic x2 (runs 7 e 8) | aprovada (run 10) | `receipt-audit/diagnostics/resume.json` | aprovada em 2026-10-02 |
| PILOT-D | pendente | pendente | `docs/operations/receipt-load-reconciliation.md` | pendente |
| PILOT-E | pendente | pendente | `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-E.json` | pendente |

## Lacunas conhecidas nesta etapa

- Três cards foram executados, revisados e aceitos, o que comprova entrega de worker com
  revisão por perfil. A auditoria final PILOT-E ainda não rodou.
- O container `preco-pg` está parado. PILOT-D depende dele e o plano autoriza iniciar
  apenas esse container, mantendo `RestartPolicy=no`.
- Os totais citados na especificação (15 compras, 573 linhas) são históricos e não
  foram reconferidos nesta preparação; PILOT-D calcula os números atuais.
- Continuidade de processo durante desligamento da máquina não é testada por este
  piloto. O ensaio PILOT-Q prova retomada entre workers, não recuperação de crash.
- **PILOT-B sem revisão por perfil.** O worker de revisão do Robotinik (run 13) saiu com
  código 1 em loop de repetição do modelo, antes de emitir veredito. Com
  `--max-retries 1`, o circuito de falha bloqueou o card automaticamente. A falha foi
  do modelo, não do trabalho: os artefatos foram conferidos por Hermes. Decisão
  pendente do Robotinik entre revisar de novo ou aceitar com ressalva.
- **O `--max-retries 1` ficou restrito demais para este piloto.** Uma falha transitória do
  modelo parou o piloto inteiro. Para cards de execução longa, duas tentativas
  automáticas parecem ser o piso razoável; a nova tentativa que exige inspeção humana
  continua sendo decisão do operador.

## Histórico

| Data | Mudança |
|---|---|
| 2026-10-02 | Linha de base registrada e seis cards bloqueados criados após aprovação do plano |
| 2026-10-02 | PILOT-A, PILOT-C e PILOT-Q aprovados; PILOT-B entregue e bloqueado por falha de revisão |
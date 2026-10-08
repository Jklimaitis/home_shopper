# Verificação do piloto de operação durável (home_shopper)

Documento consolidado do piloto descrito em
`docs/superpowers/specs/2026-10-02-durable-agent-operations-design.md` e executado
conforme `docs/superpowers/plans/2026-10-02-durable-agent-operations.md`.
O contrato comum dos cards está em `docs/operations/kanban-pilot/README.md`.

> **Fechamento (2026-10-05).** Piloto encerrado. Conclusão **operacional `partial`,
> aceita pelo Jonas** com `E-OPS-1` como exceção documentada, e **dados `partial`**, não
> cobertos pelo aceite. Esse aceite destrava a expansão da política de trabalho durável
> para outros projetos; não autoriza execução, card novo, commit, push, publicação nem
> reabertura de card. Decisão registrada em `t_cbe9c8c2` e, na base de conhecimento, em
> `decisoes/registro-decisoes.md`.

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
| PILOT-A | 4 runs: Sonic x2, Robotinik x2 | aprovada | `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-A.json` | aprovada em 2026-10-02 |
| PILOT-B | 8 runs: execuções do Knuckles e revisões do Robotinik (rodada 4, run 29, fechou a cobertura) | aprovada | `docs/operations/receipt-source-inventory.md` + `receipt-audit/manifest.json` | `done` em 2026-10-05 |
| PILOT-C | 3: Tails x2 (runs 6 e 11) | aprovada (run 12) | `docs/operations/receipt-audit-acceptance.md` | aprovada em 2026-10-02 |
| PILOT-Q | 3: Sonic x2 (runs 7 e 8) | aprovada (run 10) | `receipt-audit/diagnostics/resume.json` | aprovada em 2026-10-02 |
| PILOT-D | 2 runs (run 32 execução, run 38 revisão) | aprovada | `docs/operations/receipt-load-reconciliation.md` + `receipt-audit/checkpoints/PILOT-D.json` | `done` em 2026-10-05 |
| PILOT-E | 1 run (run 39, auditoria independente do perfil `default`, em worker separado) | aceite do Jonas no card `t_cbe9c8c2` | `receipt-audit/checkpoints/PILOT-E.json` (revisão 2) + `receipt-audit/pilot_e/*` | operação `partial` **aceita**; dados `partial` |

Contagens conferidas na auditoria do PILOT-E: 6 cards, 22 runs (13 de execução e 9 de
revisão) no snapshot de 03:08, 7 links de dependência com gates de pai satisfeitos, todos
os checkpoints existentes com os artefatos citados presentes, e nenhum run sobreposto no
mesmo card. 27 das 28 verificações centrais passaram; a única que falhou é a de executor
primário único.

## Lacunas conhecidas na linha de base (2026-10-02)

Mantidas como registro histórico daquela etapa; o desfecho está na seção de fechamento.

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
  continua sendo decisão do operador. *(Resolvido em 2026-10-05: Jonas decidiu
  `max_retries` 1→2 nos cards longos, e os cards de execução do piloto foram ajustados.)*

## Fechamento do piloto (2026-10-05)

Fonte primária: `receipt-audit/checkpoints/PILOT-E.json` (revisão 2), com as evidências
em `receipt-audit/pilot_e/` — `evidence_consistency.json`, `data_audit.json`,
`board_sources.json`, `privacy_resume_concurrency.json`, `concurrency_edge_audit.json`,
`checkpoint_validation.json` — e o handoff no comentário do card `t_9b197370`.

**Resultado operacional: `partial`, aceito.**

- Demonstrados: fila durável com execução identificável por card e run; gates de
  dependência satisfeitos em todas as liberações; revisão por perfil funcionando e
  recusando entrega defeituosa (PILOT-A com checkpoint inexistente, PILOT-C com
  contradição nos critérios); checkpoints e hashes origem/cópia/manifesto conferidos;
  retomada sem efeito duplicado no ensaio Q (`effect_count=1`, runs 7 e 8, um arquivo).
- **Falha:** `E-OPS-1` — em 2026-10-02 a sessão TUI do Robotinik
  `20261002_014337_66b171` emitiu `request-changes` de PILOT-B (mensagens 1106/1107,
  exit 0, card roteado ao Knuckles) enquanto o worker de revisão do run 15 ainda
  executava; a tentativa posterior de block do worker foi recusada (1120/1121). Não há
  sobreposição dos intervalos de runs do mesmo card, mas isso não exclui interferência
  fora do worker.
- **Decisão do Jonas (2026-10-05):** aceitar a conclusão operacional parcial, com
  `E-OPS-1` registrado como **exceção documentada**, e tratar o aceite como suficiente
  para **destravar a expansão da política para outros projetos**. O critério de executor
  primário único permanece na política; o aceito é o histórico, não uma reescrita dele.
- **Continua proposta, sem decisão:** conferir sessão e titularidade do run antes de toda
  transição e impedir o Bot Chat de emitir veredito em paralelo ao worker que recebeu a
  revisão.

**Resultado dos dados: `partial`, não coberto pelo aceite.**

- 15 notas e 573 posições nas duas bases (`home_shopper-db` canônico, `preco-pg`
  cruzado), soma de `line_total` 6275.60, zero divergência nos campos de valor
  carregados e nenhuma escrita (`READ ONLY` em transação repeatable read).
- Origem mista: 11 notas/467 linhas em 7 arquivos preservados com hashes iguais entre
  origem, cópia e manifesto; **4 notas/106 linhas reconstruídas** do próprio banco
  `precos` (decisão D2=(c) do `t_799ba50e`), sem prova de identidade independente.
  A reconstrução também perdeu 14 campos de topo e o `observed_code` por item.
- **4 avisos de arredondamento de R$ 0,01** (Sendas, posições 21/26/27/79), quatro
  diferenças entre soma e pago com desconto declarado na fonte e **1 delta de R$ 15,79
  não classificado** (Frigo Carrao). `payment_method` está nulo em 15/15.
- Qualquer painel ou relatório derivado deve declarar `partial`.

**Privacidade.** Guard do repositório: 55 arquivos, nenhum dado pessoal, exit 0, com
controle negativo sintético detectando as quatro formas. Corpos, 18 comentários,
metadados de 22 runs e anexos dos seis cards conferidos — nenhum anexo nem assinatura de
notificação. Dois falsos positivos de CPF eram substrings de hashes SHA-256 e foram
discriminados, preservando os hashes.

**Ressalvas preservadas no fechamento (não desaparecem com o aceite):**

- `E-MODES-1` — 10 arquivos privados fora de `0600`: 7 fontes preservadas em `0777` e
  `inventory.json`, `PILOT-C.json` e `resume.json` em `0664`, todos sob diretórios
  `0700`. A afirmação de normalização geral no comentário do PILOT-D não se sustenta.
  Corrigir sob ownership autorizado ou registrar exceção.
- `E-CP-1` — o checkpoint do PILOT-D omite `completed_steps`/`inputs`/`verification` do
  formato comum, e o `generated_at` (03:05) é posterior ao fim do run 32/revisão 38;
  não serve como hora confiável de execução.
- `E-LIMITS-1` — o ensaio Q prova handoff `needs_input` entre workers e preservação dos
  campos do efeito; **não** prova reboot, crash abrupto nem identidade byte a byte. Não
  houve export integral do Slack nem auditoria de ACL do Windows.
- `E-DOC-1` — este documento e `cards.json` eram snapshots históricos; a consolidação
  foi feita aqui, sem edição de cards.

**Escopo respeitado pelo fechamento:** nenhuma escrita de negócio, nenhum loader, nenhum
ADR alterado, nenhum commit ou push, nenhum card novo, nenhum reinício de gateway, nenhuma
ampliação de perfil/permissão e nenhum anexo fiscal bruto. PILOT-B e PILOT-D não foram
reabertos.

## Histórico

| Data | Mudança |
|---|---|
| 2026-10-02 | Linha de base registrada e seis cards bloqueados criados após aprovação do plano |
| 2026-10-02 | PILOT-A, PILOT-C e PILOT-Q aprovados; PILOT-B entregue e bloqueado por falha de revisão |
| 2026-10-05 | `max_retries` 1→2 nos cards longos, por decisão do Jonas; corpos dos cards normalizados; default dos perfis especialistas trocado para `opencode-go/deepseek-v4.1-flash` |
| 2026-10-05 | PILOT-B (rodada 4) e PILOT-D concluídos e aceitos |
| 2026-10-05 | PILOT-E (run 39) auditou o piloto, achou `E-OPS-1` e bloqueou o card em `needs_input` |
| 2026-10-05 | Jonas aceitou a conclusão operacional parcial e liberou a expansão da política; `t_cbe9c8c2` e `t_9b197370` encerrados |
| 2026-10-05 | Documento consolidado atualizado com o fechamento; ressalvas `E-MODES-1`, `E-CP-1`, `E-LIMITS-1` e `E-DOC-1` preservadas |

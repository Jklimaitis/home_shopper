---
id: HANDOFF-HS-MAINT-20261007-01
revisao: 1
modo: operacional
origem: default
destinatario: robotinik
pedido_origem: "Jonas, 2026-10-07: criar um card para a recriação do container na próxima manutenção, não executar agora."
projeto: home_shopper
checkout: /home/jonask/Projects/home_shopper
nota_canonica: /mnt/c/Users/Jonas/segundo-cerebro/projetos/home-shopper.md
coordenador: robotinik
executor: null
board: home_shopper
card_id: t_7876f2f8
idempotencia: home_shopper:maintenance:compose-labels-wsl
canal_retorno: Kanban home_shopper
prazo: null
limite_runtime: null
limite_tentativas: null
---

# Recriar container na próxima manutenção, preservando o banco

## Objetivo

Na próxima janela de manutenção autorizada, recriar somente o container `home_shopper-db` a partir do Compose do checkout Linux, para atualizar os metadados de criação que ainda citam o checkout Windows retirado de uso. Reutilizar exatamente o volume `home_shopper_pgdata`, sem recriar o banco nem perder dados.

## Decisões e propostas

- Jonas solicitou em 2026-10-07 o registro dessa pendência para uma próxima manutenção. Não há necessidade funcional imediata: a consulta feita nesta conversa confirmou container healthy e Compose desde Linux com 384 produtos.
- Data/janela e executor ainda não definidos. Não inventar agendamento. Robotinik mantém a coordenação; execução somente após confirmação explícita da janela e do escopo pelo Jonas.

## Escopo permitido

Agora: criar e manter o card em espera, consultar fontes e registrar a pendência.
Na janela posteriormente autorizada: backup privado validado; inventário de container, imagem, projeto Compose, volume, schema e dados; recriação do container usando `/home/jonask/Projects/home_shopper/docker-compose.yml` e a identidade Compose `home_shopper`; validação e relatório local. A recriação deve usar a mesma imagem/digest, salvo autorização adicional para atualização.

## Fora de escopo

Não executar agora. Não promover/desbloquear automaticamente por uma liberação informal ou mudança de coluna. Não rodar `down -v`, apagar/prunar volumes, criar volume substituto, carregar fixtures/seeds no canônico, reaplicar schema, repetir loaders, alterar dados/roles/senhas, atualizar PostgreSQL sem escopo adicional ou operar no backup Windows. Não mudar gateways, cron, modelos ou perfis. Sem commit, push, publicação ou deploy adicional. Nunca mostrar `.env`, senhas, hashes de credenciais ou dados fiscais.

## Fontes e estado observado

- `/home/jonask/Projects/home_shopper/docker-compose.yml`.
- `/home/jonask/Projects/home_shopper/docs/operations/2026-10-07-wsl-migration.md` (`MIG-HS-WSL-20261007` r1).
- `/home/jonask/.local/share/home_shopper/migrations/2026-10-07-wsl/review.json`, ressalva R1, e `verification.json` (sem ler dados/segredos nos backups).
- Nota canônica acima. Estado vivo antes da execução futura prevalece sobre este snapshot.
- Container atual `home_shopper-db`, volume nomeado `home_shopper_pgdata`; metadados de criação apontam `/mnt/c/Users/Jonas/Projects/home_shopper`. Isso não significa que o dado dependa da pasta de código.

## Dependências e lacunas

- Janela de manutenção: null.
- Executor: null; Robotinik define o responsável do domínio.
- Autorização de executar naquela janela: pendente. A autorização de criar o card não autoriza a interrupção agora.
- Confirmar ausência de escritores e operações em andamento; manter uma única execução primária.

## Critérios de aceite

1. Dump privado novo produzido e legibilidade validada antes de tocar no container; inventário e fingerprints de schema/dados/volume preservados como baseline da janela.
2. Novo container usa o mesmo projeto Compose e exatamente o volume previamente confirmado `home_shopper_pgdata`; nenhuma migração de dados/DDL/DML/role executada.
3. Labels `com.docker.compose.project.working_dir` e `config_files` apontam respectivamente à raiz Linux e ao Compose nessa raiz, não ao antigo Windows.
4. Saúde, autenticação TCP e consulta via Compose aprovadas; API exercitada por HTTP em processo de ensaio ou no serviço autorizado, sem deixar servidor temporário vivo.
5. Contagens e fingerprints de dados/schema iguais antes/depois. Registrar qualquer diferença e não aceitar silenciosamente um volume vazio/substituto.
6. Plano de retorno definido antes da interrupção; artefatos privados, sem valores secretos em logs/card. Revisão independente e relatório durável local ao término.

## Validação e evidências

Usar `docker inspect` apenas em campos seguros (não imprimir Config.Env), `docker compose -p home_shopper` a partir da raiz Linux e SELECTs em transação READ ONLY. O comando de recriação deve ser confirmado na versão do Compose existente e não conter remoção de volumes. Não confiar só em healthy ou contagem: comparar fingerprints e identidade do volume. O executor limpa qualquer container/processo descartável criado para ensaio.

## Autorizações

- Criação do card e registro documental: aprovados por Jonas nesta conversa, 2026-10-07.
- Execução imediata/recriação/interrupção: não autorizadas.
- Execução futura: condicionada à definição e confirmação explícita da janela/escopo.
- Commit/push/publicação/novos agendamentos: não autorizados.

## Retomada e retorno

Robotinik revisa essa pendência ao organizar a próxima manutenção. Reconsultar card, fontes e efeitos existentes antes de liberar execução. Registrar aceite e evidências no próprio Kanban; sem mensagens adicionais ou novo despacho concorrente. Sem cron ou data automática para essa pendência.

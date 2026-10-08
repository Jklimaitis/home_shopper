# home_shopper: checkout primário no WSL

Registro: `MIG-HS-WSL-20261007`, revisão 1, 2026-10-07.
Autor da decisão: Jonas. Executor desta mudança local: Hermes default.

## Autorização e escopo

Jonas aprovou a consolidação do código e ambiente de desenvolvimento em `/home/jonask/Projects/home_shopper` nesta conversa: "Certo, vamos seguir com isso então!". Isso substitui a escolha de filesystem de 05/10, não as decisões de produto. Foram preservados histórico, branches, alterações locais, banco existente e caminhos de retorno. Não houve commit, push, publicação, novo cron, alteração de modelo, identidade ou gateway.

Durante a validação, os dois `.env` originais e a credencial declarada no container foram recusados pela autenticação TCP canônica. Jonas autorizou separadamente: "Autorizar o alinhamento da credencial e verificar a API". Somente a senha da role PostgreSQL `home_shopper` foi alinhada ao `DB_PASSWORD` já existente no `.env`. O arquivo `.env` permaneceu igual; nenhum valor foi mostrado e nenhum dado ou schema foi alterado por essa correção. A correção de autenticação continua válida também em eventual rollback de filesystem.

## Primário e rollback

- Primário: `/home/jonask/Projects/home_shopper`.
- Explorer: `\\wsl.localhost\Ubuntu\home\jonask\Projects\home_shopper`.
- Windows preservado, não usar para desenvolvimento: `C:\Users\Jonas\Projects\home_shopper_windows_backup_20261007`.
- Árvore Linux parcial anterior e evidências privadas: `/home/jonask/.local/share/home_shopper/migrations/2026-10-07-wsl/`.
- Banco: mesmo container `home_shopper-db` e mesmo volume `home_shopper_pgdata`, no Docker Desktop integrado ao WSL.

O nome de backup Windows foi confirmado por API Windows nativa e `stat` no WSL. A primeira renomeação pelo DrvFS apresentou divergência entre enumeração e lookup; a renomeação nativa para o nome final resolveu a visibilidade. Nenhum arquivo foi apagado.

## Verificação executada

- 35 checkouts (principal + 34 worktrees) preservaram HEAD, branch e alterações anteriores; todas as referências Git mantidas.
- 4238 entradas do checkout original verificadas na cópia; 2815 arquivos não-Git conferidos após o reparo de metadados. A API parcial anterior foi preservada separadamente.
- Os seis registros de projeto e `board.json.default_workdir` apontam ao primário Linux. Não havia tarefas abertas referenciando o primário antigo; corpos e eventos históricos foram preservados.
- `api/database.py` agora carrega `.env` relativo à localização do arquivo, não a um endereço Windows fixo. Teste `tests/test_api_env_path.py`: falha observada antes, passa depois. Suíte Python: 57 testes aprovados.
- HTTP de ensaio: `/` e `/products` retornaram 200, com 384 produtos; processo de ensaio encerrado.
- Reconstrução em container descartável: 17 SQLs + seed de categorias + smoke, 13 blocos `RESULT: PASS`, 96 menções `PASS`, zero erro. Container descartável removido.
- Banco canônico: fingerprints dos dados de 20 tabelas e do schema idênticos antes/depois; identidade do container e volume iguais. Ressalva explícita: a credencial da role foi alterada com autorização separada.
- `docker compose -p home_shopper exec` exercitado desde o diretório Linux, sem `up`, `down` nem recriação do container canônico. Labels de criação do container ainda citam a origem Windows, como histórico; não foram adulteradas.
- Guard do projeto aprovado. Backup custom-format validado por `pg_restore --list`; arquivos privados fora do Git.

## Uso após a mudança

Abra o projeto pelo VS Code conectado ao WSL. Sessões já abertas no caminho antigo devem reabrir o workspace no primário Linux; caminhos históricos não são uma autorização para reativar o backup. O servidor HTTP acima foi somente ensaio, não um serviço permanente.

O dispatcher foi temporariamente impedido de iniciar novos workers mediante o lock nativo exclusivo desta board; nenhum gateway foi reiniciado. O guard foi encerrado e a disponibilidade do lock conferida (`dispatch-resumed.json`). A revisão independente aprovou a migração sem achados bloqueantes. Permanecem os limites declarados: rollback/restore completo não exercitados e labels de criação Compose com origem histórica Windows. A lacuna de logs da suíte Python/guard/RED foi resolvida com saídas de execução em `test-proof.json` e logs associados, sem alterar o produto nem atribuir esses novos testes ao revisor.

## Rollback reversível

1. Reservar uma janela sem escrita e impedir novos workers apenas desta board.
2. Preservar qualquer trabalho novo feito no Linux; não substituí-lo por uma cópia antiga nem executar reset/clean.
3. Recolocar o backup Windows no nome `home_shopper` por renomeação nativa, conferindo o caminho nos dois sistemas.
4. Reparar o Git primário e os vínculos dos worktrees conforme `before.json`; os dois worktrees externos continuam no Linux e precisam de reparo de `.git` para a raiz restaurada.
5. Trocar o primário nos seis projetos e o default_workdir do board por CLI nativa, lendo cada destino de volta.
6. Verificar a API, Compose e fingerprints do banco antes de liberar operação. Não restaurar `state.db`, misturar perfis, recriar volume ou desfazer o alinhamento de senha sem escopo específico.

Os backups SQLite servem como evidência e recuperação de emergência, não como comando para sobrescrever estado vivo posterior. As evidências privadas podem conter `.env` e dados de compras; não publicar nem anexar esses arquivos.

# Restauração definitiva no Proxmox — 2026-10-17

## Resultado

**Backup verificado e dados restaurados em produção, com preservação LGPD e das proteções atuais.**

Autorização explícita de Jonas em 2026-10-17: backup e restauração definitiva do dump no Proxmox, preservando os dois registros LGPD e as políticas de retenção, **sem expurgo ou agendamento**. A execução ocorreu na noite de 17/10 em Brasília; o diretório usa 18/10 por estar datado em UTC no servidor.

Não foram executados deploy da API, `db/024`, criação de credencial, alteração de e-mail, promoção de conta ou restart. O usuário original do snapshot foi preservado e continua vinculado às suas 15 notas, mas ainda sem senha.

## Destino e fonte confirmados

- Host `ubuntu-hermes`, acesso SSH como `hermes` com identidade existente e verificação estrita da chave do host.
- PostgreSQL **16.15 nativo**, banco `home_shopper`, em `127.0.0.1:5432`, data directory `/home/hermes/pgdata`; não é o container WSL.
- Ferramentas nativas em `/home/hermes/pg16/usr/lib/postgresql/16/bin`, com `LD_LIBRARY_PATH=/home/hermes/pg16/usr/lib/x86_64-linux-gnu` somente nos subprocessos da operação. Nada foi instalado nem alterado na configuração persistida.
- Dump `/home/hermes/hs-restore/home_shopper_canonico.dump`, **287.666 bytes**, SHA-256 `81b97c306c754020bf3cfe126f8b93c40a110f06ce14332cc6aaf9d8775b6615`, igual ao snapshot ensaiado.
- Pré-flight: 21 tabelas públicas; somente `data_erasure_requests=2` e `retention_policy=7` tinham linhas. Nenhuma sessão concorrente ativa foi encontrada na medição inicial. O processo da API estava ativo; uma alteração preexistente em `docs/DECISIONS.md` foi preservada.

## Backup e teste de rollback

Backup custom criado por `pg_dump`, arquivo privado **0600**:

`/home/hermes/hs-restore/restore_20261018_010727/pre-restore.dump`

- Tamanho: **130.975 bytes**.
- SHA-256: `35507c1d71be97b0b3c5d1de787f0f2d3e7050bc224a1115aea5bfb41be50cd9`.
- TOC validado por `pg_restore --list`.
- Restaurado efetivamente em base temporária; as 21 tabelas, registros LGPD e políticas coincidiram com o destino anterior, incluindo fingerprints e campos dos registros preservados.
- O backup continua no servidor, fora do Git, junto às evidências privadas. Não é backup contínuo nem cópia off-site. Não foi necessário acioná-lo para desfazer produção.

## Por que a restauração foi somente de dados

A comparação real de schemas encontrou que o dump é anterior ao endurecimento RLS aplicado no servidor. Uma substituição integral de schema reverteria essa proteção.

O caminho executado foi **data-only**, mantendo o schema/roles/ACL do destino, e não `--clean`:

- colunas de origem logicamente compatíveis; posições físicas diferentes decorrentes de evolução do schema não foram tratadas como perda de dados;
- definições das constraints equivalentes, embora os nomes de PK/FK de `user_credentials` diferissem;
- coluna adicional nullable `staging_receipts.issued_at` mantida no destino, sem inventar valor ausente no snapshot;
- as **9 tabelas com RLS e FORCE RLS** do destino permaneceram protegidas;
- TOC de dados excluiu explicitamente **somente** `data_erasure_requests` e `retention_policy`; essas duas tabelas não foram apagadas nem reimportadas.

A restauração em referência temporária repetiu a busca pelos UUIDs/e-mails disponíveis dos titulares apagados em todas as tabelas/JSON do snapshot: **zero correspondências**. Esse resultado continua limitado aos identificadores disponíveis; não é garantia universal de identidade por informações ausentes.

## Execução atômica e ensaio do plano exato

1. Backup restaurado em base temporária de verificação.
2. Snapshot importado em referência temporária para comparação independente.
3. Plano de dados executado sobre um clone do backup, não sobre uma aproximação do destino.
4. O primeiro ensaio abortou numa verificação sem qualificação de schema, após o restore limpar o `search_path`; a comparação posterior comprovou rollback dos dados. O verificador passou a usar `public.staging_receipts`, e o plano corrigido foi novamente ensaiado com sucesso antes de qualquer carga em produção.
5. O mesmo plano, conferido por SHA-256, foi aplicado em produção por `psql --single-transaction --set ON_ERROR_STOP=1`.

O plano usa locks exclusivos nas tabelas, lock consultivo da operação, limites de espera/execução, conferência dos fingerprints anteriores **depois** da aquisição dos locks, e asserções de resultado antes do COMMIT. O carregamento usa as listas explícitas de colunas do COPY.

Triggers foram desabilitados apenas para a carga via mecanismo nativo do restore e reabilitados na mesma transação; seus estados finais foram comparados ao estado anterior. **29 relações de chave estrangeira** tiveram ausência de órfãos verificada explicitamente antes do COMMIT, além de contagens/fingerprints e preservação de RLS.

SHA-256 do plano efetivamente ensaiado/aplicado:

`7ec20d3f9634cb6f7b5b35497ca7b2d03d16658643fe0c88d7ca81d2d402a2b1`

Não publicar o SQL bruto: ele contém dados do snapshot.

## Verificação após COMMIT

Contagens relidas no alvo exato, em novas conexões:

| Tabela | Linhas |
|---|---:|
| users | 1 |
| user_credentials | 0 |
| products | 384 |
| presentations | 384 |
| presentation_identifiers | 129 |
| presentation_sources | 393 |
| stores | 7 |
| purchase_notes | 15 |
| line_items | 573 |
| price_refs | 480 |
| audit_log | 605 |
| data_erasure_requests | 2 |
| retention_policy | 7 |

As 21 tabelas foram conferidas. Todos os dados de negócio/auditoria coincidiram com a referência por contagem e fingerprint de registros completos em JSONB canônico, preservando os UUIDs/FKs. A projeção considera a coluna adicional do destino; não depende apenas das somas.

Os **2 registros LGPD e 7 políticas permaneceram iguais campo a campo**, incluindo identificadores, datas, estado e conteúdo. Todas as 15 notas continuam associadas ao único usuário original. Não houve transferência para um novo usuário de testes.

Também foram conferidos:

- schema, constraints e estados dos triggers idênticos aos anteriores;
- `hs_app` continua sem superuser/BYPASSRLS;
- hashes de `.env`, código da API e `docs/DECISIONS.md` idênticos;
- mesmo PID da API, sem restart;
- `/docs`: HTTP 200;
- `/products`: HTTP 200 com 384 itens;
- `/stores`: HTTP 200 com 7 itens;
- `app.login_credential(text)` continua ausente: `db/024` não foi aplicada.

Uma leitura independente posterior repetiu a conferência dos fingerprints e do backup e confirmou o resultado.

## Limpeza e evidências

As três bases temporárias exclusivas (`backup`, `ref`, `trial`) foram removidas após a verificação, sem `FORCE` e somente sem conexões em uso; ausência relida no catálogo. O banco de desenvolvimento WSL não foi tocado. Backup original, dump de entrada e evidência privada foram mantidos.

- Evidência principal no servidor: `/home/hermes/hs-restore/restore_20261018_010727/` (privada).
- Resultado sanitizado local: `~/.local/share/home_shopper/restores/2026-10-17-proxmox/verified-result.json`.

## Pendências separadas

- Integrar e implantar, com autorização própria, a rota corrigida e `db/024` na ordem validada.
- Provisionar a conta pessoal preservando seu UUID: e-mail real e senha digitados por Jonas no terminal; configurar Admin do catálogo sem superuser PostgreSQL.
- Criar a identidade sintética `jonas@example.com` separadamente apenas para o ambiente de testes, sem herdar o histórico pessoal.
- Nenhum expurgo, cron ou agendamento foi criado. Esses pontos não são implicitamente autorizados pela conclusão da restauração.

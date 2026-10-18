# TASK-COM-023 — validação da integração da comunicação

Data: 2026-10-18. Executor: Knuckles. Autorização: `t_7c555e63`
(`TASK-DEC-COM-023`); integração: `t_4b155ed6` (`TASK-COM-023`).

## Origem e resolução dos conflitos previstos

Base: `origin/main` em `d9b6fa74fa7d03d3ad29f62c5766b0312eeabe56`.
Origem autorizada: `home_shopper/night-comunicacao-fatia1-20261017`,
`7f73117ab338005712ad32b763f89fc7903a8d18`.

Os cinco arquivos novos foram extraídos exatamente desse commit:

- `db/023_comunicacao_alertas.sql`;
- `services/alerts.py`;
- `scripts/raise_alerts.py`;
- `tests/test_alerts.py`;
- `docs/superpowers/specs/2026-10-05-alertas-e-resumo-de-mercado.md`.

A previsão de conflitos de login foi superada pelo commit `8571ec0`, que já
extraiu o fix isolado. A comparação da origem com a main não tem diferença em
`api/main.py`, `tests/test_api_security.py`, `tests/test_api_login_rls.py` ou
`db/024_login_credential.sql`. Os quatro permanecem sem alteração nesta entrega.
Não foi feito cherry-pick cego nem merge que substituísse documentos operacionais.

`docs/DECISIONS.md` preserva integralmente o registro ratificado de produto de
2026-10-17, ausente na branch de origem. A única adição é a nota de integração,
com links e delimitação de escopo; não altera requisitos de produto.

## Migração sobre dados reais, em banco descartável

Fonte: banco local canônico `home_shopper-db`, consultado apenas por SELECT e
`pg_dump` (leitura). Não é o servidor de produção. O dump foi transmitido por
pipe para um container PostgreSQL 16-alpine exclusivo deste card, sem gravar dump
com dados pessoais no repositório ou nas evidências. Nenhuma credencial foi
procurada em arquivos locais. A cópia não continha credenciais de usuário.

Destino: container `hs-com023-t4b155ed6`, banco `hs_real_com023`, porta dinâmica
publicada apenas em `127.0.0.1`. Este banco não é usado pelos testes destrutivos.

Antes e depois de aplicar `db/023`:

| Dado real | Quantidade preservada |
|---|---:|
| `purchase_notes` | 15 |
| `line_items` | 573 |
| `price_refs` | 480 |

`db/023` terminou com COMMIT e:

    RESULT: PASS -- price_alerts (3 colunas + unique), 3 views com security_invoker, SELECT para hs_app

A aplicação repetida também passou, comprovando a reaplicação idempotente nesta
base. `db/024` passou no clone, onde ainda não existia. Como o dump de ensaio
omite ACLs, as concessões/policies de `db/020` foram reaplicadas somente no clone
antes da prova efetiva com `SET ROLE hs_app`.

Validação independente em Python sobre as 480 observações reais:

- 480/480 linhas de `v_price_movements` coincidem com cálculo independente de
  anterior, gap, variação Decimal, classe e número de amostras em `[R-29, R]`;
- cobertura: 384 produtos observados, 8 comparáveis em duas ou mais lojas,
  2 comparáveis frescos, razão `0.0208`, estado `INSUFFICIENT`;
- `raise_all(..., dry_run=True)`: zero candidatos, planejados e inseridos;
  contagem de alertas preservada;
- como `hs_app`, o titular real vê suas 480 linhas; identidade diferente e
  identidade ausente veem zero linhas em cada uma das três views. Sem bypass RLS.

Não se fabricou movimento real para obter alerta: a prova de inserção/dedup usa
fixtures sintéticas da suíte, separadas desse clone.

## Cadeia completa e regressão

Quatro outros bancos descartáveis, todos em PostgreSQL 16 no container do card:
um para smoke/RLS e três para os DSNs de ingestão, consolidação e catálogo.
Todos receberam `db/*.sql` em ordem e o seed de categorias usado pela CI.

Resultados locais, Python 3.14.4:

| Gate | Resultado |
|---|---|
| Suíte completa `unittest discover -s tests -p 'test_*.py' -v` | 297/297, OK, zero skips |
| Login real com `hs_app` e RLS (`test_api_login_rls.py`) | Incluído nos 297, verde |
| `test_alerts.py` | Incluído nos 297, verde |
| `smoke_test.sql` | Gate de ao menos 5 blocos e 20 menções PASS atendido, sem FAIL |
| RLS hardening | 6 asserções PASS |
| RLS isolation | 45 asserções PASS |
| RLS mutation | 9 asserções PASS |
| Órfãos, em banco separado dos fixtures de RLS | 49/49 PASS |
| Constraints nomeadas | Nenhuma fora da convenção |
| Guard de dados sensíveis | PASS |

A primeira execução do harness local colocou fixtures RLS no banco de ingestão,
ao contrário da topologia da CI, e reprovou quatro contagens absolutas no teste
de órfãos (45/49). O harness foi corrigido para isolar os bancos como na CI;
repetição em bancos novos passou 49/49. Não houve alteração de código ou teste
de domínio para contornar essa falha de preparação.

Os scripts do ensaio e logs sanitizados são anexados ao card. Dados reais não
são anexados, publicados nem mantidos após a remoção do container de ensaio.

## Publicação e limite operacional

A publicação usa branch/worktree exclusivo, CI de PR antes da integração e CI
no SHA efetivo da main depois. URLs e SHAs finais ficam no handoff do card,
permitindo registrar a própria execução sem criar uma cadeia infinita de
commits apenas para inserir o resultado da CI deste documento.

Sem `reset`, `stash` ou push forçado. Nenhuma migração no canônico local e nenhum
deploy no servidor de produção. Não há envio de e-mail, opt-in novo, cesta ou
`BEST_PRICE` nesta fatia. As quatro rotas de leitura do card `t_b9da58a8` são uma
entrega distinta; não foram incorporadas implicitamente aqui.

# Ensaio isolado de restauração e expurgo — 2026-10-17

## Resultado e autorização

**APROVADO no escopo de ensaio. Produção não foi alterada.**

Jonas autorizou restauração/expurgo somente em ambiente isolado, preservando a trilha LGPD. Registro: [DEC-HS-PRODUTO-ENSAIO-20261017-01 r1](../decisions/2026-10-17-produto-e-ensaio-isolado.md). Execução direta pelo Hermes default WSL; nenhum agente paralelo ou worker foi acionado no servidor.

O resultado não autoriza migration, restore, deploy, expurgo nem agendamento em produção. A correção de login `db/024` não foi aplicada ao Proxmox nem homologada como parte deste ensaio; ela continua sendo uma etapa separada de integração/deploy.

## Isolamento e proveniência

- PostgreSQL **16** descartável, container `hs_rehearsal_20261017_210712`, com label exclusiva, rede `none` e **nenhuma porta publicada**.
- Bancos internos: `restore_ref` (referência do dump), `restore_candidate` (ensaio de preservação) e `purge_trial` (fixtures de expurgo). Separados do `home_shopper-db` de desenvolvimento e do PostgreSQL nativo no Proxmox.
- Dump original: `home_shopper_canonico.dump`, custom format, **287.666 bytes**; SHA-256 `81b97c306c754020bf3cfe126f8b93c40a110f06ce14332cc6aaf9d8775b6615`. Formato conferido por `pg_restore --list` antes da importação.
- Restore real com `pg_restore --single-transaction --exit-on-error`, sem `--clean`; role proprietária compatível com a origem. Sem supressão indiscriminada de proprietário/ACL.
- Evidências e scripts de reprodução privados em `~/.local/share/home_shopper/rehearsals/hs_rehearsal_20261017_210712/`. Não versionar exports de registros LGPD, logs privados, dumps ou dados pessoais. Raiz privada 0700; arquivos gerados com umask 077.

## Restauração e integridade

`pg_restore` terminou com **exit 0**. Contagens verificadas no snapshot importado:

| Tabela | Linhas |
|---|---:|
| products | 384 |
| purchase_notes | 15 |
| line_items | 573 |
| stores | 7 |
| price_refs | 480 |
| users | 1 |
| data_erasure_requests | 0 |
| retention_policy | 7 |

O candidato foi clonado da referência e comparado por contagem e fingerprint de multiset dos registros completos de **todas as 21 tabelas públicas**. A restauração preserva UUIDs do dump, portanto eles não foram recriados pelo processo. Depois da preservação dos dados exclusivos do destino, todas as outras tabelas continuaram com os mesmos fingerprints.

### Preservação e risco de reintrodução

Produção foi acessada exclusivamente por transações **READ ONLY**. Uma cópia privada de seus **2 registros de exclusão executada** e **7 políticas de retenção** foi usada no candidato:

- os dois registros de exclusão foram preservados **campo a campo**, sem modificar seus estados/datas;
- as sete políticas do destino foram preservadas **campo a campo**; os campos de regra de negócio também eram equivalentes aos do snapshot (IDs/datas operacionais podem diferir e não foram descartados do destino);
- comparação por UUID e por e-mail normalizado disponível: **zero linhas correspondentes aos titulares apagados** no snapshot;
- busca literal dos mesmos identificadores em todas as 21 tabelas, incluindo JSON de auditoria: **zero correspondências**.

**Limite:** zero correspondências nos identificadores disponíveis não é garantia universal de ausência de dados pessoais da mesma pessoa sob outras identidades, nem dispensa nova verificação se o dump ou os registros do destino mudarem. Copiar apenas a tabela de exclusões continua não sendo proteção suficiente contra reintrodução.

## Expurgo real: 26/26 verificações aprovadas

Os scripts existentes foram executados de verdade, sem alteração de implementação, contra `purge_trial`. Os casos são **fixtures sintéticas**, não resultados inventados nem dados reais rotulados como teste.

### `scripts/purge_expired.py`

- Dry-run não alterou nenhuma tabela.
- Dois payloads de auditoria vencidos (antes/depois) ficaram NULL, mantendo a linha de auditoria.
- Payloads recentes permaneceram intactos.
- E-mail de exclusão executada vencida ficou NULL, mantendo o registro de execução.
- E-mail recente e pedido ainda não executado foram preservados.
- Os dois registros copiados de produção continuaram idênticos.
- Segunda execução: nenhuma mudança de tabela nem de `last_purged_at`.

### `scripts/purge_coupon_image.py`

- Arquivos exclusivamente sintéticos em pasta privada do ensaio; nenhum arquivo real de cupom foi copiado ou apagado.
- Imagem vencida e imagem com staging `DONE` foram removidas; caminhos ficaram NULL.
- Imagem recente em `PENDING` permaneceu intacta.
- Caminho de arquivo já ausente foi reconciliado, com evento indicando `file_existed=false`.
- Arquivo fora da raiz permitida e symlink que escapava da raiz foram **recusados**, sem apagar o alvo nem zerar seus caminhos.
- Eventos de auditoria preservaram o fato sem gravar o caminho original.
- Segunda execução não gerou mudanças adicionais.

O script de arquivos retornou **exit 1 esperado** nos cenários com duas recusas deliberadas de contenção. Não é um erro omitido nem uma execução integralmente exit 0. O verificador exigiu esse exit e confirmou os arquivos/linhas preservados. O runner completo terminou exit 0, com **26 PASS e 0 FAIL**.

## Produção e limpeza

Comparação somente de leitura antes/depois:

- contagens e fingerprints das **21 tabelas públicas de produção idênticos**;
- registros LGPD e políticas idênticos;
- HEAD, hashes de `.env`, código da API e `docs/DECISIONS.md` idênticos; PID da API idêntico;
- não houve comando de escrita/DDL, restart ou alteração de arquivo em produção;
- container de desenvolvimento manteve identidade e horário de início; não foi usado como ambiente do ensaio.

O container exclusivo foi parado e sua **ausência foi relida**. As bases descartáveis e seu volume anônimo foram removidos com o container `--rm`; os arquivos sintéticos e a cópia local temporária do dump foram removidos. O dump original permaneceu com hash idêntico. Evidências sanitizadas de conclusão: `restore-verification.json`, `purge-verification.json` e `final-verification.json` na pasta privada indicada.

## Próxima etapa proposta, não executada

Planejar a integração da correção de login e a implantação/restauração definitivas com backup, janela, reconciliação LGPD/retention, ordem de migrations e teste de autenticação com conta válida. Novo dump, nova exclusão ou alteração concorrente exige refazer o pré-flight. Nenhum agendamento foi criado.

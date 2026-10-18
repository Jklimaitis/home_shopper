# Implantação restrita do login no Proxmox — 2026-10-17

## Fechamento Git autorizado e conferido — 2026-10-17, noite

- Integração funcional na `main`: `8571ec00207d94cfe62e931aeadfbfb058f5dabf`. Extraídos somente `api/main.py`, `db/024_login_credential.sql`, `tests/test_api_login_rls.py` e `tests/test_api_security.py` da origem já homologada. **`db/023` e o restante da branch de comunicação não foram incorporados.**
- Suíte completa local no Python 3.14.4: **272 testes, nenhuma falha/erro/pulado**, com PostgreSQL descartável próprio; container removido. Na CI com Python 3.12, o mesmo commit passou nos **3 jobs**, incluindo **272 testes declarados/executados sem pulados**, guard e schema/domínio/RLS. Evidência: [checks do commit 8571ec0](https://github.com/Jklimaitis/home_shopper/commit/8571ec0/checks).
- `main` publicada e commit remoto relido. Servidor avançado por fast-forward, sem novo commit independente, reset ou stash; árvore limpa. Código de login entregue idêntico ao que já estava ativo, sem migration adicional ou restart da API.
- A edição anterior de `docs/DECISIONS.md` já estava integralmente preservada na `main` do WSL. Antes do alinhamento foi conferido que o documento inteiro do servidor é prefixo do documento alvo, além de backup privado. Adoção do alvo manteve todo o conteúdo anterior.
- Releitura de produção: **21 tabelas idênticas** ao início do fechamento, `.env` idêntico e **mesmo PID da API**, catálogo HTTP 200. Conta pessoal e credencial permanecem intactas. Backup/evidência privados em `git-align-20261018T021626Z/`, sob o diretório da implantação.

As seções anteriores de implantação sem push são checkpoints históricos. Este fechamento publica os registros e integra o recorte do login; não implanta comunicação nem cria consumidores sintéticos em produção.

## Provisionamento pessoal concluído — 2026-10-17, noite

Jonas executou o comando no seu terminal e informou somente as mensagens de sucesso. Readback independente por SSH confirmou o estado privado **`complete`**: login HTTP 200, sujeito original preservado, permissão de Admin do catálogo e acesso ao histórico verificados pelo procedimento. Nenhum e-mail real, senha, hash ou token foi solicitado pelo chat ou incluído neste relatório.

- Produção: **1 usuário original, 1 credencial, 15 notas, 573 itens e 480 referências**. Troca do e-mail de exemplo conferida apenas por comparação booleana, sem recuperar o novo valor.
- Comparação integral com o checkpoint anterior ao deploy: mudanças somente em `users` e `user_credentials`; **19 tabelas restantes idênticas**, incluindo 2 registros de exclusão e 7 políticas.
- API ativa; catálogo HTTP 200 com 384 produtos; `hs_app` sem superuser/BYPASSRLS; RLS/FORCE RLS em 9 tabelas.
- Allowlist contém a identidade aprovada; `.env` 0600, demais settings/segredos preservados; documento preexistente intacto.
- Nenhum usuário sintético novo em produção. Não repetir o cadastro nem transformar a conta pessoal em fixture automática/destrutiva. Navegação pela interface não foi testada nesta etapa.

Os estados pendentes abaixo registram a entrega anterior à entrada privada, não o estado atual.

## Autorização e recorte

Jonas autorizou backup, aplicação de `db/024`, troca somente da rota de login já testada e restart/verificação da API. A edição preexistente de `docs/DECISIONS.md`, os dados restaurados e os segredos existentes deveriam permanecer intactos.

O provisionamento da conta pessoal será concluído pelo operador no terminal privado, preservando seu identificador e histórico. Não houve expurgo, agendamento, troca de segredo, concessão de superuser ou implantação das migrações de comunicação.

## Artefatos e runtime

- Origem da correção: commit `7f73117ab338005712ad32b763f89fc7903a8d18`.
- Arquivos de produção entregues: `api/main.py` e `db/024_login_credential.sql`, iguais aos bytes do commit fixado. `api/auth.py` e `api/database.py` já correspondiam à origem e não foram trocados.
- Python do venv real da API: **3.12.3**; PostgreSQL nativo: **16.15**.
- Evidência privada no servidor: `/home/hermes/hs-login-deploy/20261018T013431Z/`. O nome registra UTC de 18/10; a execução ocorreu em 17/10 BRT.
- Backup anterior à implantação: `before-deploy/database.dump`, **315.863 bytes**, com TOC validado; cópias privadas de código, unit, `.env` e documento preexistente. Não publicar o diretório bruto.

## Provas executadas

| Escopo | Resultado |
|---|---|
| Matriz código antigo/novo × schema, HTTP/RLS/JWT em cluster isolado | **31/31** checks |
| Testes existentes de login com banco real | **5/5**, nenhum pulado |
| Regressões ASGI de segurança | **44/44**, nenhuma pulada |
| Procedimento administrativo, incluindo fluxo completo e HTTP real isolado | **12/12**, nenhum pulado |
| Produção após migration, ativação e limpeza | API ativa; catálogo HTTP 200 com 384 produtos |
| Login de usuário inexistente em produção | HTTP 401 genérico, sem erro de função/permissão |
| Caminho restrito `hs_app` | Função acessível; credenciais continuam filtradas sem identidade |
| Função de login | SECURITY DEFINER, `search_path` fixo, EXECUTE para `hs_app`, sem EXECUTE para PUBLIC |
| Dados antes/depois | **21 tabelas** com contagens e fingerprints idênticos |
| Arquivos protegidos | `.env`, `docs/DECISIONS.md`, `api/auth.py`, `api/database.py` idênticos |

Os testes do runtime rodaram com o executável da API, em **outro cluster físico PostgreSQL**, com PGDATA próprio e porta loopback efêmera. Não se usou o cluster de produção para testes que alteram roles. O backup também foi restaurado nesse ambiente isolado para o ensaio administrativo; a identidade de fixture foi substituída por uma identidade sintética antes do ensaio estendido. A tentativa inicial de reassociação da fixture foi recusada pela proteção de imutabilidade das notas e revertida; nenhuma proteção de produção foi alterada. O cluster de ensaio foi parado e seus arquivos removidos, com ausência conferida.

## Procedimento administrativo preparado

- Fonte local: `scripts/provision_owner.py`.
- Cópia ensaiada no servidor: `provision_owner.py` no diretório privado da implantação; configuração alvo privada em `owner-config.json` (0600).
- Host, usuário Linux, database, UUID confirmado e quantidade esperada de notas fixados na configuração privada; não registrar o UUID nem o e-mail real neste relatório.
- E-mail e senha com confirmação, ambos em prompts sem eco. Execução não interativa recusada antes de abrir a configuração.
- Hash pelo módulo e pepper reais do destino; UPDATE limitado ao UUID aprovado, INSERT da primeira credencial em transação; sobrescrita de credencial existente recusada.
- Preserva as notas e demais vínculos. Prepara somente a allowlist de Admin do catálogo, mantendo os outros settings. Não altera o papel PostgreSQL da API.
- Após o COMMIT, reinicia a API e verifica login HTTP 200, sujeito do token, perfil, autorização de catálogo por requisição inválida sem escrita e acesso às referências do próprio titular. Nenhum produto ou compra é criado pelo smoke.
- Erro antes do COMMIT tenta rollback e restaura o ambiente se necessário. COMMIT solicitado ou confirmado seguido de falha fica pendente de conferência: não recomenda repetir nem afirma que nada foi gravado.
- A senha não é argumento, variável de shell, arquivo de entrada ou log; não se imprime senha, hash ou token.

## Estado na entrega ao operador

**Implantação da correção concluída; provisionamento pessoal ainda pendente.** A leitura final de produção manteve 1 usuário, **0 credenciais**, 15 notas e os mesmos dados. E-mail real/senha não foram recebidos. O estado privado da operação é `awaiting_private_input`, distinto do resultado completo do ensaio sintético.

A conta de consumidor para testes não foi criada em produção. O login positivo da conta pessoal e sua permissão Admin só poderão ser declarados após a execução interativa e o readback correspondente.

## Git e limites

O recorte foi aplicado sem pull, checkout, stash, commit ou descarte no servidor. O HEAD anterior permanece; os dois arquivos entregues são uma implantação parcial rastreada pelo manifesto privado e pelo commit de origem, não um merge da branch de comunicação. A modificação local anterior do documento permanece preservada. Nenhum push foi executado nesta implantação.

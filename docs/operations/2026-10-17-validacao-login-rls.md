# Validação isolada da correção de login — 2026-10-17

## Veredito

**Correção aprovada no ambiente isolado:** commit `7f73117ab338005712ad32b763f89fc7903a8d18`, branch `home_shopper/night-comunicacao-fatia1-20261017`.

- **31/31 verificações** independentes de HTTP, JWT, implantação parcial e RLS.
- **49 testes existentes**, 0 falhas, 0 erros, 0 pulados: 5 em `test_api_login_rls.py` e 44 em `test_api_security.py`.
- Nenhuma alteração no código do produto, no banco de desenvolvimento ou em produção. Nenhum acesso ao servidor foi necessário nesta etapa.
- Não houve merge, push, deploy, restauração definitiva ou migration em produção. A validação não concede essas autorizações.

## Ambiente e reprodução

Jonas autorizou validar a correção do login após o ensaio de restauração/expurgo. Cópias extraídas com `git archive` dos commits fixados, sem modificar o worktree de implementação:

- **Antigo:** `dc48576`, rota com consulta direta a `user_credentials`.
- **Corrigido:** `7f73117`, rota que usa `app.login_credential(text)` de `db/024`.

PostgreSQL 16 descartável exclusivo `hs_login_20261017_212842`, banco `hs_ingest_test_login`, com `db/001–023` aplicadas antes do RED e `db/024` aplicada depois, somente nesse banco. Porta PostgreSQL efêmera vinculada exclusivamente a `127.0.0.1`. Instâncias uvicorn reais, também em loopback/portas efêmeras, com requests HTTP via biblioteca padrão do Python; sem mock de banco nesse percurso.

Contas e dados exclusivamente sintéticos: dois titulares com credenciais e referências de preço distintas e um usuário sem credencial. JWT secret, pepper e senhas da prova foram gerados para o ensaio; não foram copiados de `.env` privado nem expostos no relatório. O carregador real `api/database.py` e o `auth.py` do commit foram usados. A conexão da aplicação foi confirmada como `hs_app`, `NOSUPERUSER`, sem `BYPASSRLS`.

**Limite de autenticação PostgreSQL:** a instância descartável utilizou `trust` para a conexão de teste. Isso não homologa senha do papel, TLS ou `pg_hba.conf` de produção; o objetivo é validar a autenticação de usuário da API e seu comportamento sob RLS.

## RED → GREEN e ordem de implantação

| Combinação exercitada por HTTP | Resultado observado |
|---|---|
| Código antigo + schema até `db/023`, conta existente e senha correta | **401** — reprodução do defeito |
| Código novo sem `db/024` | **500** — a função necessária não existe |
| Apenas `db/024`, mantendo código antigo | **401** — a rota continua lendo a tabela diretamente |
| `db/024` + código novo, conta/senha válidas | **200**, access/refresh tokens válidos |

Os resultados 401/500 das combinações incompletas são evidências esperadas do ensaio, **não** cenários aprovados para produção. Implantar as duas partes de forma coordenada: migration antes de ativar a rota nova, com backup, janela, validação de privilégios e rollback definidos.

## Segurança e comportamento conferidos

- Login válido de A e B emite JWTs verificáveis, com `sub` correto e tipos access/refresh distintos.
- E-mail com maiúsculas e espaços nas pontas é aceito.
- Senha errada, e-mail inexistente e conta sem credencial retornam o mesmo **401**, sem revelar qual condição ocorreu.
- E-mail com formato de tentativa de SQL injection não autentica.
- Senha vazia, ausente ou de tipo inválido retorna **422 sanitizado**, sem eco do dado.
- `/users` autenticado retorna somente o próprio titular.
- `/price_refs` retorna uma referência real da fixture de cada titular, sem linha do outro; a prova não depende de coleções vazias.
- Sem token, token adulterado, token expirado e refresh usado como access são recusados com **401**.
- A tabela `user_credentials` continua invisível sem identidade, inclusive depois de logins bem-sucedidos; com contexto A/B, só a própria credencial fica visível.
- Nova conexão sem titular não enxerga referências privadas.
- `app.login_credential` é `SECURITY DEFINER`, com `search_path=public, pg_temp` e dono capaz de consultar as credenciais; `PUBLIC` não tem `EXECUTE`, enquanto `hs_app` tem.

Os 44 testes de `test_api_security.py` são regressões ASGI com stubs; os 5 de `test_api_login_rls.py` usam banco real. São complementares às 31 verificações independentes com HTTP/TCP e banco real, não substitutos delas. Não foi repetida a suíte completa do projeto nesta validação focada.

## Integridade dos artefatos e limpeza

Os quatro arquivos centrais extraídos (`api/main.py`, `api/auth.py`, `api/database.py`, `db/024_login_credential.sql`) foram comparados byte a byte com os blobs do commit fixado depois dos testes: nenhuma mudança.

Todos os processos uvicorn iniciados pelo ensaio foram encerrados. Container e volume anônimo exclusivo removidos e respectivas ausências relidas. O container de desenvolvimento manteve ID e horário de início; não foi utilizado para testes.

Evidência privada, scripts e logs:

`~/.local/share/home_shopper/validations/hs_login_20261017_212842/`

Resultados estruturados: `http-verification.json`, `suite-verification.json`, `final-verification.json`. Não anexar o diretório bruto automaticamente; este relatório é a versão sanitizada para leitura.

## O que falta antes de produção

1. Definir e autorizar a integração/deploy da correção, com backup e ordem de migration/código.
2. Garantir existência de conta **e credencial** válidas no destino; a leitura anterior do servidor encontrou ambas vazias.
3. Se forem restaurados hashes existentes, conferir compatibilidade do `AUTH_PEPPER` original com o destino, sem expor ou trocar segredos por tentativa. Este ensaio usou credenciais sintéticas e não validou uma senha pessoal nem os hashes do snapshot.
4. Executar smoke pós-deploy no destino autorizado, incluindo login e isolamento. Não tratar aprovação isolada como prova de que o login em produção já funciona.

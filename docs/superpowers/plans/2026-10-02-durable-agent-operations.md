# Operação durável dos agentes no home_shopper Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implantar e verificar o Kanban nativo com workers identificáveis, fontes preservadas, revisão e retomada, usando a conciliação da carga do home_shopper como piloto sem alteração de dados de negócio.

**Architecture:** O gateway WSL existente despacha workers dos perfis originais em um quadro `home_shopper`. Os cards são criados bloqueados, com dependências já declaradas, e liberados por etapa após verificação. Robotinik coordena a revisão; Hermes verifica as evidências antes de liberar dependentes e audita o resultado final.

**Tech Stack:** Hermes CLI e toolset Kanban nativos, SQLite do quadro, Python 3 para verificações e manifests, PostgreSQL 16 no container existente `preco-pg`, WSL Ubuntu.

**Spec:** `docs/superpowers/specs/2026-10-02-durable-agent-operations-design.md`.

**Estado:** plano escrito para revisão. O desenho foi aprovado por Jonas nesta conversa, após esclarecer Sonic e Shadow. A aprovação do desenho permite preparar este plano; cards e workers ainda não foram criados.

## Global Constraints

- Hermes home executor: `/home/jonask/.hermes`; quadro: `home_shopper`.
- Checkout de leitura: `/mnt/c/Users/Jonas/Projects/home_shopper`. Preservar todas as alterações staged e untracked; sem stash, reset, limpeza ou commit coletivo.
- Consultas ao PostgreSQL somente em transações `READ ONLY`; sem DML/DDL, loader, migrations ou testes que escrevam fixtures no banco existente.
- Limites por card: `--max-runtime 30m`, `--max-retries 1`, `--completion-contract local-only`. Não usar `--goal`, override de modelo ou provedor.
- Fontes e checkpoints privados em `/home/jonask/.local/share/home_shopper/private/receipt-audit/`, fora do Git e de scratch; preservar os originais.
- CPF, chaves fiscais, URLs de consulta e segredos ficam fora dos relatórios, comentários, resultados e anexos do quadro. Anexar somente documentos sanitizados.
- Sem alteração de perfis, modelos, credenciais, aprovação de comandos, toolsets de Bot Chat, cron, autostart ou serviços do Hermes nesta implantação.
- Um único executor por card. Chat e Slack comunicam; não disparam outra execução do mesmo trabalho.
- Shadow mantém frontend/design/UX, sem card de implementação neste piloto de banco. Sonic executa preparação e diagnóstico; não substitui Robotinik na coordenação geral.
- Commit, push, PR, deploy, correção da carga e expansão a outros projetos continuam exigindo autorização própria.
- Nenhum processo continua durante o desligamento da máquina. Retomada depende do quadro, dos checkpoints e da conferência dos efeitos anteriores.

## Review Focus

1. Interrupção durante a criação do grafo: retomada reutiliza os mesmos IDs e não libera um grafo incompleto. Teste na Tarefa 1.
2. Mesmo número de compras com fontes diferentes: cobertura é conferida por nota e seleção do loader, não apenas pelo total. Teste na Tarefa 3.
3. Produtos ou descrições repetidos: linhas distintas da nota são preservadas; contagem não usa deduplicação por produto. Teste na Tarefa 4.
4. Entrega que contém referência fiscal em nome de arquivo, comentário ou anexo: publicar apenas aliases e agregados sanitizados. Testes nas Tarefas 1 e 5.
5. Reinício ou bloqueio após checkpoint: a segunda execução mantém o mesmo efeito registrado e não refaz uma etapa concluída. Teste na Tarefa 2.

---

## Estado observado e decisões de implantação

Inspeção de 2026-10-02, aproximadamente 15:37 (-03): só existe o quadro `default`, vazio; não há diagnósticos ativos. Os perfis `default`, `robotinik`, `sonic`, `knuckles`, `tails` e `shadow` existem. Gateway e backend Desktop estão ativos. O container `preco-pg` está `exited`, com `RestartPolicy=no`; os totais da spec são históricos, não uma consulta desta preparação.

`hermes config get kanban` confirmou `dispatch_in_gateway: true`, `review_dispatch: true`, intervalo de 60 segundos e `auto_decompose: true`. Não mudar esses valores: usar cards explicitamente bloqueados, sem `--triage`, e revisão nativa com `reviewer="robotinik"`. Workers recebem o ciclo Kanban pelo dispatcher, sem instalar skills ou habilitar toolsets nos Bot Chats.

A CLI disponível aceita `--initial-status blocked`, `--body-file`, `--parent` repetível e `--idempotency-key`. A criação bloqueada grava um evento de bloqueio persistente; a promoção automática respeita esse evento. `unblock` reaplica o gate dos pais. O código também aceita `archived` como pai terminal: não arquivar pais incompletos para liberar filhos.

## Arquivos e interfaces

| Caminho | Responsabilidade / owner |
|---|---|
| `docs/operations/kanban-pilot/README.md` | Contrato comum, papéis, comandos de acompanhamento e matriz de autorização; Hermes |
| `docs/operations/kanban-pilot/cards/PILOT-{A,B,C,D,E,Q}.md` | Corpo específico de cada card; Hermes prepara, owners executam |
| `docs/operations/receipt-source-inventory.md` | Inventário agregado de fontes; Knuckles |
| `docs/operations/receipt-audit-acceptance.md` | Critérios de conciliação, sem novos ADRs; Tails |
| `docs/operations/receipt-load-reconciliation.md` | Resultados agregados e lacunas da carga; Knuckles |
| `docs/operations/durable-pilot-verification.md` | Linha de base, gates de revisão, diagnóstico e conclusão; Hermes |
| `<PRIVATE>/cards.json` | Rótulo, ID, idempotency key, owner e pais de cada card; Hermes |
| `<PRIVATE>/checkpoints/<LABEL>.json` | Etapa, entradas verificadas, artefatos, comandos executados, lacunas e próximo passo seguro; owner do card |
| `<PRIVATE>/sources/` e `<PRIVATE>/manifest.json` | Cópias verificadas e manifesto das fontes; Knuckles |
| `<PRIVATE>/reconciliation.json` | Comparações detalhadas por compra e posição da linha; Knuckles |
| `<PRIVATE>/diagnostics/resume.json` | Registro sintético do ensaio de retomada; Sonic |

`<PRIVATE>` significa `/home/jonask/.local/share/home_shopper/private/receipt-audit`.

Manifesto privado: `version=1`, `sources` como lista de registros com `alias`, `original_path`, `copied_path`, `sha256`, `source_group`, `receipt_count`, `line_count`, `available_fields` e `missing_fields`. `source_group` distingue `briefing`, `loader` e `unclassified`; classificar apenas com evidência. Um mesmo arquivo pode conter várias notas. Campos sem leitura ficam `null`, acompanhados da lacuna.

Checkpoint: `version=1`, `label`, `task_id`, `completed_steps`, `inputs`, `artifacts`, `verification`, `gaps` e `next_safe_action`. Conferir entradas e artefatos antes de reutilizar o checkpoint. Escrita por arquivo temporário no mesmo diretório seguida de rename; não sobrescrever silenciosamente uma versão incompatível.

Resultado agregado: cobertura de fontes, contagens calculadas, divergências classificadas e não classificadas, comandos utilizados e conclusão `validated`, `partial` ou `blocked`. Conclusão de processo não equivale a validação dos dados.

## Grafo e gates

```text
PILOT-A (sonic) -> PILOT-B (knuckles) -> PILOT-D (knuckles) -> PILOT-E (default/Hermes)
              \-> PILOT-C (tails) ----/
              \-> PILOT-Q (sonic) --------------------------/
```

Todos os cards nascem `blocked`. Pais: B=[A], C=[A], Q=[A], D=[B,C], E=[D,Q]. Chaves de idempotência: `home_shopper:durable-pilot:v1:PILOT-A` até `PILOT-E`, mais `home_shopper:durable-pilot:v1:PILOT-Q`.

O worker de A, B, C, D ou Q entrega por `kanban_request_review(summary=..., reviewer="robotinik", metadata=...)`, com ponteiros sanitizados e evidências. Robotinik verifica a entrega no worker de revisão: aceita via `kanban_complete`, pede correções via `kanban_request_changes`, ou registra um bloqueio externo. Não faz fan-out nem cria trabalho adicional neste piloto.

Hermes lê a entrega e os arquivos antes de liberar dependentes. B pode registrar inventário parcial, mas não deve ser aceito como cobertura completa; se faltarem fontes necessárias, fica bloqueado e D não é liberado. E é a auditoria final de um worker separado do perfil `default`; o executor deste plano confere sua entrega antes do aceite do piloto.

### Tarefa 1: Preparar o contrato e criar o grafo sem disparar workers

**Files:** criar `docs/operations/kanban-pilot/README.md`, os seis corpos em `cards/`, `<PRIVATE>/cards.json` e a linha de base em `docs/operations/durable-pilot-verification.md`.

**Interfaces:** consome a spec e este plano; produz o mapa rótulo/ID/pais e os corpos com fontes, permissões, entregas e testes de cada card.

- [ ] Revalidar `git status --porcelain`, HEAD, serviços, perfis, configuração Kanban e disponibilidade dos caminhos. Registrar a linha de base sem segredos. Se houver trabalho concorrente na mesma frente, resolver a propriedade antes de continuar.
- [ ] Criar `<PRIVATE>` com `umask 077`, diretórios `sources`, `checkpoints` e `diagnostics`; usar `0700` nos diretórios e `0600` nos arquivos privados. Esses modos protegem contra outros usuários, não isolam perfis que compartilham o mesmo UID.
- [ ] Escrever cada corpo com: objetivo, owner, fontes, workspace, arquivos permitidos, fora de escopo, pais, critérios de aceite, orçamento, checkpoint e handoff. A proibição de escrita no banco é explícita em todos os cards; Q não acessa o banco nem fontes fiscais.
- [ ] Criar o quadro, se ainda não existir, sem alterar o ponteiro do quadro corrente:

```bash
hermes kanban boards create home_shopper --name "home_shopper" \
  --description "Piloto de auditoria de fontes e operacao duravel"
```

- [ ] Criar em ordem A, B, C, Q, D, E. Usar JSON devolvido pela CLI, ler o campo `id` e persistir imediatamente no mapa privado. Não preencher IDs por suposição. Exemplo de A:

```bash
hermes kanban --board home_shopper create "PILOT-A: conferir contrato operacional" \
  --assignee sonic \
  --body-file docs/operations/kanban-pilot/cards/PILOT-A.md \
  --workspace dir:/mnt/c/Users/Jonas/Projects/home_shopper \
  --initial-status blocked \
  --idempotency-key home_shopper:durable-pilot:v1:PILOT-A \
  --max-runtime 30m --max-retries 1 \
  --completion-contract local-only --created-by hermes --json
```

Nos demais cards, repetir os flags comuns e acrescentar um `--parent` por ID registrado, conforme o grafo. Workspace de Q: `dir:<PRIVATE>/diagnostics`; demais: `dir:/mnt/c/Users/Jonas/Projects/home_shopper`. Owners da tabela são executores iniciais; a revisão pode reatribuir o card a Robotinik.

- [ ] Testar criação interrompida por repetir as mesmas chamadas com as mesmas chaves, sem arquivar nada. Deve haver exatamente seis cards, os mesmos seis IDs, nenhum run e nenhum worker. Conferir `show --json` por ID, pais, bloqueios, limites e workspace. Se um card existente divergir do corpo esperado, parar para revisão em vez de presumir que idempotência atualizou o corpo.
- [ ] Conferir `hermes kanban --board home_shopper dispatch --dry-run --json`: `spawned` vazio. Esse comando não é uma transação somente leitura; não usar o dry-run como barreira de segurança. A barreira são os bloqueios persistentes já conferidos.
- [ ] Executar `python3 scripts/guard_dados_sensiveis.py` e varrer especificamente os seis corpos para CPF, referências fiscais, URLs de consulta e segredos. O guard do repo não cobre todas as classes de segredo; revisar nomes de arquivos, metadados e anexos também. Não fazer commit.

**Aceite:** grafo completo, persistido e reutilizável; nenhuma execução antes da liberação; documentos sanitizados; nenhuma alteração preexistente incorporada por arrasto.

### Tarefa 2: Executar preparação e comprovar retomada isolada

**Files:** A escreve `<PRIVATE>/checkpoints/PILOT-A.json`; Q escreve `<PRIVATE>/diagnostics/resume.json` e seu checkpoint. Hermes registra verificações no relatório operacional.

**Interfaces:** A consome corpos e mapa da Tarefa 1; Q consome somente seu card e o diretório diagnóstico. Produzem linha de base revisada e prova de retomada sem repetição de efeito.

- [ ] Liberar somente A com `hermes kanban --board home_shopper unblock "$A_ID" --reason "Contrato e grafo conferidos"`. IDs vêm do mapa, não de placeholders digitados. Deixar o gateway existente despachar; não iniciar daemon adicional.
- [ ] Verificar run, profile, workspace e worker por `show --json`, `runs --json` e log sanitizado. Worker deve usar `kanban_show`, comentários/heartbeats e o handoff nativo, sem fechar a tarefa apenas em texto.
- [ ] Após a revisão de Robotinik e a conferência independente de Hermes, registrar o aceite de A. B, C, D, E e Q continuam bloqueados até liberação explícita.
- [ ] Liberar Q. Na primeira execução, Sonic cria `resume.json` com `version=1`, `effect_count=1` e `stage="checkpoint_saved"`, registra o checkpoint e chama `kanban_block(kind="needs_input", reason="Ensaio: checkpoint salvo; aguardando liberacao controlada")`. Não interromper serviços ou processos de usuário.
- [ ] Conferir bloqueio, primeiro run e arquivo. Liberar Q uma única vez após verificar que nenhum worker anterior continua ativo.
- [ ] Na segunda execução, Sonic confere o checkpoint, mantém `effect_count=1`, acrescenta a prova de retomada e solicita revisão. Não recria o efeito nem transforma ausência do arquivo em sucesso.
- [ ] Conferir dois runs de execução distintos, um único efeito, artefato preservado e revisão identificada. Isso prova retomada entre workers; não alegar teste de reboot ou recuperação de crash abrupto.

**Aceite:** A revisado; Q retomado sem efeito duplicado; gates dos demais cards preservados.

### Tarefa 3: Preservar fontes e definir critérios de conciliação

**Files:** B escreve `receipt-source-inventory.md`, `manifest.json`, cópias em `sources/` e seu checkpoint. C escreve `receipt-audit-acceptance.md` e seu checkpoint.

**Interfaces:** B produz inventário com cobertura por nota e grupos de seleção; C produz critérios que D consome. Ambos dependem de A aceito; seus arquivos têm owners distintos.

- [ ] Liberar B e C após verificar A. Podem trabalhar em paralelo porque escrevem arquivos diferentes; nenhuma outra tarefa de carga ou modelagem é despachada pelo chat.
- [ ] B lê os caminhos registrados nos scripts/manifests e busca somente no checkout e caches de notas relacionados: cache privado do default Windows e WSL e scratch de Knuckles indicado na spec. Não ampliar para Downloads, Drive ou portal fiscal. Identificar fontes do briefing e do loader sem executar o loader.
- [ ] B copia somente fontes conferidas, preserva originais, calcula SHA-256 antes/depois da cópia e preenche o manifesto. Aceite exige igualdade de hashes e cobertura calculada por código; coincidência de totais não comprova identidade do lote.
- [ ] Testar os formatos com `items`, `lines` e containers de várias notas encontrados nas fontes. Contar notas distintas por identidade conferida; preservar linhas por posição. Se faltar um formato ou campo, registrar a lacuna em vez de descartá-lo silenciosamente.
- [ ] B separa ausência de fonte, arquivo não legível, nota não selecionada e divergência do loader. Fontes necessárias ausentes geram bloqueio e mantém D fechado. Não forçar o manifesto a conter 15 notas ou 573 linhas.
- [ ] C distingue soma das linhas, total bruto, desconto, pagamentos e valor pago conforme rótulos de origem. Define classificação `match`, `rounding_warning`, `mismatch` e `missing_source`; diferença de um centavo continua explícita, mesmo dentro da tolerância.
- [ ] C registra como tratar referência de origem, unidade de venda, fator de conversão e campo ausente, sem inferir dados nem aceitar ADRs. Critérios seguem a fonte canônica e os limites do piloto.
- [ ] Conferir documentos, manifests, checkpoints e revisão de Robotinik. Hermes aceita separadamente B e C; só libera D com cobertura suficiente e critérios verificáveis.

**Aceite:** fontes duráveis com hashes iguais ou bloqueio documentado; critérios escritos sem alterar decisões de produto; nenhum dado fiscal nos documentos do repo.

### Tarefa 4: Conciliar a carga com consultas somente leitura

**Files:** D escreve `receipt-load-reconciliation.md`, `<PRIVATE>/reconciliation.json` e seu checkpoint. SQL de auditoria permanece em `<PRIVATE>`, não muda scripts da aplicação.

**Interfaces:** consome B e C aceitos; produz comparação por nota/posição, contagens, avisos, lacunas e evidência de consulta READ ONLY para E.

- [ ] Revalidar estado de `preco-pg`. A aprovação deste plano deve incluir iniciar apenas esse container existente, se necessário, por `docker start preco-pg`; manter `RestartPolicy=no`. Se essa ação não for aprovada ou o engine estiver indisponível, registrar bloqueio. Não configurar autostart, reinstalar Docker ou reiniciar gateway.
- [ ] Verificar `docker exec preco-pg pg_isready -U precos -d precos`. Nunca imprimir `.env` ou senha. Usar a conexão local do container, sem copiar credenciais para cards.
- [ ] Executar primeiro a verificação de modo de transação:

```sql
BEGIN READ ONLY;
SHOW transaction_read_only;
SELECT count(*) AS purchases FROM purchases;
ROLLBACK;
```

Comando: `docker exec -i preco-pg psql -U precos -d precos -v ON_ERROR_STOP=1`, fornecendo o SQL pela entrada padrão. Esperado: `transaction_read_only` = `on`; a contagem é observação atual, não um número fixo a forçar.

- [ ] Ler o schema e escrever SELECTs dentro de transações READ ONLY para contagens, joins, comparação por nota/linha, valores `NUMERIC`, referências de origem e conversões. Usar `Decimal` ao comparar em Python; sem float para dinheiro.
- [ ] Contar compras e linhas antes e depois. Recontar o manifesto por código. Conferir cada linha por posição, inclusive descrições/produtos repetidos, sem deduplicá-las. Comparar campos de origem sem normalização silenciosa.
- [ ] Separar diferenças de arredondamento por linha das diferenças entre soma e valor pago. Classificar desconto apenas quando a fonte sustenta a classificação. Referências truncadas, inválidas ou ausentes e conversões sem evidência permanecem pendentes.
- [ ] Salvar resultado privado e resumo sanitizado, com cobertura e números atuais. Uma cobertura parcial não recebe conclusão `validated`. Solicitar revisão; manter E bloqueado até conferência independente de Hermes.

**Aceite:** consultas identificadas como READ ONLY, contagens reconciliadas por código, nenhuma escrita no banco e nenhuma conclusão além da cobertura disponível. Contagens iguais antes/depois são evidência adicional, não prova isolada de ausência de DML.

### Tarefa 5: Auditar a entrega e aceitar ou bloquear o piloto

**Files:** E lê as entregas e escreve seu checkpoint; o executor Hermes consolida `docs/operations/durable-pilot-verification.md` sem colidir com o worker. Durante E, o executor não edita o mesmo relatório.

**Interfaces:** consome D e Q aceitos, histórico de A/B/C e artefatos preservados; produz conclusão operacional e conclusão dos dados separadas.

- [ ] Liberar E somente após D e Q revisados e conferidos. Owner executor: `default`, em worker separado desta conversa; modelos e configuração permanecem os do perfil.
- [ ] E verifica IDs, runs, owners, revisão, dependências, checkpoints, hashes e cobertura. Conferir ausência de segunda ordem de execução no próprio fluxo; não alegar inspeção integral de todo Slack sem coleta correspondente.
- [ ] Reabrir fontes preservadas e repetir consultas agregadas READ ONLY necessárias à revisão. Conferir prova de retomada com `effect_count=1`, limites por card, bloqueios e tratamento de falhas. Não substituir prova por relato do worker.
- [ ] Executar o guard do repo e conferir explicitamente os documentos novos, corpos, comentários, metadados e anexos. Nenhuma fonte fiscal privada é anexada, inclusive via `artifacts` do handoff, porque anexos podem ser entregues a canais inscritos.
- [ ] E chama `kanban_complete` com síntese sanitizada e evidências estruturadas, ou `kanban_block` diante de impedimento. Hermes lê de volta o card exato e os arquivos antes de aceitar o piloto.
- [ ] Registrar resultados operacionais e resultados dos dados separadamente: o Kanban pode estar comprovado e a carga continuar parcial/bloqueada. Não marcar B/D como concluídos apenas para liberar E.
- [ ] Atualizar a nota canônica de operação e o índice do Segundo Cérebro com IDs, caminhos e limites verificados. Preservar mudanças preexistentes; sem commit/push nesta autorização. Entregar ao Jonas o estado de cada card, arquivos produzidos, testes executados e pendências.

**Aceite:** resultado independente sustentado por arquivos e histórico; ausência de dados fiscais nos artefatos compartilháveis; nenhum requisito aberto tratado como conclusão.

## Recuperação e rollback

- Interrupção na preparação: reler `cards.json` e o quadro; repetir chaves de idempotência; não recriar IDs, não arquivar cards para contornar deduplicação e não liberar grafo incompleto.
- Falha de worker: conferir run, checkpoint, processo anterior e causa. `--max-retries 1` bloqueia na primeira falha; retomada exige resolver a causa antes de `unblock`. Não mudar política de aprovação nem usar `--force` para tomar um run vivo.
- Pausa do piloto: bloquear cards ainda não executados por motivo explícito e não liberar dependentes. Em worker ativo, solicitar checkpoint/parada no próprio card; não encerrar serviço compartilhado. Se parada imediata for necessária, obter autorização específica e identificar o processo afetado.
- Não remover quadro, workspace, fontes ou artefatos para esconder falha. Arquivar somente após decisão do usuário e nunca como mecanismo de liberação de dependência.
- Banco: este plano não reverte dados porque não os altera. Se iniciou `preco-pg`, registrar o fato e deixá-lo ligado ao fim para acompanhamento, sem alterar política de restart; desligamento posterior requer decisão explícita.
- Não há rollback de modelos, perfis ou serviços porque não são modificados. Não fazer restore global do repo ou do Segundo Cérebro.

## Revisão do plano e método de execução

Recomendação: **Native**. Hermes prepara e supervisiona a implantação nesta sessão; os executores são workers nomeados do Kanban, não subagentes temporários. Uma revisão independente final verifica a operação e os artefatos; tarefas bloqueadas continuam descobríveis após o fim da conversa.

A alternativa **Subagent-driven** aplica revisores independentes a cada tarefa de implantação, com custo adicional de contexto; não substitui os workers Kanban por `delegate_task`.

Antes de implementar, Jonas revisa este plano e escolhe o método. O aceite autoriza criar o quadro, diretórios privados, documentos e seis cards bloqueados, realizar a liberação por gates e iniciar o container existente quando necessário, sem as ações fora de escopo. Se quiser autorizar apenas a preparação, os seis cards permanecem bloqueados e nenhum worker é disparado.

## Referências verificadas

- Spec e política geral de operação durável do Segundo Cérebro.
- `hermes kanban create --help`, `request-review --help`, `unblock --help`, `dispatch --help`, `runs --help` e `archive --help`.
- `hermes config get kanban`, `hermes kanban assignees`, serviços systemd e `docker inspect`.
- Código implantado de `hermes_cli/kanban_db.py`, `kanban_db_graph.py`, `kanban_db_dispatch.py`, `kanban_ops.py` e `tools/kanban_tools_schemas.py`.
- [Documentação oficial do Kanban](https://hermes-agent.nousresearch.com/docs/user-guide/features/kanban).

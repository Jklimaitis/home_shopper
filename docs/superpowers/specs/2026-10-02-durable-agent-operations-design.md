# Piloto de operação durável dos agentes no home_shopper

- Data: 2026-10-02.
- Estado: desenho aprovado por Jonas nesta conversa; plano de implantação escrito para revisão, execução ainda não iniciada.
- Diretriz aprovada: trabalho durável no Kanban, com implantação gradual começando pelo home_shopper.
- Escopo inicial: conciliação da carga de notas em ambiente de desenvolvimento.
- Política geral: `C:/Users/Jonas/segundo-cerebro/infraestrutura-e-integracoes/operacao-trabalho-duravel.md`.

## 1. Objetivo

Permitir que uma tarefa longa tenha identidade, progresso, bloqueios, fontes preservadas
e entrega verificável sem depender de uma resposta extensa dentro do Bot Chat.

O piloto deve demonstrar esse fluxo com a conciliação da carga atual do banco. Criar
um quadro ou receber um ACK, isoladamente, não atende ao objetivo.

## 2. Evidências e restrições existentes

### Operação

- Agentes executores no WSL: Robotinik, Knuckles, Tails, Shadow e Sonic.
- A CLI Kanban está disponível. Em 2026-10-02, o quadro `default` estava vazio,
  a listagem de tarefas retornou `[]` e não havia diagnósticos ativos.
- O relay limita cada tentativa de resposta a 600 segundos no código implantado.
- A última auditoria do Robotinik foi recebida, mas expirou antes da resposta final.
  Uma resposta curta posterior, `ACK ROBOTINIK`, foi confirmada no relay e na conversa.

### Projeto

- Checkout principal: `/mnt/c/Users/Jonas/Projects/home_shopper`.
- HEAD observado: `001f798` na branch `main`.
- O checkout contém alterações staged e untracked anteriores ao piloto. Preservá-las;
  não executar stash, reset, limpeza ou commit coletivo.
- A inspeção do banco encontrou 15 compras, 573 linhas, 7 lojas cadastradas,
  384 produtos e 393 apresentações. Staging estava vazio.
- Foram observadas quatro diferenças de um centavo por linha e cinco diferenças entre
  soma das linhas e valor pago. Essas últimas não foram classificadas como erro nem
  como desconto confirmado sem conferir a fonte.
- Os JSONs não estavam no caminho indicado pelo loader. Isso não comprova perda
  definitiva; o trabalho deve localizar fontes remanescentes e declarar lacunas.
- Existe relato de truncamento de referência de origem. O piloto precisa verificar
  o ocorrido sem reproduzir referências fiscais em documentos versionados.

Essas informações são uma linha de base de inspeção. Revalidar o sistema antes da execução;
não tratá-las como valores a serem forçados no banco.

## 3. Arquitetura proposta

```text
Solicitação autorizada
  -> Robotinik registra e acompanha o trabalho
  -> quadro home_shopper no Hermes WSL
  -> worker do perfil responsável, separado do Bot Chat
  -> checkpoints, comentários, artefatos e bloqueios
  -> revisão de entrega
  -> verificação independente e aceite
```

- Usar o Kanban nativo, sem instalar uma segunda fila ou um segundo dispatcher.
- Quadro proposto: `home_shopper`, no Hermes home `/home/jonask/.hermes`.
- Usar o dispatcher já integrado ao gateway, após conferir sua configuração e saúde.
- Não criar uma ordem Slack de execução paralela a um card executável.
- Bot Chats ficam para ACK, acompanhamento e decisões; a auditoria longa roda no worker.
- Não alterar modelos nem habilitar execução irrestrita para implantar a fila.

## 4. Responsabilidades

| Papel | Responsabilidade no piloto |
|---|---|
| Robotinik | Coordenar owners, dependências, bloqueios e consolidar as entregas |
| Knuckles | Localizar fontes e executar a conciliação técnica, sem DML/DDL |
| Tails | Revisar as regras de aceite e separar lacuna de produto de erro técnico |
| Sonic | Organizar os cards e conferir dependências e estados |
| Shadow | Não recebe implementação de frontend neste piloto de banco |
| Hermes | Auditar artefatos, fontes, logs sanitizados e consultas executadas |
| Jonas | Revisar este desenho e o plano, autorizar execução e ações adicionais |

A exposição do toolset Kanban ao coordenador, caso necessária, é mudança de perfil a ser
especificada no plano e autorizada antes de aplicação. Workers recebem o ciclo Kanban
nativo do dispatcher; não presumir que o Bot Chat já tenha essas ferramentas.

## 5. Fontes, armazenamento e workspace

### Fontes privadas

- Localizar os arquivos existentes em caminhos previamente utilizados e apontados
  pelos manifests, scripts e registros da extração.
- Limitar a busca aos diretórios do projeto e caches relacionados às notas. A busca
  ampla em pastas pessoais, Drive ou novas consultas ao portal fiscal exige escopo adicional.
- Não inferir data, quantidade, produto, unidade, chave ou desconto ausente.
- Copiar apenas fontes localizadas e conferidas para armazenamento privado durável
  proposto em `/home/jonask/.local/share/home_shopper/private/receipt-audit/`.
- Preservar os originais. Não criar valores substitutos para fazer a conciliação passar.
- O armazenamento proposto fica fora do Git e de scratch, com acesso restrito ao usuário.
  A criação e os controles serão descritos no plano; não foram aplicados nesta etapa.

### Trabalho do piloto

A auditoria pode ler o checkout principal para acessar os documentos locais ainda sem
commit. Deve escrever somente os relatórios permitidos, com owners distintos.

Alterações de código posteriores usarão worktrees preservadas. Antes de criar um worktree
a partir do HEAD, conferir quais documentos staged/untracked precisam compor o contexto;
a branch sozinha não contém essas alterações.

### Relatórios permitidos no repositório

- `docs/operations/receipt-source-inventory.md`.
- `docs/operations/receipt-load-reconciliation.md`.
- `docs/operations/receipt-audit-acceptance.md`.
- `docs/operations/durable-pilot-verification.md`.

Os relatórios versionáveis contêm metodologia, identificadores não pessoais, contagens,
resultados agregados e referências a artefatos privados. Não incluir CPF, chaves fiscais,
URLs de consulta, segredos ou cópias de logs sem sanitização.

## 6. Unidades de trabalho propostas

Os rótulos abaixo descrevem o desenho. Não são IDs de cards já criados.

| Rótulo | Owner | Objetivo | Dependência | Entrega |
|---|---|---|---|---|
| PILOT-A | Sonic + revisão do Hermes | Conferir ambiente, fontes de contexto e contrato dos cards | Desenho e plano aprovados | Checklist operacional e linha de base |
| PILOT-B | Knuckles | Localizar e inventariar fontes privadas existentes | PILOT-A | Manifesto privado e inventário sanitizado |
| PILOT-C | Tails | Definir critérios de conciliação sem aceitar novos ADRs | PILOT-A | Critérios de aceite e classificação de pendências |
| PILOT-D | Knuckles | Comparar fontes com a carga existente | PILOT-B e PILOT-C | Conciliação por nota/linha em artefato privado e resumo sanitizado |
| PILOT-E | Hermes | Verificar as entregas e a operação durável | PILOT-D | Relatório final com conclusões sustentadas e lacunas |

Cada card recebe um único owner executor. A indicação de revisão em PILOT-A não concede
propriedade concorrente de arquivos nem cria uma segunda execução da tarefa.

Se as fontes necessárias não forem encontradas, PILOT-B registra a cobertura e o bloqueio.
PILOT-D não deve ser liberado como se o inventário estivesse completo.

## 7. Contrato de execução e recuperação

- Objetivo, fontes, workspace, permissões e critérios de aceite no corpo de cada card.
- Chave de idempotência por unidade de trabalho para evitar criação duplicada.
- Orçamento proposto: `--max-runtime 30m` por card. É limite de proteção, não promessa
  de tempo de entrega. Uma etapa que não caiba nesse orçamento deve ser decomposta.
- Primeira execução sem retry automático de falha: `--max-retries 1`. Uma nova tentativa
  depende de verificar o estado anterior e resolver a causa registrada.
- Usar os comentários e heartbeats nativos durante a execução; não criar cron periódico
  de cobrança nem reaproveitar a tarefa removida de sincronização da Central.
- Salvar checkpoint ao concluir cada etapa: fontes verificadas, o que já foi realizado,
  artefatos produzidos, comandos/saídas e próximo passo seguro.
- Não declarar conclusão enquanto estiver faltando a evidência requerida. Encaminhar
  a entrega para revisão e manter os dependentes fechados até o aceite verificável.
- Em reinício da máquina, conferir o estado do card, o histórico e os efeitos anteriores.
  Persistência do quadro não significa que o processo continuou durante o desligamento.

## 8. Matriz de permissão do piloto

| Operação | Tratamento |
|---|---|
| Ler docs e fontes privadas já autorizadas | Permitida nos diretórios delimitados |
| Consultar PostgreSQL | Somente transações READ ONLY |
| Escrever relatórios sanitizados e checkpoints privados | Permitida nos caminhos definidos pelo plano |
| Inserir, atualizar ou apagar dados de negócio | Fora de escopo |
| Alterar schema, triggers ou views | Fora de escopo |
| Reexecutar o loader | Fora de escopo |
| Aceitar ADRs ou escolher novas políticas de produto | Fora de escopo |
| Commit, push, PR ou deploy | Exigem autorização própria |
| Alterar modelos, credenciais ou aprovação irrestrita | Fora de escopo |
| Alterar toolsets do coordenador | Somente após mudança explícita aprovada no plano |
| Reiniciar gateway ou mudar autostart | Fora de escopo |
| Escalação no Telegram | Apenas situação crítica; bloqueios comuns ficam no card |

O usuário ausente não pode aprovar comandos restritos. O agente registra o bloqueio;
não troca o comando por uma variante equivalente para contornar a restrição.

## 9. Critérios de aceite

### Operação durável

- Cada execução é ligada a um card e a um worker identificáveis.
- Não existe ordem concorrente executando o mesmo trabalho pelo Slack ou Bot Chat.
- Há progresso e bloqueios consultáveis, além de resposta textual do agente.
- Arquivos necessários à revisão permanecem disponíveis após a execução.
- Um ensaio controlado de retomada preserva checkpoint e não repete efeitos.
  Fazer esse ensaio em tarefa diagnóstica isolada, sem interromper trabalho do usuário.
- Há limites de execução e tratamento de falha, sem aprovação irrestrita.
- O resultado final é verificado independentemente, e não inferido de ACK ou saída zero.

### Conciliação do banco

- O manifesto distingue o lote do briefing do lote efetivamente selecionado pelo loader.
- Contagens de notas e linhas são calculadas por código e comparadas com o banco.
- Linhas repetidas na origem são preservadas; não deduplicar por descrição ou produto.
- Campos de origem são comparados sem ajustar números para forçar o resultado.
- Soma das linhas, total bruto, desconto, meios de pagamento e valor pago são tratados
  separadamente conforme rótulos da fonte.
- Avisos de arredondamento por linha permanecem explícitos, mesmo dentro de tolerância.
- Referências de origem e fatores de conversão são auditados sem normalização silenciosa.
- Nenhum dado de negócio é modificado e nenhum dado pessoal entra nos relatórios do Git.
- Lacunas de fonte tornam a conclusão parcial ou bloqueada; não tornam a carga validada.

## 10. Fora do piloto

Implementação de API, worker da aplicação, matcher, frontend, migrações, correções da
carga e expansão a outros projetos. Esses trabalhos poderão usar a mesma política depois
que o piloto for aceito, com especificações e autorizações próprias.

## 11. Próxima etapa de aprovação

Jonas aprovou este desenho na continuação da conversa, após esclarecer Sonic e Shadow.
O plano de implantação e validação foi escrito em
[`2026-10-02-durable-agent-operations.md`](../plans/2026-10-02-durable-agent-operations.md),
com comandos, sequência de cards, rollback e método de execução. Iniciar a implantação
somente após revisão do plano e escolha do método.

Nenhum quadro de projeto, card executável ou alteração de perfil foi criado por este documento.

## Referências

- [Política geral aprovada](../../../../../segundo-cerebro/infraestrutura-e-integracoes/operacao-trabalho-duravel.md).
- [PRD do projeto](../../../PRD.md).
- [ADRs](../../DECISIONS.md).
- [Kanban do Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/kanban).
- [Cron do Hermes](https://hermes-agent.nousresearch.com/docs/user-guide/features/cron).
- CLI verificada no WSL: `hermes kanban create --help`, `hermes kanban boards list`,
  `hermes kanban list --json`, `hermes kanban diagnostics --json`.

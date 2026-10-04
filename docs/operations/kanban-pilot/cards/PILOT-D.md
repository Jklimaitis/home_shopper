# PILOT-D — Conciliar as fontes preservadas com a carga existente

Owner: `knuckles`. Pais: PILOT-B e PILOT-C.

## Objetivo

Comparar, compra por compra e linha por linha, as fontes preservadas por PILOT-B com
os dados carregados no banco de desenvolvimento, aplicando os critérios de PILOT-C,
sem alterar nenhum dado.

## Pré-condições

PILOT-B e PILOT-C revisados e aceitos, com cobertura de fontes suficiente. Se as
fontes necessárias estiverem ausentes, este card não é liberado; PILOT-B registra a
cobertura e o bloqueio.

## Workspace e banco

- Workspace: `/mnt/c/Users/Jonas/Projects/home_shopper`.
- Container existente `preco-pg` (PostgreSQL 16, base `precos`), autorizado para
  iniciar por Jonas em 2026-10-02. Manter `RestartPolicy=no`; não configurar
  autostart, não reinstalar Docker, não reiniciar o gateway.
- Toda consulta em transação `READ ONLY`, iniciada e encerrada explicitamente.
- Nunca imprimir `.env` ou senha; usar a conexão local do container.

## Verificação obrigatória do modo de transação

Primeiro, antes de qualquer leitura de negócio:

```sql
BEGIN READ ONLY;
SHOW transaction_read_only;
SELECT count(*) AS notas FROM purchase_notes;
ROLLBACK;
```

Esperado: `transaction_read_only` = `on`. As tabelas reais sao `purchase_notes` (compras) e `line_items`, ligadas por `line_items.note_id`; nao existe tabela `purchases`. Se não for `on`, interromper e registrar
bloqueio, sem prosseguir com as demais consultas.

## Entregáveis

1. `/home/jonask/.local/share/home_shopper/private/receipt-audit/reconciliation.json`: comparação detalhada por compra e posição de
   linha, valores com `Decimal`, origem de cada campo e classificação.
2. `docs/operations/receipt-load-reconciliation.md`: cobertura, contagens calculadas
   por código e pelo banco, divergências classificadas e não classificadas, comandos
   utilizados e conclusão `validated`, `partial` ou `blocked`.
3. `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-D.json`.

## Regras

- Contar compras e linhas antes e depois das consultas; recontar o manifesto por
  código. Igualdade de totais não comprova identidade do lote.
- Conferir cada linha por posição, inclusive quando produto ou descrição se repetem;
  não deduplicar.
- Comparar campos de origem sem normalização silenciosa. Não ajustar números para
  forçar o resultado.
- Usar `NUMERIC` no banco e `Decimal` em Python; nunca float para dinheiro.
- Diferença de um centavo por linha permanece explícita, mesmo dentro da tolerância.
- Diferença entre soma das linhas e valor pago só é classificada como desconto com
  apoio da fonte; caso contrário, fica como não classificada.
- Referência de origem truncada, inválida ou ausente, e conversão sem evidência,
  permanecem pendentes.
- SQL e artefatos de auditoria ficam na área privada; o relatório do repositório
  recebe apenas metodologia, identificadores não pessoais, contagens e agregados.
- Nenhuma chave de acesso, CPF, URL de consulta ou segredo nos relatórios,
  comentários, metadados ou anexos.

## Critérios de aceite

- Todas as consultas executadas em `READ ONLY`, com o modo verificado na primeira.
- Nenhuma linha alterada; contagens de compras e linhas iguais antes e depois.
- Cobertura parcial nunca recebe conclusão `validated`.
- Relatório passa em `python3 scripts/guard_dados_sensiveis.py`.

## Fora de escopo

DML, DDL, loader, correções da carga, migrations, alteração de ADRs, commit, push,
deploy, alteração de serviço ou de configuração do Hermes.

## Checkpoint

`/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-D.json`, com consultas, resultados agregados e lacunas.

## Handoff

`kanban_request_review` com `reviewer="robotinik"`, apontando o relatório sanitizado,
o caminho do artefato privado e o checkpoint. Diante de impedimento, usar
`kanban_block` em vez de concluir.
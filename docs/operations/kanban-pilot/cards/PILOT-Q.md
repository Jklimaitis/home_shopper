# PILOT-Q — Ensaio controlado de retomada sem efeito duplicado

Owner: `sonic`. Pai: PILOT-A. Irmão de PILOT-D; não é filho de PILOT-D.

## Objetivo

Provar que uma tarefa bloqueada em `needs_input` pode ser retomada por um segundo
worker do mesmo perfil sem repetir o efeito já registrado e sem perder o artefato.

Este é um ensaio diagnóstico isolado. Não acessa o banco, não lê nem copia fontes
fiscais e não interrompe serviço nem processo do usuário.

## Workspace

`/home/jonask/.local/share/home_shopper/private/receipt-audit/diagnostics`.

## Artefato

`/home/jonask/.local/share/home_shopper/private/receipt-audit/diagnostics/resume.json`:

```json
{
  "version": 1,
  "stage": "checkpoint_saved",
  "effect_count": 1,
  "effect": "arquivo unico criado pelo primeiro worker",
  "first_run_task_id": "",
  "resumed_run_task_id": "",
  "resume_evidence": "",
  "gaps": []
}
```

## Primeira execução

1. Criar um único arquivo de ensaio dentro de `diagnostics/`, sem outro efeito
   observável.
2. Gravar `resume.json` com `effect_count=1` e `stage="checkpoint_saved"`.
3. Gravar `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-Q.json` com o que foi feito, o artefato criado
   e o próximo passo seguro.
4. Encerrar com `kanban_block(kind="needs_input", reason="Ensaio: checkpoint salvo; aguardando liberacao controlada")`.
   Não concluir a tarefa; um `complete` aqui encerraria o ensaio.

## Segunda execução

1. Confirmar que nenhum worker anterior continua ativo antes de liberá-la.
2. Ler `resume.json` e o checkpoint antes de qualquer ação.
3. Manter `effect_count=1`. Não criar um segundo arquivo, não sobrescrever o
   primeiro e não transformar ausência de arquivo em sucesso.
4. Acrescentar `resumed_run_task_id` e `resume_evidence` descrevendo o que foi
   lido e confirmado.
5. Gravar o checkpoint atualizado e terminar com `kanban_request_review` apontando
   para `reviewer="robotinik"`.

## Critérios de aceite

- Exatamente dois runs de execução, um único efeito e um único arquivo.
- O arquivo original permanece com o mesmo conteúdo; nenhum arquivo extra é criado.
- O bloqueio da primeira execução aparece no histórico do card.
- A revisão identifica o card como retomado, sem alegar teste de reboot.

## Fora de escopo

Banco de dados, fontes fiscais, serviços do Hermes, gateway, cron, autostart,
cartas de outro card e criação ou arquivamento de cards.

## Handoff

Ponteiros sanitizados para o artefato e o checkpoint. Nenhuma fonte fiscal anexada.
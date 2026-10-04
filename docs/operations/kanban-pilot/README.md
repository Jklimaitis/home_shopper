# Contrato do piloto de operação durável (home_shopper)

Documento preparado por Hermes para a execução do plano
`docs/superpowers/plans/2026-10-02-durable-agent-operations.md`. Ele rege os seis
cards do quadro `home_shopper`. Em caso de conflito, o plano e a especificação
`docs/superpowers/specs/2026-10-02-durable-agent-operations-design.md` prevalecem.

## Papéis

| Perfil | Papel no piloto |
|---|---|
| `sonic` | PILOT-A (preparação) e PILOT-Q (ensaio de retomada) |
| `knuckles` | PILOT-B (fontes) e PILOT-D (conciliação, consultas somente leitura) |
| `tails` | PILOT-C (critérios de conciliação) |
| `robotinik` | Revisão das entregas; não executa implementação neste piloto |
| `default` (Hermes) | PILOT-E (auditoria final) e verificação independente dos artefatos |
| `shadow` | Sem card neste piloto; mantém frontend, design e UX |

## Caminhos

| Uso | Caminho |
|---|---|
| Checkout de leitura | `/mnt/c/Users/Jonas/Projects/home_shopper` |
| Área privada do piloto | `/home/jonask/.local/share/home_shopper/private/receipt-audit/` |
| Checkpoints | `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/<LABEL>.json` |
| Fontes e manifesto | `/home/jonask/.local/share/home_shopper/private/receipt-audit/sources/`, `/home/jonask/.local/share/home_shopper/private/receipt-audit/manifest.json` |
| Conciliação detalhada | `/home/jonask/.local/share/home_shopper/private/receipt-audit/reconciliation.json` |
| Ensaio de retomada | `/home/jonask/.local/share/home_shopper/private/receipt-audit/diagnostics/resume.json` |

A área privada fica fora do Git e de scratch, com diretórios em `0700` e arquivos em
`0600`. Esses modos protegem contra outros usuários da máquina, não isolam perfis
que compartilham o mesmo UID.

## Limites comuns

- Não inserir, atualizar ou apagar dados de negócio; não alterar schema, views ou
  triggers; não executar o loader nem testes que gravem fixtures no banco existente.
- Commit, push, PR, deploy e correção da carga exigem autorização separada de Jonas.
- Não alterar modelos, credenciais, perfis, toolsets de Bot Chat, permissões,
  política de aprovação, cron, autostart ou serviços do Hermes.
- Não anexar ao card fonte fiscal privada, chave de acesso, CPF, URL de consulta ou
  segredo, nem em `artifacts`, comentários, metadados ou nomes de arquivo. Anexos
  podem ser entregues a canais inscritos.
- Um único executor por card. Chat e Slack informam; não disparam execução paralela
  do mesmo trabalho.

## Ciclo do worker

1. `kanban_show()` para ler título, corpo, handoffs dos pais, tentativas anteriores e
   comentários.
2. `cd "$HERMES_KANBAN_WORKSPACE"` e trabalhar ali.
3. `kanban_heartbeat(note=...)` durante operações longas.
4. Gravar o checkpoint indicado no card.
5. Entregar com `kanban_request_review(summary=..., reviewer="robotinik", metadata={...})`,
   usando apenas ponteiros sanitizados. Diante de impedimento real, usar
   `kanban_block(reason=..., kind=...)` em vez de concluir.

Limites aplicados: `--max-runtime 30m`, `--max-retries 1`. Uma nova tentativa exige
conferir o estado anterior e a causa registrada antes do `unblock`.

## Formato do checkpoint

```json
{
  "version": 1,
  "label": "PILOT-X",
  "task_id": "t_xxxxx",
  "completed_steps": [],
  "inputs": [],
  "artifacts": [],
  "verification": [],
  "gaps": [],
  "next_safe_action": ""
}
```

Escrita por arquivo temporário no mesmo diretório seguido de rename. Conferir o
checkpoint existente antes de reutilizá-lo; não sobrescrever silenciosamente uma
versão incompatível.

## Formato do manifesto de fontes

```json
{
  "version": 1,
  "sources": [
    {
      "alias": "fonte-sem-identificador-fiscal",
      "original_path": "",
      "copied_path": "",
      "sha256": "",
      "source_group": "briefing|loader|unclassified",
      "receipt_count": null,
      "line_count": null,
      "available_fields": [],
      "missing_fields": []
    }
  ]
}
```

`source_group` só recebe `briefing`, `loader` ou `unclassified` com evidência. Um
arquivo pode conter várias notas. Campo sem leitura fica `null`, acompanhado da lacuna.

## Acompanhamento

```bash
hermes kanban --board home_shopper list
hermes kanban --board home_shopper show <ID> --json
hermes kanban --board home_shopper runs <ID> --json
hermes kanban --board home_shopper stats
```

O quadro persiste estado, não mantém processo durante desligamento. Retomada exige
ler o card, o checkpoint e os efeitos já produzidos antes de repetir qualquer etapa.
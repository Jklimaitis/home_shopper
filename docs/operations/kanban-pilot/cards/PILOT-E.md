# PILOT-E — Auditar as entregas e verificar a operação durável

Owner: `default` (Hermes), em worker separado da conversa que preparou o piloto.
Pais: PILOT-D e PILOT-Q.

## Objetivo

Verificar de forma independente se a operação durável entregou o que prometeu e se os
artefatos das etapas anteriores sustentam as conclusões, mantendo separadas a
conclusão sobre o processo e a conclusão sobre os dados.

## Pré-condições

PILOT-D e PILOT-Q revisados e aceitos. Se qualquer um dos dois estiver bloqueado,
este card permanece bloqueado; a conclusão do piloto fica parcial.

## Workspace

`/mnt/c/Users/Jonas/Projects/home_shopper`, mais a área privada `/home/jonask/.local/share/home_shopper/private/receipt-audit`.
Não editar `docs/operations/durable-pilot-verification.md` enquanto o executor desta
conversa ainda estiver escrevendo nele.

## Verificações

1. Quadro: IDs, responsáveis, pais, bloqueios, limites de runtime e tentativas, runs
   por card e revisão identificada de cada entrega.
2. Checkpoints: presença, coerência com os artefatos citados e próximo passo seguro.
3. Fontes: hashes da origem e das cópias, manifesto completo e preservação dos originais.
4. Dados: reabrir as fontes preservadas e repetir as consultas agregadas somente
   leitura necessárias à revisão; conferir contagens, cobertura e classificação das
   divergências.
5. Retomada: conferir no ensaio PILOT-Q um único efeito, dois runs de execução e
   artefato preservado. Isso prova retomada entre workers; não alegar teste de reboot
   nem recuperação de crash abrupto.
6. Privacidade: executar `python3 scripts/guard_dados_sensiveis.py` e conferir
   manualmente corpos, comentários, metadados e anexos dos cards.
7. Operationais: nenhuma ordem concorrente executando o mesmo trabalho pelo chat ou
   Slack, dentro do próprio fluxo. Não alegar inspeção integral do Slack sem coleta
   correspondente registrada.

## Entregáveis

1. `/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-E.json` com a síntese e as evidências.
2. Entrega pelo quadro com `kanban_complete(summary=..., metadata=...)` quando a
   verificação sustenta a conclusão; caso contrário, `kanban_block` com a pendência.
3. O executor desta conversa consolida `docs/operations/durable-pilot-verification.md`
   depois de ler o card e os arquivos de E.

## Critérios de aceite

- Toda afirmação do relatório aponta para arquivo, card ou comando verificável.
- Resultado operacional e resultado dos dados são declarados separadamente; o Kanban
  pode estar comprovado e a carga continuar parcial ou bloqueada.
- PILOT-B e PILOT-D não aparecem como concluídos apenas para liberar este card.
- Nenhum requisito aberto é tratado como conclusão.

## Fora de escopo

Corrigir a carga, alterar banco, alterar ADRs, commit e push, reiniciar gateway,
criar novos cards ou ampliar permissões.
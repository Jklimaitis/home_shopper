# PILOT-C — Definir critérios de conciliação sem aceitar novos ADRs

Owner: `tails`. Pai: PILOT-A.

## Objetivo

Escrever os critérios que PILOT-D aplicará ao comparar as fontes preservadas com a
carga existente, separando divergência técnica de lacuna de produto.

## Fontes

- `docs/operations/kanban-pilot/README.md`.
- `CONTEXT.md` e `docs/DECISIONS.md` do checkout, como fonte canônica do domínio.
- Segundo Cérebro: `projetos/home-shopper.md` e
  `conhecimento/fontes-verdade.md`.
- `/home/jonask/.local/share/home_shopper/private/receipt-audit/manifest.json`, quando PILOT-B o produzir, para alinhar os campos.

## Workspace

`/mnt/c/Users/Jonas/Projects/home_shopper`. Escrever somente
`docs/operations/receipt-audit-acceptance.md` e o checkpoint deste card.

## Entregável

`docs/operations/receipt-audit-acceptance.md` com:

1. Classificação obrigatória de cada comparação: `match`, `rounding_warning`,
   `mismatch` ou `missing_source`.
2. Separação explícita entre soma das linhas, total bruto, desconto, meios de
   pagamento e valor pago, conforme os rótulos da fonte.
3. Regra para diferença de arredondamento por linha, que permanece visível mesmo
   dentro da tolerância.
4. Tratamento de referência de origem ausente, truncada ou inválida, de unidade de
   venda e de fator de conversão sem evidência.
5. Definição de quando a cobertura parcial impede a conclusão `validated`.
6. Lista de decisões que continuam abertas e não pertencem a este piloto.

## Regras

- Não aceitar, propor nem alterar ADR. Registrar questão de produto como pendência.
- Não inventar números esperados de compras, linhas ou lojas para forçar resultado.
- Não alterar schema nem código.

## Critérios de aceite

- Cada classificação tem critério verificável, não descrição vaga.
- Nenhuma regra autoriza ajuste de dado de origem para fechar diferença.
- Nenhuma chave de acesso, CPF, URL de consulta ou segredo no documento.

## Fora de escopo

Execução de consultas, conciliação, alteração de decisões de produto, commit e push.

## Checkpoint

`/home/jonask/.local/share/home_shopper/private/receipt-audit/checkpoints/PILOT-C.json`.

## Handoff

`kanban_request_review` com `reviewer="robotinik"`, apontando o documento de critérios
e o checkpoint.
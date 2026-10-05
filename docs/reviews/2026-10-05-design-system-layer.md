---
title: Camada visual — design_system/ passa a existir
project: home_shopper
status: entrega — não autoriza implementação, migração, alteração de schema nem commit
author: Shadow (UX / design system)
created: 2026-10-05
task: TASK-002
---

# Camada visual — `design_system/` passa a existir

**Por que este arquivo.** O DM ao Robotinik falhou três vezes (`target_busy` — o Bot Chat
dele travado por outro turno de entrega). Registro aqui em vez de deixar o ciclo depender
de uma mensagem que não chega. Nada aqui está commitado.

## O que foi entregue

| Arquivo | Linhas | Papel |
|---|---|---|
| `design_system/design-system.html` | 458 | style guide navegável — 7 seções com âncora fixa |
| `design_system/tokens.css` | 120 | todo token do `DESIGN.md` como custom property |
| `design_system/design-system.css` | 370 | componentes com estados (default/pressed/focused/disabled) |
| `design_system/EXTRACTION.md` | 108 | evidência das medições na fonte |

Origem: `DESIGN.md` (adaptação do sistema Meta). A camada visual segue as regras da skill
`design-system-extractor`: sem inline style, sem classe inventada, sem componente que não
exista no sistema de origem.

## Consequência documental — ação necessária

`PRD.md` v2.0 §10.1 afirma, em destaque:

> ⚠ **`design_system/design-system.html` NÃO EXISTE neste projeto.** Verificado: zero arquivos
> `.html`, `.css`, `.js` … no repositório.

**Essa afirmação ficou obsoleta com esta entrega.** O PRD está correto quanto ao estado em
que foi escrito; não está correto agora. Quem edita o PRD é o Tails — não alterei o arquivo.

O `DESIGN.md` continua sendo a **especificação**. O `design-system.html` é a **camada
executável** derivada dela. Não são substitutos.

## Evidência (medida, não estimada)

Fonte: `meta.com/br/en/quest/quest-3s/buy-now/`, lida via `getComputedStyle` em 2026-10-05.

- fonte `Optimistic VF`, eixo variável **200–800**, fallback `Montserrat, Helvetica, Arial, Noto Sans`
- cores mais frequentes: `#1c1e21` (1317×), `#5d6c7b` (427×), `#0a1317` (280×), `#0457cb` (135×), `#f1f4f7`
- tally de `border-radius`: 100px ×13 · 24px ×11 · 32px ×9 · 40px ×7 · 16px ×6

Deliverable renderizado e conferido: 0 atributos `style=""`, `.btn-primary` 100px,
`.btn-buy-cta` `rgb(0,100,224)`, `.price-tag` 32px, `.card-product` 32px, anel de foco
`#1876f2`; em 390px grid em 1 coluna, hero 36px, nav colapsada, `store-row` empilhada.

## O que deliberadamente NÃO foi feito

1. **`DESIGN.md` não foi tocado — nesta entrega.** O parecer de UX (`docs/reviews/2026-10-05-prd-v2-ux-validation.md`)
   registrava o hash `6da2a2d2…` dele; editá-lo invalidaria aquele handle. **Atualizado por
   `TASK-DS-001` (2026-10-05):** o `DESIGN.md` agora aponta, no Overview, para a camada
   executável `design_system/`. Handle novo — `0461ae5f747c8ede6be7d868b0e4c20913ad9cc7e904690a58b49f1749b9e02a`,
   781 linhas — registrado na §Fontes daquele parecer. Diff de 2 linhas, só no Overview; front
   matter byte-idêntico; nenhum valor de token alterado.
2. **Nada commitado, nada staged.** HEAD segue `374c9ba`. `design_system/` está untracked.
3. **Optimistic VF não foi embutida.** Fonte proprietária, não distribuível. A cadeia de
   fallback é a da origem; onde a fonte licenciada não estiver instalada a renderização
   **difere** — está declarado em `EXTRACTION.md`, não maquiado.

## Como reproduzir

```bash
cd design_system && python3 -m http.server 8765
# http://127.0.0.1:8765/design-system.html
```

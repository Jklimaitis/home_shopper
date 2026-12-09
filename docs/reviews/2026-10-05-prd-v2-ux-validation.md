---
title: Parecer de UX — PRD.md v2.0
project: home_shopper
status: parecer — não autoriza implementação, migração, alteração de schema, design system nem commit
author: Shadow (UX / design system)
created: 2026-10-05
task: TASK-PRD-VAL-002
---

# Parecer de UX — `PRD.md` v2.0

**Escopo.** Interface apenas: telas, estados, controles e aderência entre `PRD.md` v2.0,
`DESIGN.md`, `WIREFRAMES.md` e a spec de UX da tela de revisão. Não julga matcher, schema,
LGPD nem infraestrutura — isso é `Knuckles`.

**Objeto.** A frase "Validação pendente: Knuckles (técnico) e Shadow (UX)" (`PRD.md` linha 6).
Este documento é a metade de UX dessa frase.

**Não afirma conformidade WCAG AA.** Não há camada visual aplicada para medir contraste;
a spec de UX §7 já separa o testável do não verificável, e este parecer mantém a separação.

---

## Fontes e hashes (verificados nesta rodada)

| Arquivo | sha256 | Observação |
|---|---|---|
| `PRD.md` | `3b64c8f77511acaa2fa46f8f7b433422d14b5a8e635ad2b5252bef24adce63fe` | v2.0, não commitado; confere com o hash do card |
| `DESIGN.md` | `0461ae5f747c8ede6be7d868b0e4c20913ad9cc7e904690a58b49f1749b9e02a` | camada visual real (781 linhas) |
| `WIREFRAMES.md` | `cb79b969861dcb7b254d87edec004e53eeebf23e1b53ecc10711b4242cd8fc18` | 4 telas + 1 mobile |
| `docs/SPRINTS.md` | — | Sprint 3 (revisão) e Sprint 4 (painel) |
| `docs/superpowers/specs/2026-10-01-review-screen-ux.md` | — | spec de UX da revisão (rodada 3) |
| `docs/superpowers/specs/2026-10-04-price-comparison-dashboard-prd.md` | — | spec do painel (Sprint 4) |
| `docs/reviews/2026-10-03-table-review.md` | — | regras de domínio aprovadas por Jonas |

**Confirmado, não presumido:** `design_system/design-system.html` **não existe** no repositório;
zero `.html`/`.css`/`.js`. A camada visual oficial é `DESIGN.md`. Toda instrução de agente que
cita `@design_system/design-system.html` como "fonte de verdade" está stale e falha em silêncio
(`PRD.md` §10.1 diz isso explicitamente).

> **Handle atualizado — TASK-DS-001 (2026-10-05, Shadow).** O `DESIGN.md` ganhou no Overview um
> parágrafo apontando para a camada executável `design_system/`. Diff de 2 linhas, só no Overview;
> front matter byte-idêntico (10.961 caracteres) e as 43 seções na mesma ordem. O handle desta
> §Fontes passou de `6da2a2d2…` (779 linhas) para
> `0461ae5f747c8ede6be7d868b0e4c20913ad9cc7e904690a58b49f1749b9e02a` (781 linhas). O parágrafo
> acima era verdadeiro quando verificado (01:30–01:45) e está **superado** desde 01:56, quando a
> camada foi extraída.

---

## 1. Veredito por tela

Critério do card: **viável / inviável / indefinido**. "Indefinido" = a tela é construível nos
tokens existentes, mas o PRD não fecha o que ela exibe; "inviável" = há um bloqueio que impede
representar um estado exigido.

| # | Tela | Âncora no PRD | Wireframe | DESIGN.md | Veredito |
|---|---|---|---|---|---|
| 1 | Dashboard (Homepage) | §10.5.1, §6.5 | §1 (+ mobile) | §1 | **Indefinido** — 3 blocos sem fonte |
| 2 | Comparação de Preços | §6.5 (F15–F17), §10.5.2 | §2 | §2 | **Viável** |
| 3 | Detalhe da Loja | §10.5.3 | §3 | §3 | **Indefinido** — coluna "vs Média" sem fonte |
| 4 | Revisão — fila (nível nota) | §6.3.1, F08 | §4 | §4 | **Indefinido** — ações do wireframe contradizem F09 |
| 5 | Revisão — linha (card de decisão) | §6.3.1, F09 | **ausente** | **ausente** | **Inviável** (bloqueio F10) |
| 6 | Confirmação da nota | §6.3.2 | **ausente** | **ausente** | **Indefinido** |
| 7 | Progresso / consolidação parcial | §6.4 (F11–F12), §12 Sprint 3 | **ausente** | **ausente** | **Indefinido** |
| 8 | Upload de nota | F01, §7.1 | só um botão | **ausente** | **Indefinido** |
| 9 | Cobertura incompleta (painel) | §12 Sprint 4 | **ausente** | **ausente** | **Indefinido** |

**Resumo:** de 9 superfícies de interface nomeadas ou exigidas pelo PRD v2.0, **1 é viável**
(Comparação de Preços), **1 é inviável como especificada** (card de revisão por linha), e **7
são indefinidas**. Duas delas (§6.3.2 e Sprint 3) são o próprio entregável do Sprint 3.

---

## 2. As telas cobrem os fluxos descritos? (item 1 do escopo)

### 2.1 Fluxo §7.1 (Ingestão → Revisão → Consolidação)

Percorrendo o `flowchart` de `PRD.md` §7.1 contra as telas existentes:

- **Upload (`202 Accepted + job_id`)** — sem tela. `WIREFRAMES.md` só tem o botão
  `[+ Adicionar nota fiscal]` (§1, linha 54). F01 define a resposta HTTP, não a tela. Não há
  desenho para: seleção de origem (XML / QR / imagem), estado "processando", polling de
  `GET /receipts/{job_id}` (§11.1), nem erro visível (`B1 → "Erro visível ao usuário"`, sem tela).

  > **Nota de atualização (2026-12-06).** Este parecer descreve o PRD v2.0 de 2026-10-05.
  > O upload **tem tela** hoje: `frontend/shell/upload_views.py:53` renderiza
  > `pages/upload_receipt.html` (formulário multipart com CSRF, recusa de arquivo inválido e motivo
  > do servidor visível), coberto por `frontend/shell/tests_upload.py` (7 testes). E a ingestão é
  > **síncrona**: `POST /receipts` responde `201` com o recibo (`api/main.py:2093`), então não
  > existe `202 + job_id` nem polling de `GET /receipts/{job_id}` — a ADR-0006 fixou a ingestão
  > síncrona em 2026-12-04.

- **Checksum / divergência (`IN_REVIEW`)** — o valor aparece no card de nota (`WIREFRAMES.md` §4,
  "Divergência: R$ 0,12"), mas não há desenho de *ação* sobre a divergência. A fila ordena por
  `|divergence_cents|` (spec §1), então a divergência é o primeiro critério de prioridade e o
  segundo elemento visual mais importante — sem tratamento próprio.
- **Decisão por linha (§7.1: `M → O → P`)** — coberta só no nível do texto (§6.3.1 e spec), sem
  wireframe (ver §5 deste parecer).
- **Consolidação parcial (`Q/R → S`)** — **sem tela**. F11/F12 definem o comportamento; nenhuma
  superfície mostra "o que entrou, o que ficou pendente, quanto do total está coberto".
- **Feedback (§6.3.3)** — "mensagem clara quando não há match" e "indicação de cobertura
  incompleta nos relatórios" não têm tela nem componente.

**Conclusão 2.1:** o fluxo §7.1 tem **três etapas sem superfície nenhuma** (upload, consolidação,
feedback de cobertura) e duas com superfície parcial (divergência, decisão por linha).

### 2.2 Fluxo §7.2 (Consulta de Preços)

Estados `D` (vazio), `J/K` (filtros), `L` — mapeados para a tela 2 (Comparação de Preços) e
cobrem F15–F17. Este é o fluxo **efetivamente coberto**. Ressalva: `§7.2` trata a busca como eixo
(`B → Busca produto`) e a tela 1 (Dashboard) é um *feed* sem busca própria; a busca vive em
`nav-top` (`DESIGN.md` §2). Coerente, mas o wireframe do dashboard não desenha resultado de busca.

### 2.3 Tela de revisão — cobertura de fluxo

A spec §3 define **dois níveis** (nota → linha). `WIREFRAMES.md` §4 desenha **só o nível 1** e,
dentro do card de nota, uma tabela que já é uma prévia do nível 2 — na forma de tabela, não de
card. O nível 2 real (candidatos, motivo, diferenças) **não está em nenhum wireframe**.

---

## 3. Estados de revisão — representação visual por tela (item 2 do escopo)

Os quatro estados: **pendente / resolvido / pulado / consolidado parcial**. Onde cada um tem
representação:

| Estado | Fila (nota) | Card de linha | Confirmação | Painel |
|---|---|---|---|---|
| **pendente** | sim — "⚠ Pendente" + contagem (`WIREFRAMES.md` §4) | indefinido — spec §4 descreve, sem wireframe | indefinido | não aparece (correto: §6.5 "não faz matching") |
| **resolvido** | sim — "✓ Match" | indefinido | indefinido | sim — via preço |
| **pulado** | **não representável** | **não representável** | **não representável** | n/a |
| **consolidado parcial** | **não existe na tela** | **não existe** | **não existe** | **não existe** |

### 3.1 "Pulado" não tem representação em nenhuma tela

Isto não é lacuna de wireframe — é **bloqueio de modelo**, e o PRD reconhece:

- `PRD.md` F10: "«Adiada» (pulada) é distinguível de «nunca vista»" está como critério de aceite
  **não atendido**.
- `PRD.md` §13.12 #12: "Representação de «não é nenhum» e «pulada»" → "**Bloqueia a tela de
  revisão completa**".
- spec §6b: "«O usuário viu esta linha e adiou» **não é representável em absoluto**: qualquer
  gravação tiraria a linha de `lines_to_review`... **Não há coluna de adiamento**."
- spec §5: "Não há contador de «puladas» que sobreviva à sessão".

Consequência para a interface: "Pular" **não pode ser apresentado como se encerrasse a linha**
(spec §5), mas o PRD não define *como* o card comunica isso. O rótulo, o estado visual do card e
o que acontece ao reabrir a nota estão em aberto. Hoje **qualquer** desenho de "Pular" é chute.

### 3.2 "Consolidado parcial" não existe em nenhuma tela

`PRD.md` §12 Sprint 3 exige "Progresso: resolvidos / consolidados / pendentes" e "Nota com
pendências **não** é chamada de concluída". §6.4/F11 exige "indicação de cobertura incompleta".
Não há wireframe, não há componente em `DESIGN.md`, e **nenhum dos 4 page designs** de `DESIGN.md`
cobre progresso ou cobertura. É simultaneamente o estado mais novo (não existia quando os
wireframes foram escritos) e o mais ausente.

### 3.3 "Pendente" e "resolvido" na fila contradizem F09

O card de nota em `WIREFRAMES.md` §4 mostra por linha "✓ Match" e "⚠ Pendente" — dois estados.
Mas a spec §6a prova que **"não é nenhum" (resolvido, `reviewed=TRUE`, sem vínculo) e "nunca
revisada" colapsam** em `product_id IS NULL, match_source='NONE'`. Ou seja: o wireframe exibe um
estado ("revisado sem correspondência") que **a tela não consegue distinguir** de "nunca vista".

---

## 4. Responsividade e acessibilidade — o que o PRD não define (item 3)

### 4.1 Acessibilidade

O PRD **não tem seção de acessibilidade**. As regras de acessibilidade estão espalhadas em §10.4
(quatro frases) e o resto está só na spec §7 — que vale para a tela de revisão e não para o
painel. O que o PRD não define e precisa definir:

1. **Foco visível.** `DESIGN.md` só tem `text-input-focused` (linha 269). Não há token de anel de
   foco para botões, chips, linhas de loja ou candidatos de revisão — a spec §8 propõe o papel
   "anel de foco" e diz explicitamente que ele **não existe** como token. Sem ele, foco não é
   nem desenhável nem testável.
2. **Navegação por teclado.** A spec §7 define Tab/setas/Enter para a tela de revisão; o PRD não
   define nada para o painel (tabela do Detalhe da Loja, gráfico, chips).
3. **Rótulo acessível.** A spec §7 exige nome acessível por candidato ("LEITE UHT HERC INTEGRAL
   1L, marca HERC, variante integral, marca coincide, variante não informada"). O PRD não
   menciona leitor de tela em lugar nenhum.
4. **Alvo de toque.** `DESIGN.md` §"Touch Targets" define pills 40–44px, store rows ≥56px. A spec
   §7 exige ≥44×44px para as ações de revisão. **O PRD não fixa nenhum alvo**, e o card de
   revisão (que tem três ações) não é coberto pelos tokens de toque existentes.
5. **Contraste.** Não verificável — correto não afirmar AA (`PRD.md` §10.6, spec §7). Mas o PRD
   precisa declarar que essa verificação é **entregável do Sprint 3/5**, não suposição.

### 4.2 Responsividade

1. **Nenhuma tela do fluxo de revisão tem wireframe mobile.** A única view mobile em
   `WIREFRAMES.md` é o Dashboard (linhas 225–283). A tela mais densa e mais complexa — o card de
   revisão com candidatos e três ações — não tem layout de <480px. `DESIGN.md` §"Breakpoints"
   cobre grids, store rows e charts, **não** cobre card de revisão.
2. **Tabela vs card na revisão.** `DESIGN.md` §4 e `WIREFRAMES.md` §4 usam tabela; a spec §4
   manda "**um card por vez, não uma tabela**". Não há resolução de qual padrão responsivo vale
   (a tabela tem o colapso definido em `DESIGN.md` §"Collapsing Strategy"; o card, não).
3. **`PRD.md` §10.6 admite lacunas** que permanecem abertas: dark mode, timings de animação,
   tokens de biblioteca de gráfico, **navegação mobile não decidida**. Nenhuma delas é bloqueante
   isolada, mas juntas deixam o layout mobile sem contrato.
4. **Wireframe de "produtos similares"** (`WIREFRAMES.md` §2, scroll horizontal) não tem
   comportamento mobile definido.

---

## 5. Contradições entre o PRD v2.0 e o DESIGN.md (item 4)

Todas verificadas nos arquivos, não inferidas.

### 5.1 — `DESIGN.md` descreve a tela de revisão de um jeito que a spec proíbe

`DESIGN.md` §4 "Review Queue (Staging)":

> "Line actions: **select product from dropdown**, confirm match, **discard**."
> "**Bulk confirm** for high-confidence matches."
> "Side-by-side: raw description vs **matched product**."

Contra:

- spec §4: "**Um card por vez, não uma tabela**" — `DESIGN.md`/wireframe desenham tabela.
- spec §4: candidatos são **lista de radio** com estado por atributo — `DESIGN.md` fala em
  **dropdown**.
- spec §5 / F09: as ações são **exatamente três** (Confirmar seleção / Não é nenhum / Pular) —
  `DESIGN.md` fala em **discard** e **bulk confirm**, que **não existem** no fluxo.
- spec §6: **`discarded` não pode ser a decisão de revisão** — o trigger `compute_receipt_divergence()`
  a exclui da soma; usá-la "mudaria o total da nota". Ou seja, o `discard` do `DESIGN.md` é
  semanticamente proibido.
- spec §4: a tela mostra **candidatos** (sugestões calculadas, não persistidas) — `DESIGN.md` fala
  em "matched product" (vínculo único). São coisas diferentes.

**Esta é a contradição mais grave do parecer.** `DESIGN.md` §4 e `WIREFRAMES.md` §4 descrevem um
desenho de revisão **anterior** e incompatível com a spec rodada 3 e com F09/F10. Os dois são
citados como canônicos pelo PRD (§10.1 e §10.5). Um deles está errado e não pode ficar.

### 5.2 Unidade exibida ≠ unidade-base do domínio

- `PRD.md` §10.4: "Nunca exibir preço sem unidade — sempre **`/kg`, `/un`, `/L`**."
- `DESIGN.md` `price-tag-unit` (linha 595): exemplos "**/kg, /un, /L, /100g**".
- `WIREFRAMES.md` §3: "R$ 3,42/**kg**", "R$ 22,90/**kg**"; §1 "R$ 4,49/**kg**".
- Mas o domínio é explícito: `base_unit` tem **exatamente três valores `UN, G, ML`**; "**`KG` e
  `L` não existem no enum**" (`PRD.md` F13, §4.1, §13.5; ADR-0003 §1–§3).
- E a spec do painel §4.2 diz: "Preços são sempre exibidos **por unidade-base (g, ml, un)**".

**Contradição real:** a camada de design exibe `/kg` e `/L`; o domínio armazena `G` e `ML`.
Falta a regra de formatação: converte-se `G`→`kg` para exibição (e a partir de que grandeza)?
Exibe-se `R$/100g`? `R$/g` com 4 decimais? Hoje o mesmo preço tem três grafias concorrentes
(`/kg`, `/g`, `/100g`) e nenhuma é decidida. Isso atinge **toda tela que mostra preço** — é
transversal, não cosmético.

### 5.3 Detalhe da Loja: "vs Média" / "avg price vs market" sem fonte

- `WIREFRAMES.md` §3: coluna "**vs Média**" com valores "↓ 12%", "↑ 2%".
- `DESIGN.md` §3: "avg price **vs market**".
- O schema agrega por **usuário** × produto × loja × dia (`price_refs.user_id`, F14) — não existe
  "média de mercado" nem média entre lojas definida. `PRD.md` não menciona "média" em nenhum
  lugar. A coluna não tem de onde tirar o número.

### 5.4 Painel exibe alertas e economia; o PRD difere/bloqueia ambos

- `WIREFRAMES.md` §1 (Dashboard) mostra `ALERTAS` ("3 quedas, 2 altas"), `ECONOMIA MÉDIA`
  ("R$ 3,42/kg") e cards de alerta detalhados.
- `DESIGN.md` §1 inclui `card-promo-strip` com "alerts summary".
- Mas: a spec do painel §10.5 **tira alertas do MVP** ("Fora do MVP. Próximo ciclo."); `PRD.md`
  §13.12 #15 diz que a camada de comunicação (queda → mensagem) **não tem especificação**; e
  §13.12 #3 registra que `min_30d`/`max_30d` **não têm mínimo de amostras** — "alerta sobre uma
  única compra é ficção". "Economia média" não é definida em canto nenhum (nem como se calcula).

Ou seja: a tela 1 desenha como entregue exatamente o que o PRD v2.0 difere ou declara
não-especificado.

### 5.5 Categorias: 6 (PRD) vs 8 (revisão de domínio aprovada)

- `PRD.md` §6.2.2: "as **6** categorias abaixo. **Limpeza, higiene e pet ficam fora** deste ciclo."
- `WIREFRAMES.md` §1: chips `[Todos] [Laticínios] [Carnes] [Mercearia] [Bebidas] [Hortifruti] [Padaria]`.
- `docs/reviews/2026-10-03-table-review.md` (aprovado por Jonas): "Categorias principais:
  Laticínios, Carnes, Mercearia, Bebidas, Hortifruti, Padaria, **Limpeza e Higiene**."

O conjunto de chips do filtro de categoria está indefinido entre 6 e 8. O mesmo documento aprovado
introduz um fluxo de **sugestão de categoria pelo usuário + fila administrativa** ("A fila
administrativa do catálogo é distinta da revisão da importação de notas") que **não existe em
nenhuma tela** do PRD nem da spec.

> ✅ **RESOLVIDO em 2026-10-05 (decisão D7, card `t_0d928c8c`):** o escopo passa a **8 categorias** —
> Limpeza e Higiene entram (PRD §6.2.2, ADR-0001 e a spec alinhados no mesmo change set);
> pet segue fora. **Pendente com o Shadow:** os chips do filtro em `WIREFRAMES.md` §1 (hoje 6) e o
> fluxo de sugestão de categoria do usuário, que segue sem tela. Registro da decisão em
> `docs/decisions/2026-10-05-escopo-8-categorias-limpeza-higiene.md`.

### 5.6 Número de lojas: 6 redes vs 4 cores de loja

`SPRINTS.md` e o wireframe falam em **6 redes**; `DESIGN.md` define `store-a..store-d` (4) e diz
"Don't use more than 4 store colors in a single chart". A legenda de gráfico com 6 lojas não tem
como ser desenhada dentro da regra do próprio design system. `PRD.md` §1.4.4 ainda aponta a
divergência de contagem (13 vs 15 notas) — o número de lojas no conteúdo de demonstração
depende dessa contagem não resolvida.

### 5.7 Conteúdo de demonstração divergente entre documentos

`PRD.md` §10.5 e a spec do painel §7.1 mostram "Sacolão Vila Carrão" como melhor preço;
`WIREFRAMES.md` §2 mostra "Pão de Açúcar". Divergência de baixa severidade (é conteúdo de
exemplo), mas confirma que `WIREFRAMES.md` não é derivado do PRD v2.0.

---

## 6. Aderência dos `WIREFRAMES.md` aos estados do Sprint 3 (ponto de atenção do card)

**Verificado: os wireframes não foram escritos contra os estados de revisão/consolidação
parcial.** Evidência:

1. `WIREFRAMES.md` §4 desenha a revisão como **fila de notas com tabela de linhas** e as ações
   `[Confirmar todos] [Revisar pendentes] [Descartar]`. Nenhuma das três existe em F09:
   - "Confirmar todos" é **bulk confirm** — proibido pelo desenho de decisão por linha (a spec §5
     exige candidato selecionado para habilitar "Confirmar seleção"; "Não é nenhum" pede
     confirmação inline).
   - "Descartar" é `discarded`, que a spec §6 prova ser **outro conceito** e proibido para decisão.
   - "Revisar pendentes" não é ação do fluxo.
2. **Não há wireframe do card de linha** (spec §4), que é a tela real de decisão. O nível 2, que a
   spec chama de "a tela de linha, não a de nota", está ausente.
3. **Os estados novos não aparecem**: "pulado" (§3.1 acima) e "consolidado parcial" (§3.2) não
   existem em nenhum wireframe.
4. `DESIGN.md` §4 **repete o mesmo desenho antigo** (dropdown, discard, bulk confirm) — logo o
   desvio não é só do wireframe; a camada de design também precisa ser corrigida, e o card **não
   autoriza alteração de design system**. Isso **exige card próprio**.

Conclusão: a aderência é **parcial e insuficiente**. A fila (nível nota) serve de base, mas a
tela de decisão, os dois estados novos e o estado consolidado parcial precisam ser desenhados
do zero contra a spec rodada 3, e `DESIGN.md` §4 precisa ser reescrito.

---

## 7. Lista explícita — o que o PRD precisa definir e hoje não define

Ordenado por dependência. Itens 1–4 são **bloqueantes** da tela de revisão (Sprint 3).

1. **Formato de exibição de preço por unidade-base.** `G`/`ML` (domínio) → `/kg` `/L` `/100g` `/g`
   (design)? Regra de conversão, casas decimais e quando usar qual. Afeta todas as telas.
2. **Representação visual de "pulado".** Há bloqueio de modelo (F10/§13.7). Enquanto aberto, o
   PRD deve declarar o comportamento da interface: "Pular" desabilitado? presente mas efêmero? e
   o que o card mostra ao reabrir a nota.
3. **Representação visual de "não é nenhum" vs "nunca revisada".** Mesma origem (F10). O wireframe
   atual afirma um estado que a tela não consegue produzir.
4. **Componentes da tela de revisão.** `DESIGN.md` não tem: card de candidato, radio de candidato,
   indicador por atributo (coincide / diverge / não informado), cabeçalho de nota, barra de três
   ações, tela de confirmação. A spec §8 propõe papéis semânticos; **nenhum existe como token**.
   E a regra "não depender de cor" (ícone + texto por estado) precisa de token próprio.
5. **Mapeamento das ações de revisão para botões.** `DESIGN.md` reserva `colors.primary` para
   melhor preço; então "Confirmar seleção" **não pode** ser `button-buy-cta` (cobalto). Qual token
   é primário/secundário/terciário da revisão? E "Não é nenhum" é afirmação forte — que padrão
   visual de "destrutivo/atenção" (`badge-attention`? `colors.critical`?) ele usa?
6. **Tela de Confirmação da nota (§6.3.2)** — resumo, resolvidos vs pendentes, confirmação final:
   sem wireframe, sem componentes, sem estados.
7. **Progresso e cobertura incompleta.** "resolvidos / consolidados / pendentes" (§12 S3) e
   "cobertura incompleta" (§6.4, §12 S4): onde aparecem, em que formato, em quais telas.
8. **Estado "cobertura incompleta" no painel.** A spec do painel §7.3 define só vazio/carregando/
   erro; o PRD exige o quarto estado. Precisa entrar na spec do painel.
9. **"vs Média" do Detalhe da Loja** — definir a fonte do número, ou remover a coluna.
10. **Conjunto de categorias do filtro** — **resolvido em 2026-10-05: 8 categorias** (D7, card
    `t_0d928c8c`); falta só o reflexo em tela (`WIREFRAMES.md` §1, chips) e o fluxo de
    sugestão de categoria do usuário (fila administrativa) — existe em domínio, não em tela.
11. **Upload de nota (F01) e estado de job** (`GET /receipts/{job_id}`): tela de envio, estado
    "processando", erro visível (§7.1 `B1`).
12. **Acessibilidade como seção do PRD**, não como frases soltas: foco visível (token), teclado,
    rótulo acessível, alvo de toque mínimo, e a declaração de que contraste é entregável de
    verificação (não afirmação).
13. **Wireframe mobile do fluxo de revisão** — a única view mobile é o Dashboard.
14. **Dark mode, timings e navegação mobile** — já admitidos como lacuna em §10.6; decidir ou
    adiar explicitamente.
15. **Contradição do `DESIGN.md` §4** — reescrever a página de revisão contra a spec rodada 3.
    (`DESIGN.md` está fora da autorização deste card; precisa de card próprio.)

---

## 8. O que está consistente (para não deixar a impressão de que nada serve)

- Os **nomes de token** listados em `PRD.md` §10.2/§10.3 existem em `DESIGN.md` (conferi um a um:
  `primary`, `primary-deep`, `fb-blue`, `price-drop/rise/stable`, `best-price`, `store-a..d`,
  `canvas`, `surface-soft`, `hairline`, `hairline-soft`, `price-display`, `subtitle-lg`, `body-md`,
  `price-unit`, `rounded.full/xxxl/xl`, `nav-top`, `search-pill`, `filter-chip(-active)`,
  `card-price-comparison`, `card-product`, `card-stat`, `card-chart`, `card-promo-strip`,
  `store-row(-best)`, `badge-best-price`, `badge-price-*`, `price-tag(-unit)`, `button-primary`,
  `button-buy-cta`, `button-pill-tab`, `table-*`, `chart-line`, `chart-grid`, `tooltip`,
  `empty-state`, `skeleton`).
- As **regras de interface** de `PRD.md` §10.4 batem com o "Do/Don't" de `DESIGN.md`: preço como
  maior elemento, unidade sempre presente, `primary` escasso, variação sempre com seta **e** texto,
  pill em tudo, sem sombra em card, não esconder "estável".
- **F16** (`store-row-best` + `badge-best-price`) bate exatamente com `DESIGN.md` §Do.
- A separação "cor nunca sozinha" (`PRD.md` §10.4, spec §4/§7) está alinhada entre os dois e é a
  decisão de acessibilidade mais bem sustentada do conjunto.
- `DESIGN.md` **tem** `button-secondary` e `button-ghost` — que servem para as ações secundária e
  terciária da revisão. O problema não é ausência de primitivas; é **falta de mapeamento no PRD**
  (item 5 da §7).

---

## 9. Veredito final de UX

O `PRD.md` v2.0 é **coerente como documento de domínio e honesto sobre suas próprias lacunas**
(§13.12 lista 15, e várias estão corretas). Como especificação de **interface**, ele fica
**incompleto no ponto de maior risco do produto**: a tela de revisão é o entregável do Sprint 3,
e hoje ela depende de dois estados (pulado, não-é-nenhum) **sem representação de modelo** e de
**componentes que não existem** no design system. Além disso, `DESIGN.md` §4 e `WIREFRAMES.md` §4
descrevem uma revisão **incompatível** com a spec rodada 3.

A tela de **Comparação de Preços** (Sprint 4) é o único fluxo realmente pronto para construção, e
mesmo ele depende da decisão de formatação de unidade (§5.2).

**Recomendação de encaminhamento** (roteamento é do Robotinik — não criei cards):

- **Bloqueantes de revisão → Knuckles/TASK-TESTE-04-A:** itens 1–3 da §7 (formato de unidade;
  F10 "pulado" e "não é nenhum").
- **Design system → Shadow, card próprio:** item 4/5 (§7) + reescrita de `DESIGN.md` §4
  (não autorizada por este card).
- **PRD → Tails:** itens 6–14 (§7) entram como seções novas do PRD v2.0.
- **Já existe card técnico de correção numérica** (contagem de notas, §5.6) — é de Knuckles.

Nada neste documento autoriza implementação, migração, alteração de schema, alteração do design
system ou commit.

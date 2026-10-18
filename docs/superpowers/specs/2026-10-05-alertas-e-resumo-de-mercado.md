---
title: Spec — Camada de comunicação: Resumo Geral, mercado mais barato, cesta e notificação
project: home_shopper
status: proposed
created: 2026-10-05
task: TASK-SPEC-D5
---

# Spec — Camada de comunicação (D5)

## Estado do documento

Especificação de **produto e modelo de dados** para a camada de comunicação de queda de
preço. Responde às quatro perguntas do Jonas (2026-10-05): (1) o relatório "Resumo Geral",
(2) "mercado mais barato", (3) cesta básica, (4) notificação. Fecha a modelagem, escolhe o
número mínimo de amostras e define a ordem de alimentação.

**Não autoriza implementação.** Nada aqui cria view, coluna ou dado. Cada objeto novo é
**classificado** (view / tabela / função / coluna) e justificado, mas o DDL é de outro card.
Onde há decisão de negócio, ela está marcada `DECISÃO`; onde há fato medido, está marcada
`MEDIDO` **com a consulta no Apêndice A** — todo número `MEDIDO` deste documento é
reproduzível a partir do banco canônico com o SQL de lá.

**Relação com os documentos existentes.** Isto resolve — em nível de especificação — a
lacuna `PRD.md §13.12 #15` ("camada de comunicação: queda de preço → mensagem, com
deduplicação e janela de silêncio"), hoje sem especificação. A spec do painel
(`2026-10-04-price-comparison-dashboard-prd.md`) tirou alertas e cesta do MVP (§10.5, §10.6)
por "requer tempo real" e "escopo grande demais"; esta spec **mantém a exclusão do MVP do
painel** mas a justifica com medição, e define o caminho para os ciclos seguintes. O
`SPRINTS.md` §6 (Sprint 4 "Analytics e Dashboard") ainda promete alerta e cesta no Sprint 4:
**o `SPRINTS.md` é a expectativa a corrigir por esta spec**, não o contrário.

---

## 0. Estado medido — leia isto antes de qualquer coisa

Tudo abaixo foi consultado em **2026-10-05** no banco canônico `home_shopper-db`
(container Compose, base `home_shopper` — decisão aceita em
`docs/decisions/2026-10-05-canonical-database.md`). Comando: `docker exec home_shopper-db
psql -U home_shopper -d home_shopper`.

### 0.1 Contagens

`MEDIDO` (consulta A.1):

| Objeto | Valor | Observação |
|---|---|---|
| `price_refs` | **0** | a tabela que todas as telas leem está vazia |
| `price_alerts` | **0** | nenhum alerta jamais gravado |
| `line_items` | 573 | camada confiável, carregada |
| `purchase_notes` | 15 | doze meses de compras, não um fluxo |
| `stores` | 7 | |
| `products` | 384 | |
| `presentations` | 384 formas + 393 mapeamentos (`presentation_sources`) | |
| `categories` | **0** | o filtro de categoria (F17) **não tem dado** |
| `users` | 1 | `users.email` NOT NULL — o e-mail existe |

### 0.2 Cobertura de comparação — o número que decide a spec

`MEDIDO` (consulta A.1):

| Produtos por nº de lojas | Produtos |
|---|---|
| 1 loja | **376** |
| 2 lojas | 7 |
| 3 lojas | 1 |
| **2+ lojas (comparáveis)** | **8** |

Os 8 comparáveis: `cenoura kg` (3 lojas, `G`), `abacate kg` (`G`), `cebola kg` (`G`),
`cr leite italac 200g` (`UN`), `mamao formosa kg` (`G`), `pao frances kg` (`G`),
`pao panco forma 500g` (`UN`), `sacola verde sp 48x5` (`UN`).

Leituras obrigatórias:

- **2,1% dos produtos têm qualquer comparação entre lojas** (8/384). "Qual loja é mais
  barata" é, hoje, um número sem base.
- **5 dos 8 comparáveis são vendidos a peso** (itens `kg`). A comparação, quando existe,
  é de hortifruti a granel — não de mercearia.
- Concentração: **Sacolão Vila Carrão = 365 das 573 linhas (63,7%) e 8 das 15 notas**.
  Qualquer "média de mercado" é, na prática, a média de uma loja.

### 0.3 Densidade temporal

`MEDIDO` (consultas A.2) sobre `v_price_aggregation` (o que `price_refs` *seria*, se
alimentada):

| Medida | Valor |
|---|---|
| Linhas que `price_refs` teria | **480** |
| Pares (produto, loja) | 393 |
| Pares com 1 só observação | **340** |
| Pares com ≥2 observações | 53 |
| Transições (observação vs. anterior, mesmo par) | 87 |
| Transições dentro de **30 dias** | 35 |
| Transições dentro de 60 dias | 45 |
| Gap mediano entre observações | **49 dias** |
| Gap mínimo / máximo | 8 / 322 dias |
| Pares com ≥2 observações em qualquer janela de 30 d | **25** |
| Pares com ≥3 observações em qualquer janela de 30 d | **5** |
| Observações nos últimos 30 d (≥ `max(ref_date) − 30 d`) | 37 |

A série é **esparsa e lenta**: a mediana de 49 dias entre duas observações do mesmo par
significa que uma janela fixa de 30 dias deixa a maioria dos pares de fora. **Uma "cotação
de bolsa" sobre esta base não existe** — o que existe é um punhado de movimentos em
hortifruti.

### 0.4 Frescor da comparação entre lojas

`MEDIDO` (consulta A.3) — pares de lojas que compartilham o mesmo produto, distância entre as
**últimas** observações de cada loja (a definição de frescor fixada em §1.1; a alternativa de
"menor distância entre quaisquer observações" é medida e descartada em §3.3, porque muda o
resultado):

| Distância entre as observações | Pares de loja |
|---|---|
| ≤ 90 dias | **2** |
| ≤ 180 dias | 5 |
| Total de pares | 10 |

Ou seja: comparar "o mesmo produto em duas lojas" hoje compara, quase sempre, **preços
observados com meses de diferença** (a maioria entre 138 e 256 dias). Comparar dois preços
de estações de mercado diferentes não é comparar — é uma subtração de dois números que não
se referem à mesma coisa.

### 0.5 O que não existe no código

- **`price_refs` não tem alimentador.** A view `v_price_aggregation` (`db/002`) existe, mas
  nada a consome: `scripts/load_receipts.py` (o único caminho de carga versionado) **não
  menciona `price_refs`**. O batch `line_items → price_refs` **não existe**.
- **`min_30d` / `max_30d` / `var_pct_30d` não têm produtor** (achado **A-1** do parecer
  técnico `docs/reviews/2026-10-05-prd-v2-technical-validation.md`). As colunas existem e
  `v_current_prices` as lê, mas nenhuma view, função ou trigger as calcula. Hoje elas são
  **sempre NULL**. Isto é maior do que a lacuna "sem mínimo de amostras" que o `PRD §13.12
  #3` registra: não é só o mínimo que falta — é o cálculo.
- **`categories` vazia.** O filtro de categoria do painel não filtra nada.
- **`price_alerts` não tem chave de deduplicação.** Só `pk_price_alerts` e
  `idx_price_alerts_unread`. Nada impede o mesmo alerta ser gravado duas vezes.
- **Não há canal de push.** Web app sem service worker; `users.email` existe mas **não há
  coluna de consentimento/opt-in** para envio.

### 0.6 Consequência honesta

A tela descrita pelo Jonas é boa e implementável — **mas não com o dado de hoje**. Com
cobertura de 2,1% e frescor de comparação quase todo acima de 90 dias, um painel que
renderiza "índice de altas e baixas", "mercado mais barato" e "cesta" entregaria números
plausíveis sobre base vazia. Isso é exatamente o que o `PRD §13.8` proíbe: "sem indicação
de cobertura incompleta nos relatórios, o ganho vira mentira". **A cobertura é a primeira
decisão desta spec, não um rodapé.**

---

## 1. Regra transversal — cobertura é elemento de 1ª classe

`DECISÃO`. Vale para **todo** número desta camada. Nenhum card publica um número sem o seu
denominador ao lado.

### 1.1 Definições

| Termo | Definição |
|---|---|
| **Observação** | uma linha de `price_refs` = um preço de referência por (usuário, produto, loja, dia) |
| **Preço de referência** | `price_refs.base_price` — média **ponderada pela quantidade** (ADR-0003 §5) |
| **Par** | (produto, loja) para um usuário. A unidade de comparação de preço |
| **Comparável** | produto com observação em **≥2 lojas** (`v_best_price` já usa `HAVING count(*) > 1`) |
| **Cobertura de comparação** | comparáveis ÷ produtos observados |
| **Movimento** | última observação − observação anterior **do mesmo par**, dentro da janela de 30 d |
| **Frescor** | distância entre as **últimas** observações de cada loja para o produto comparado (a observação mais recente de cada lado). **Não** é a menor distância entre *quaisquer* observações do par — a escolha é decisiva (§3.3) |
| **Loja fresca (para um produto)** | loja cuja **última** observação do produto está a ≤90 d da última observação de **pelo menos uma outra** loja que também tem o produto — o mesmo Frescor acima, aplicado por produto. Um produto com **≥2 lojas frescas** é elegível ao `BEST_PRICE` (§5.1). Distinto do §3.2 (≥3 produtos frescos em comum **por loja**, para o ranking) |

`MEDIDO` hoje: cobertura de comparação = **8/384 = 2,1%**.

### 1.2 Contrato de exibição (não-negociável)

1. Todo card mostra `n` (numerador) e `N` (denominador). "83% em baixa" não aparece; "5 de 6
   com movimento em baixa" aparece.
2. **Denominador mínimo para virar percentual: 10.** Abaixo disso o card mostra a contagem
   crua. Um percentual sobre 3 produtos é uma mentira com cara de estatística.
3. Card sem base para o número entra em estado **"cobertura insuficiente"**: mostra o que
   falta e como conseguir (registrar mais notas), nunca um zero nem um traço mudo. Zero e
   "sem dado" são coisas diferentes.
4. Todo card de preço mostra a **data do último dado** (`max(ref_date)`), não "hoje". O dado
   é um registro histórico, não um feed.
5. **Frescor máximo para comparar dois preços entre lojas: 90 dias** (`DECISÃO`). Frescor é a
   distância entre as **últimas** observações de cada loja (§1.1) — não a menor distância entre
   observações quaisquer. Justificativa:
   um trimestre é o limite em que o preço de um item ainda se refere à mesma condição de
   mercado; acima disso o horrifruti, em particular, muda por safra. Com 90 d, hoje há
   **2 pares de loja** (§0.4) — e o card diz isso.

---

## 2. Pergunta 1 — Relatório "Resumo Geral" (a view)

`DECISÃO`. Uma **tela de relatório** na home, não um pop-up. O pop-up (§5) é um canal
derivado dela. O relatório é a fonte da verdade; a notificação é um lembrete de que ele
mudou.

### 2.1 Composição

Sete cards, em ordem de prioridade (a ordem é a decisão):

| # | Card | Dado | Estado hoje |
|---|---|---|---|
| 1 | **Cobertura de comparação** | comparáveis / observados | 8 / 384 — **cobertura insuficiente** |
| 2 | **Preços em baixa** | nº e % de pares com movimento ≤ −10% na janela de 30 d | base: 35 transições, 3 em queda |
| 3 | **Preços em alta** | nº e % de pares com movimento ≥ +10% | base: 35 transições, 3 em alta |
| 4 | **Estáveis** | pares com movimento dentro de ±10% | 29 de 35 |
| 5 | **Mercado mais barato** | ranking de lojas (§3) | nenhuma loja atinge o mínimo → insuficiente |
| 6 | **Cesta** | comparação da mesma cesta entre lojas (§4) | só existe se o usuário montar uma cesta |
| 7 | **Frescor do dado** | última compra; observações em 30/90 d | última nota 2026-09-25; 37 linhas em 30 d |

**Card 1 é o primeiro por decisão, não por acaso.** Se a cobertura é 2,1%, o usuário precisa
saber disso antes de ler os cards 2–5, senão lê um painel cheio como se fosse representativo.
Isto é a exigência do `PRD §13.8` materializada em UI.

### 2.2 A setinha verde/vermelha — qual dado, qual janela, qual comparação

`DECISÃO` (as três respostas explícitas que a spec do painel deixou abertas):

- **Qual dado:** `price_refs.base_price` (ponderado) da **última** observação do par,
  comparado à observação **imediatamente anterior do mesmo par**.
- **Qual comparação:** **vs. a observação anterior do mesmo par** — *não* vs. média do
  usuário, *não* vs. média de mercado, *não* vs. média de 30 dias.
  - *Por que não "vs. média do usuário":* não existe "média do usuário" definida; seria uma
    média de produtos diferentes (§5.3 do parecer de UX).
  - *Por que não "vs. média de mercado":* não existe média de mercado no schema — `price_refs`
    agrega por usuário × produto × loja × dia (F14). Inventar uma agora seria fabricar a
    referência (mesmo parecer, §5.3).
  - *Por que não "vs. média de 30 dias":* a série não sustenta uma média de 30 dias. Mediana
    de 49 dias entre observações; 340 de 393 pares têm **uma** observação. Uma média de janela
    com um ponto é o próprio ponto — de novo ficção.
- **Qual janela:** as duas observações têm de estar a **≤ 30 dias** uma da outra (a janela que
  dá nome a `min_30d`/`max_30d`). Fora disso o par não vota no índice.

**Regra de cor** `DECISÃO`:

| Condição | Render |
|---|---|
| `var ≤ −10%` | seta **verde** para baixo (queda = bom) |
| `−10% < var < +10%` | "estável" (sem seta colorida) |
| `var ≥ +10%` | seta **vermelha** para cima |
| par sem movimento válido na janela | "sem base de comparação" (não é zero, não é estável) |

O limiar de ±10% é `DECISÃO`: abaixo disso o movimento é ruído de captura (arredondamento de
linha, variação de balança) — o próprio ADR-0003 §5 alerta contra "alerta falso". O limiar é
política, revisável quando houver mais dado.

### 2.3 Cobertura insuficiente — o que a tela faz

`DECISÃO`, por card:

- **Card 1 (cobertura):** sempre visível. Abaixo de 10 comparáveis, mostra
  "8 de 384 produtos podem ser comparados entre lojas". Não é erro — é o estado.
- **Cards 2–4 (índice):** se o nº de pares com movimento válido < 10, mostra a contagem
  ("3 quedas, 3 altas, 29 estáveis em 35 pares"), não o percentual. Hoje: contagem.
- **Card 5 (mercado):** nenhuma loja atinge o mínimo (§3.3) → card em estado
  "cobertura insuficiente", com o nome do mínimo que falta e o nº atual.
- **Card 7 (frescor):** sempre visível, é o aviso de que o dado é de 2026-09-25.

---

## 3. Pergunta 2 — "Mercado mais barato"

### 3.1 O problema

"Loja X tem o preço médio mais baixo" **não pode** ser a média crua dos preços por loja:
Sacolão tem 217 produtos, Atacadão tem 4. A média de uma cesta de 217 itens e a de 4 itens não
se comparam, e a loja com poucos itens fica "mais barata" por definição. O outlier que a
pergunta chama de "Loja X tem 4 produtos" é exatamente o erro.

### 3.2 Regra proposta (avaliada e escolhida)

`DECISÃO`. Duas condições para uma loja entrar no ranking:

1. **Frescor:** as **últimas** observações de cada loja para o produto em comum estão a
   **≤ 90 dias** uma da outra (§1.1, §1.2 item 5). É a definição de frescor do §1.1 — a
   distância entre as observações mais recentes de cada loja, *não* a menor distância entre
   quaisquer observações (§3.3 mede as duas e mostra que a escolha decide o card).
2. **Mínimo de produtos em comum: 3.** Uma loja só é ranqueada sobre produtos que ela
   **compartilha** com pelo menos outra loja, e precisa de **≥3** desses. Com 1 produto, um
   preço outlier define o ranking; com 3, o ranking já resiste a um ponto estranho.

O ranking é o **índice por produto** (mesmo conjunto de produtos para as lojas comparadas):
para cada produto em comum, normaliza-se o preço da loja pelo menor preço observado e reduz-se
por produto, não por contagem. Assim uma loja não ganha por ter mais produtos — ganha por ser
mais barata **nos produtos que ambas têm**.

O card mostra, sempre: `n` produtos em comum, o intervalo de datas observadas, e o índice.
Nunca um preço médio absoluto isolado.

### 3.3 Estado hoje — a resposta honesta

`MEDIDO` com a regra acima (consulta A.4):

| Loja | Produtos compartilhados (qualquer data) | Produtos compartilhados frescos (≤90 d) |
|---|---|---|
| Sacolão Vila Carrão | 7 | 1 |
| Sonda | 5 | **2** |
| Sendas | 3 | **1** |
| Cia Brasileira | 1 | 0 |
| Atacadão | 1 | 0 |

Nenhuma loja atinge **3 produtos em comum frescos**. **O card "mercado mais barato" fica em
cobertura insuficiente** — e a spec diz isso, em vez de eleger a Sacolão "mais barata" porque
tem 7 dos 8 produtos.

**A definição de frescor decide este número — por isso ela está fixada em §1.1.** Os dois
únicos pares de loja frescos hoje são `cebola kg` (Sacolão–Sonda, 31 d) e `cenoura kg`
(Sendas–Sonda, 84 d). Repartindo por loja, as duas definições dão:

| Definição de frescor | Sacolão | Sonda | Sendas | Alguma atinge 3? |
|---|---|---|---|---|
| **Última observação por loja** (§1.1 — escolhida) | 1 | 2 | 1 | **não** |
| Menor distância entre quaisquer observações | 4 | 4 | 1 | **sim** (Sacolão e Sonda) |

Sob "menor distância", Sacolão e Sonda passariam do mínimo de 3 e o card **sairia** de
"cobertura insuficiente" — contradizendo a leitura de §0.4. A escolha não é cosmética: ela
decide se o card existe. Ficou a **última observação por loja** porque comparar preços entre
lojas é comparar a *situação mais recente de cada uma*; a menor distância entre observações
antigas pode ser coincidência de calendário (duas notas de meses diferentes que caíram perto),
não preço comparável. A consulta A.4 traz as duas versões.

### 3.4 Alternativas descartadas

| Alternativa | Por que não |
|---|---|
| Média crua de todos os preços por loja | cestas diferentes; premia a loja com poucos itens |
| Loja com mais itens "mais baratos" | conta o outlier; uma loja ganha por variedade |
| Menor preço de qualquer produto | 1 produto elege a loja — o erro que a pergunta nomeia |
| Ignorar o frescor | compara preços de meses diferentes (§0.4: 8 de 10 pares > 90 d) |

---

## 4. Pergunta 3 — Cesta básica

### 4.1 O que é uma "cesta" — duas alternativas avaliadas

**Alternativa A — cesta de referência (DIEESE / CONFA / IBGE).**
A cesta básica do DIEESE tem 13 itens com quantidades definidas (Lei 185/1936 / Decreto
399/1938) e é uma referência de **direito do trabalhador**, não de consumo real. Para usá-la
seria preciso: (i) uma tabela mapeando cada item de referência a um produto canônico;
(ii) GTIN ou categoria para automatizar o mapeamento — hoje `categories` está **vazia** e os
129 identificadores observados (`db/006`) foram gravados com `reviewed = false`, ou seja,
vínculo mecânico ainda não confirmado por humano. O mapeamento seria manual e frágil, e
mesmo pronto responderia "quanto custa a cesta legal", não "onde é mais barato **a minha**
compra".

**Alternativa B — cesta do usuário.**
O usuário monta a própria cesta (lista de `(produto, quantidade)`); o sistema compara **a
mesma cesta** entre as lojas que ele já registrou.

### 4.2 Decisão

`DECISÃO`. **A cesta do usuário (B) é a especificada.** A cesta de referência (A) fica como
**preset futuro** (Phase 2), pré-preenchendo a cesta do usuário com os 13 itens, nunca como
comparação separada.

**Justificativa:**
- (B) é comparável **por construção**: mesmos itens, mesmas quantidades. Não precisa de
  mapeamento nacional nem de GTIN.
- (B) reusa exatamente a maquinaria de cobertura (§1): a comparação da cesta é o caso
  "mesmo produto, lojas diferentes" já limitado por frescor e mínimo de produtos em comum.
- (A) não responde à pergunta do usuário ("onde a **minha** cesta é mais barata") e depende de
  dado que não existe.

### 4.3 Regra de comparação da cesta

`DECISÃO`. Para uma cesta do usuário, por loja:

- Retorna o **total dos itens que a loja tem** e **a cobertura** (`k de n itens`).
- **Nunca extrapola** o total para os itens ausentes. Somar os que existem e chamar de "total
  da cesta" é a mentira clássica de comparação de cesta.
- A loja só entra se tiver **≥1 item** da cesta; o selo "mais barata" só aparece quando **a
  cobertura é igual** entre as lojas comparadas. Coberturas diferentes → mostra `k/n`, não um
  vencedor.
- Frescor: mesmas 90 dias (§1.2). Itens velhos contam para a cobertura, mas o total só usa
  preços frescos — e o card diz quantos itens foram excluídos por frescor.

### 4.4 Estado hoje

Com 8 comparáveis no total, uma cesta realista de supermercado teria a maioria dos itens em
uma loja só. A comparação de cesta hoje é, quase sempre, "esta loja tem 5 dos 12 itens".
**A cesta entra após a cobertura (§8), não antes.**

---

## 5. Pergunta 4 — Notificação

### 5.1 O que dispara

`DECISÃO`. Um alerta nasce de um **movimento válido** (§2.2) que cruza o limiar. Antes da
tabela, as duas definições que faltavam — sem elas a coluna "hoje" não fecha:

- **Loja fresca (para um produto):** loja cuja **última** observação do produto está a **≤ 90 d**
  da última observação de **pelo menos uma outra** loja que também tem o produto — é a mesma
  regra de frescor do §1.1/§1.2 item 5, aplicada por produto. Um produto com **≥2 lojas
  frescas** é elegível ao `BEST_PRICE`.
- **Alertável hoje:** além de ser candidato na base, o evento passa pelo corte de idade do
  §5.3.3 — a observação mais recente do conjunto comparado não pode ter mais de **30 d** que a
  consolidação corrente. O corte é **só da notificação**: o relatório (§2.3) mostra o candidato
  com a data ao lado (§1.2 item 4), a notificação exige que ele seja recente.

Não confundir com o §3.2/§3.3: o `BEST_PRICE` é **por produto** e precisa de duas lojas
comparáveis *para aquele produto*; o ranking "mercado mais barato" é **por loja** e exige massa
(§3.2: ≥3 produtos frescos em comum). São perguntas diferentes com o mesmo dado.

| `alert_type` | Condição | Hoje — candidatos na base | Hoje — alertáveis (§5.3.3) |
|---|---|---|---|
| `PRICE_DROP` | movimento válido (§2.2: ≤30 d entre as duas obs.) e `var ≤ −10%` | **3** (§0.3, A.2) | **0** — os 3 têm a obs. mais recente a 291–313 d (A.5) |
| `PRICE_RISE` | idem, `var ≥ +10%` | **3** (§0.3, A.2) | **0** — os 3 têm a obs. mais recente a 99–313 d (A.5) |
| `BEST_PRICE` | a loja mais barata de um produto com **≥2 lojas frescas** mudou | **2 produtos** — `cenoura kg`, `cebola kg` (A.5) | **0** — o conjunto fresco tem a obs. mais recente a 107 d (cebola) e 257 d (cenoura) (A.5) |

Ou seja: **hoje a notificação dispara zero**, mas por dois motivos distintos — os candidatos de
movimento existem e são velhos; o `BEST_PRICE` tem produtos elegíveis e nenhum recente. Nos dois
casos o corte é de data, não de ausência de dado. A linha `BEST_PRICE` mede a **elegibilidade do
produto** (não há histórico de avaliação para dizer que a loja mais barata já mudou alguma vez).

`price_alerts.alert_type` **já aceita** exatamente esses três valores
(`ck_price_alerts_type`, `db/002`). O vocabulário do schema está correto e não muda.

A avaliação é **batch**, após cada consolidação de nota — nunca em tempo real
(spec do painel §10.4: "processo batch, não em tempo real"). "Tempo real" seria um requisito
sem fonte: o usuário compra semanalmente, e o preço de referência só muda quando entra nota.

### 5.2 Canal — alternativas avaliadas

| Canal | Disponibilidade | Veredito |
|---|---|---|
| Push web | web app sem service worker/push | **indisponível** |
| E-mail | `users.email` NOT NULL; Gmail conectado | **viável, mas sem consentimento**: não há coluna de opt-in; enviar sem opt-in é problema de LGPD e de confiança |
| Badge in-app | já cabe no schema (`read BOOLEAN`) | **escolhido para o MVP** |
| Só o relatório | o Resumo Geral sempre existe | **fallback** — é o que o badge aponta |

`DECISÃO`:
- **MVP: badge in-app.** O alerta grava em `price_alerts` e aparece como contador no Resumo
  Geral. `read` marca a leitura. Nenhum e-mail é enviado.
- **Phase 2: e-mail**, condicionado a uma coluna de opt-in explícito (`users.alert_email_opt_in`
  ou tabela de preferências) e a um link de descadastro. Sem opt-in, não há envio.

### 5.3 Janela de silêncio e deduplicação

`DECISÃO`:

1. **Silêncio por par:** no máximo **1 alerta por (usuário, produto, `alert_type`) a cada 7
   dias**. Um preço que oscila toda semana não vira sete mensagens.
2. **Silêncio global:** no máximo **1 alerta por usuário por dia** (digest). O excedente
   entra no dia seguinte ou é descartado — mas não é enviado.
3. **Não alertar dado velho:** nenhum alerta cujo par esteja fora da janela de 30 d (§2.2)
   ou cuja observação mais recente tenha mais de 30 d que a consolidação corrente.
4. **Deduplicação:** a chave natural do alerta é
   `(user_id, product_id, alert_type, período)`, com `período` = semana ISO da última
   observação. O schema **não tem** essa chave hoje (§0.5). É a mudança de schema pedida em
   §7, na linha `price_alerts.dedup_key` (coluna nova + índice UNIQUE).

### 5.4 `price_alerts` serve ou precisa de estrutura nova?

`DECISÃO`. **Serve como registro de entrega; precisa de colunas, não de tabela nova.** O que
já está certo:

- `alert_type` com os três valores ✓
- `read BOOLEAN` para o estado in-app ✓
- `price_ref_id ... ON DELETE SET NULL` — o alerta **sobrevive** ao recálculo de `price_refs`,
  que é o comportamento certo: reprocessar não deve reenviar. O comentário do `db/002` já
  documenta que isso é deliberado ✓
- `fk_price_alerts_user ... ON DELETE CASCADE` — alerta é histórico de compra, apaga com a
  conta (LGPD) ✓

O que falta (colunas novas, migração):

- `dedup_key TEXT` + índice UNIQUE — a chave do §5.3.4.
- `channel TEXT` — `in_app` no MVP, `email` no Phase 2. `read` hoje confunde "lido no app" com
  "entregue por e-mail"; separar os dois.
- `delivered_at TIMESTAMPTZ` — quando saiu pelo canal; `read` é quando o usuário leu.

**Não criar tabela nova.** `price_alerts` já é o registro de entrega; uma segunda tabela de
entrega duplicaria a identidade do alerta.

---

## 6. O mínimo de amostras

A pergunta é: *quantas observações antes de um número (e um alerta) deixar de ser ficção?*

`MEDIDO` — o que existiria com cada mínimo, na janela de 30 dias:

| Mínimo | Pares que atendem |
|---|---|
| ≥2 observações | **25** |
| ≥3 observações | **5** |

### 6.1 Decisão

`DECISÃO`, dois números porque são duas perguntas diferentes:

1. **Publicar o número** (`min_30d`, `max_30d`, `var_pct_30d`, e a setinha dos cards 2–4):
   mínimo **2 observações na janela de 30 dias**. Um `min`/`max` sobre **um** ponto não é uma
   faixa — é o próprio ponto. Isto corrige o vício de origem: as colunas hoje saem sempre NULL
   porque **não têm produtor** (A-1); quando tiverem, o produtor grava a faixa só com ≥2.
2. **Notificar** (sair da tela e virar mensagem): mínimo **3 observações na janela de 30 dias**.
   Dois pontos não distinguem um movimento real de um erro de captura — arredondamento de
   linha, troca de balança, unidade. Com três, há o ponto de partida, o de chegada e um
   terceiro que corrobora. **Um alerta que sai da tela tem que sobreviver a ruído** (ADR-0003
   §5: "um alerta errado é pior que nenhum").

### 6.2 Consequência honesta

Com o mínimo de notificação em 3, **apenas 5 pares** poderiam gerar alerta hoje — e ainda
precisariam mover ≥10%. Na prática, **a notificação dispara quase nada nesta base**. Isso não
é um defeito da spec: é o motivo de a notificação vir **depois** da cobertura (§9) e não
antes. Uma notificação que não tem o que notificar não deve ser construída primeiro.

**Nota sobre o número:** 3 é o piso, não o ideal. Quando a base crescer (mais notas por loja),
o mínimo deve subir (5, 8) e a janela revisada — o valor fica registrado aqui como política
revisável, não como constante eterna.

---

## 7. Modelagem — view, tabela ou função

Cada objeto novo, classificado. **Nenhum DDL aqui**; a classificação é a entrega.

| Objeto | Tipo | Justificativa |
|---|---|---|
| `v_price_movements` | **VIEW** | Derivada de `price_refs`: última vs. penúltima observação por (usuário, produto, loja) via `LAG`, expondo `gap_days` e `var_pct`. Não usa `CURRENT_DATE` → resultado estável, reproduzível e testável. Vista, não tabela: materializar seria manter uma segunda verdade sobre o mesmo preço. |
| `v_market_summary` | **VIEW** | Por (usuário, loja): nº de produtos compartilhados, nº frescos (≤90 d), índice por produto. Derivada e sem estado; a regra de frescor é parâmetro de consulta, não dado armazenado. |
| `v_comparison_coverage` | **VIEW** | Por usuário: observados, comparáveis, frescos, razão. É o card 1 (§2.1) e o contrato do §1; isolado porque **toda** tela o consulta. |
| `compare_basket(user, basket, as_of)` | **FUNÇÃO** (não view) | Precisa de `p_as_of` e `basket_id`. O precedente é explícito: `compare_baskets` é função justamente porque `CURRENT_DATE` numa view faz a mesma consulta mudar de resultado amanhã (`db/004`). Mesmo problema, mesma forma. |
| `baskets` | **TABELA nova** | Dado **autorado pelo usuário** (nome, dono) — não é derivável de `line_items`. Com `user_id NOT NULL`, parte do isolamento de compra (ADR-0004). |
| `basket_items` | **TABELA nova** | `(basket_id, product_id, quantity)` — a definição da cesta. Autorada, não derivada. |
| `price_refs.obs_count_30d` | **COLUNA nova** | O nº de observações na janela tem de ficar **visível no dado**, não recalculado a cada leitura: é o que decide se `min_30d`/`max_30d` são publicáveis (§6.1). Sem ele, a regra do mínimo vive escondida no job. |
| `price_refs.min_30d` / `max_30d` / `var_pct_30d` | **COLUNAS existentes, sem produtor** | Não é coluna nova — é o produtor que falta (§0.5, A-1). O job de agregação passa a preenchê-las sob a regra do §6.1. |
| `price_alerts.dedup_key` | **COLUNA nova** + índice UNIQUE | Chave do §5.3.4 |
| `price_alerts.channel` | **COLUNA nova** | separa `in_app` de `email` (§5.4) |
| `price_alerts.delivered_at` | **COLUNA nova** | separa "entregue" de "lido" (§5.4) |
| `users.alert_email_opt_in` (ou tabela de preferências) | **COLUNA nova — Phase 2** | somente quando o envio por e-mail for construído (§5.2) |

**Regra de isolamento (ADR-0004).** `baskets`, `basket_items`, `v_market_summary`,
`v_price_movements`, `v_comparison_coverage` e a função de cesta **filtram `user_id`**. O
isolamento é disciplina de aplicação, não restrição de banco; cada objeto novo é um lugar onde
ele pode ser esquecido. Por isso cada um consta aqui — e o teste "view nova sem `user_id`
falha" (ADR-0004, primeiro item) cobre todos eles.

---

## 8. Roteiro de alimentação — a ordem importa

`price_refs` está vazia. **Nada das telas acima é funcional antes destes passos, nesta ordem.**
Cada passo bloqueia o seguinte.

| # | Passo | Por que antes | Estado |
|---|---|---|---|
| 0 | **Consolidação funcional** (Sprint 3): `line_items` com `base_price` | o batch lê `line_items` | 573 linhas já carregadas ✓ |
| 1 | **Batch `line_items → price_refs`** — `INSERT ... SELECT FROM v_price_aggregation ON CONFLICT (user_id,product_id,store_id,ref_date) DO UPDATE` | sem ele `price_refs` fica vazia e `v_current_prices`/`v_best_price` **retornam nada** | **não existe** |
| 2 | **Cálculo de `min_30d`/`max_30d`/`var_pct_30d` + `obs_count_30d` no mesmo batch**, sob o mínimo do §6.1 | A-1: as colunas não têm produtor; a setinha lê delas | **não existe** |
| 3 | **Popular `categories`** (0 hoje) | o filtro de categoria (F17) não filtra nada | **não existe** |
| 4 | **Views derivadas** `v_price_movements`, `v_market_summary`, `v_comparison_coverage` | leem `price_refs` já alimentada | **não existem** |
| 5 | **Job de alerta** (batch, após o passo 2) gravando `price_alerts` com `dedup_key` | sem passo 2 não há movimento; sem dedup o alerta duplica | **não existe** |
| 6 | **Cesta**: `baskets`/`basket_items` + `compare_basket` | depois da cobertura existir (§4.4) | **não existe** |
| 7 | **Telas** (Resumo Geral, mercado, cesta) | consomem os passos 4–6 | **não existem** |

**Regra dura:** nenhuma tela é descrita como funcional antes do passo 1. A spec do painel
(§6.4) já registra a dependência "`price_refs` populada — vazia"; esta spec só a torna a
primeira da fila.

Observação de implementação (não é DDL deste card): o batch é `INSERT ... ON CONFLICT DO
UPDATE` sobre a chave única já existente
`uk_price_refs_user_product_store_date (user_id, product_id, store_id, ref_date)`, ou seja,
**idempotente** — reprocessar não duplica. O índice `idx_price_refs_lookup` já existe (o
critério "criar índice" do Sprint 4 está resolvido, achado do parecer técnico).

---

## 9. Sequenciamento — o que entra no MVP do painel

`DECISÃO`. Critério único: **entra no MVP o que consegue produzir um número honesto com o dado
de hoje + o batch do §8.** O que renderizaria um número com N abaixo do piso do §6 fica para
depois — não por complexidade, por veracidade.

### MVP (ciclo do painel)
- Passos 1–2 do §8: **o batch e o cálculo das colunas** (pré-requisito de tudo).
- **Card 1 (cobertura)** e **card 7 (frescor)** do Resumo Geral.
- **Cards 2–4 (índice de altas/baixas)** em modo contagem (§2.3), porque o N hoje é pequeno.
- **Card 5 (mercado mais barato)** em estado de cobertura insuficiente (§3.3) — presente, com
  o mínimo explícito, em vez de ausente.
- **Notificação in-app** (§5.2), com dedup e silêncio (§5.3).

### Próximo ciclo
- **E-mail** (opt-in + descadastro) — §5.2.
- **Cesta do usuário** (§4) — depende de cobertura real para ter o que comparar.
- **`BEST_PRICE`** — os 2 produtos com ≥2 lojas frescas hoje (`cenoura kg`, `cebola kg`) têm o
  conjunto fresco com 107 d e 257 d, acima do corte de 30 d (§5.3.3) — depende de a cobertura
  crescer para virar alerta (§5.1).
- **Preset de cesta de referência** (DIEESE), se algum dia o mapeamento de itens existir.
- Revisão do mínimo de amostras e da janela, com o dado já acumulado (§6.2).

Sem prejuízo do §5.3.3, o card do relatório mostra os candidatos (movimentos e `BEST_PRICE`) com
a data ao lado — o que não existe hoje é notificação fresca, não dado.

### Fora (não especificado, não fazer)
- Push/notificação em tempo real: sem canal, sem requisito.
- Comparação por marca (F14 mantém produto canônico).
- "Economia média" (o `WIREFRAMES.md` §1 a desenha; não tem definição em lugar nenhum — §5.4
  do parecer de UX). Fora até existir definição.

---

## 10. Critérios de aceite desta spec

- [ ] As **quatro** perguntas do Jonas respondidas com fonte ou medição (§2, §3, §4, §5).
- [ ] Cada objeto novo **classificado** como view, tabela, função ou coluna, com justificativa (§7).
- [ ] **Cobertura como elemento de 1ª classe**, com o número real **8 de 384 produtos em 2+
      lojas** (§0.2, §1) e o contrato de exibição (§1.2).
- [ ] **Mínimo de amostras escolhido e justificado**: 2 para publicar, 3 para notificar (§6).
- [ ] **Nenhuma tela descrita como funcional sem `price_refs` alimentada** — o roteiro de
      alimentação (§8) precede todas.
- [ ] **Nada gravado no banco**: este card produz documento (§Estado do documento).

---

## 11. Riscos

| Risco | Impacto | Mitigação |
|---|---|---|
| Cobertura não cresce | o painel é permanentemente "insuficiente" | o card de cobertura transforma o vazio em instrução ("registre mais notas") |
| Frescor piora (usuário para de registrar) | comparação entre lojas inválida | o limite de 90 d (§1.2) e a data sempre visível |
| Batch produz `price_refs` com média errada | toda a camada mente | ADR-0003 §5 (ponderada, não `min()`); idempotência pelo UNIQUE existente |
| Alerta duplica ou é falso positivo | usuário para de ler | mínimo de 3 obs (§6.1), ±10%, silêncio de 7 d e `dedup_key` (§5.3) |
| Nova view esquece `user_id` | vaza preço entre usuários | ADR-0004: teste que falha sem `user_id`; todo objeto listado em §7 |
| `categories` vazia | filtro de categoria inerte | passo 3 do §8 |

---

## 12. O que esta spec não faz

- Não cria view, tabela, coluna, índice nem trigger. Não escreve DDL.
- Não roda o batch nem toca o banco canônico.
- Não autoriza migração nem commit/push.
- Não decide prazo (Sonic decide com Knuckles/Shadow).
- Não substitui a spec do painel `2026-10-04-price-comparison-dashboard-prd.md`: ela especifica
  a comparação do produto; esta especifica a **camada de comunicação** (relatório, mercado,
  cesta, notificação) que a spec do painel deixou fora do MVP.

---

## Apêndice A — Consultas dos blocos `MEDIDO`

Tudo abaixo roda no banco canônico `home_shopper-db` (2026-10-05):

    docker exec -i home_shopper-db psql -U home_shopper -d home_shopper -P pager=off

Toda consulta exceto A.1 lê `v_price_aggregation` — é o que `price_refs` *seria* se o batch
do §8 existisse (`price_refs` hoje tem 0 linhas). Os números confirmados por cada consulta
estão no comentário.

### A.1 Contagens e cobertura (§0.1, §0.2)

```sql
SELECT
  (SELECT count(*) FROM price_refs)            AS price_refs,          -- 0
  (SELECT count(*) FROM price_alerts)          AS price_alerts,        -- 0
  (SELECT count(*) FROM line_items)            AS line_items,          -- 573
  (SELECT count(*) FROM purchase_notes)        AS purchase_notes,      -- 15
  (SELECT count(*) FROM stores)                AS stores,              -- 7
  (SELECT count(*) FROM products)              AS products,            -- 384
  (SELECT count(*) FROM categories)            AS categories,          -- 0
  (SELECT count(*) FROM users)                 AS users,               -- 1
  (SELECT count(*) FROM presentations)         AS presentations,       -- 384
  (SELECT count(*) FROM presentation_sources)  AS presentation_sources; -- 393

-- Produtos por nº de lojas (comparáveis = 2+)
SELECT n_stores, count(*) AS products
FROM (
  SELECT product_id, count(DISTINCT store_id) AS n_stores
  FROM (SELECT DISTINCT user_id, product_id, store_id FROM v_price_aggregation) o
  GROUP BY product_id
) x
GROUP BY n_stores
ORDER BY n_stores;   -- 1: 376 | 2: 7 | 3: 1

-- Concentração por loja (§0.2): Sacolão = 365 das 573 linhas e 8 das 15 notas
SELECT s.name, count(*) AS linhas
FROM line_items li
  JOIN purchase_notes pn ON pn.id = li.note_id
  JOIN stores s ON s.id = pn.store_id
GROUP BY s.name ORDER BY 2 DESC;             -- Sacolao 365 / 573

SELECT s.name, count(DISTINCT pn.id) AS notas
FROM purchase_notes pn JOIN stores s ON s.id = pn.store_id
GROUP BY s.name ORDER BY 2 DESC;             -- Sacolao 8 / 15
```

### A.2 Densidade, movimento e mínimo de amostras (§0.3, §6)

```sql
-- Densidade e movimento; base = o que price_refs seria, se alimentada
WITH o AS (
  SELECT DISTINCT user_id, product_id, store_id, ref_date, weighted_price
  FROM v_price_aggregation
),
t AS (
  SELECT *,
         lag(ref_date)       OVER (PARTITION BY user_id, product_id, store_id ORDER BY ref_date) AS prev_date,
         lag(weighted_price) OVER (PARTITION BY user_id, product_id, store_id ORDER BY ref_date) AS prev_price
  FROM o
)
SELECT
  (SELECT count(*) FROM o)                                                              AS rows,           -- 480
  (SELECT count(DISTINCT (user_id, product_id, store_id)) FROM o)                       AS pairs,          -- 393
  (SELECT count(*) FROM (SELECT 1 FROM o GROUP BY user_id,product_id,store_id
                          HAVING count(*) = 1) a)                                       AS pairs_1obs,     -- 340
  (SELECT count(*) FROM (SELECT 1 FROM o GROUP BY user_id,product_id,store_id
                          HAVING count(*) >= 2) b)                                      AS pairs_2plus,    -- 53
  (SELECT count(*) FROM t WHERE prev_date IS NOT NULL)                                  AS transitions,    -- 87
  (SELECT count(*) FROM t WHERE prev_date IS NOT NULL
     AND ref_date - prev_date <= 30)                                                    AS tr_le30,        -- 35
  (SELECT count(*) FROM t WHERE prev_date IS NOT NULL
     AND ref_date - prev_date <= 60)                                                    AS tr_le60,        -- 45
  (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY ref_date - prev_date)
     FROM t WHERE prev_date IS NOT NULL)                                                AS median_gap_days,-- 49
  (SELECT count(*) FROM t WHERE prev_date IS NOT NULL AND ref_date - prev_date <= 30
     AND round((weighted_price - prev_price)/nullif(prev_price,0)*100, 2) <= -10)       AS drops,          -- 3
  (SELECT count(*) FROM t WHERE prev_date IS NOT NULL AND ref_date - prev_date <= 30
     AND round((weighted_price - prev_price)/nullif(prev_price,0)*100, 2) >= 10)        AS rises,          -- 3
  (SELECT count(*) FROM t WHERE prev_date IS NOT NULL AND ref_date - prev_date <= 30
     AND (weighted_price - prev_price)/nullif(prev_price,0)*100 BETWEEN -10 AND 10)     AS stables;        -- 29

-- Observações nos últimos 30 dias (ref_date >= max(ref_date) - 30)
SELECT count(*) AS lines_30d
FROM (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation) o
WHERE ref_date >= (SELECT max(ref_date) FROM v_price_aggregation) - 30;                  -- 37

-- Pares com >=2 (e >=3) observações em qualquer janela de 30 d (ancorada em cada observação)
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation),
w AS (
  SELECT a.user_id, a.product_id, a.store_id, a.ref_date AS anchor,
         count(DISTINCT b.ref_date) AS c
  FROM o a
  JOIN o b ON b.user_id = a.user_id AND b.product_id = a.product_id AND b.store_id = a.store_id
          AND b.ref_date >= a.ref_date AND b.ref_date <= a.ref_date + 30
  GROUP BY 1, 2, 3, 4
)
SELECT
  (SELECT count(DISTINCT (user_id, product_id, store_id)) FROM w WHERE c >= 2) AS pairs_ge2, -- 25
  (SELECT count(DISTINCT (user_id, product_id, store_id)) FROM w WHERE c >= 3) AS pairs_ge3; -- 5
```

### A.3 Frescor da comparação entre lojas (§0.4)

```sql
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation),
lo AS (SELECT user_id, product_id, store_id, max(ref_date) AS last_date
       FROM o GROUP BY 1, 2, 3)
SELECT count(*)                                                      AS total_pairs, -- 10
       count(*) FILTER (WHERE abs(a.last_date - b.last_date) <= 90)  AS le90,        -- 2
       count(*) FILTER (WHERE abs(a.last_date - b.last_date) <= 180) AS le180        -- 5
FROM lo a
JOIN lo b ON b.user_id = a.user_id AND b.product_id = a.product_id AND b.store_id > a.store_id;
```

### A.4 Mercado mais barato hoje, pelas duas definições de frescor (§3.3)

```sql
-- A.4a Produtos compartilhados por loja, QUALQUER data  -> Sacolão 7, Sonda 5, Sendas 3, Atacadão 1, Cia Brasileira 1
WITH o AS (SELECT DISTINCT user_id, product_id, store_id FROM v_price_aggregation),
sh AS (SELECT a.user_id, a.product_id, a.store_id AS s1, b.store_id AS s2
       FROM o a JOIN o b
         ON b.user_id = a.user_id AND b.product_id = a.product_id AND b.store_id > a.store_id)
SELECT s.name, count(DISTINCT x.product_id) AS shared
FROM (SELECT s1 AS store_id, product_id, user_id FROM sh
      UNION SELECT s2, product_id, user_id FROM sh) x
JOIN stores s ON s.id = x.store_id
GROUP BY s.name ORDER BY shared DESC, s.name;

-- A.4b FRESCOS, última observação por loja (definição do §1.1, escolhida) -> Sacolão 1, Sonda 2, Sendas 1
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation),
lo AS (SELECT user_id, product_id, store_id, max(ref_date) AS last_date FROM o GROUP BY 1, 2, 3),
fp AS (SELECT la.user_id, la.product_id, la.store_id AS s1, lb.store_id AS s2
       FROM lo la JOIN lo lb
         ON lb.user_id = la.user_id AND lb.product_id = la.product_id AND lb.store_id > la.store_id
       WHERE abs(la.last_date - lb.last_date) <= 90)
SELECT s.name, count(DISTINCT x.product_id) AS fresh
FROM (SELECT s1 AS store_id, product_id, user_id FROM fp
      UNION SELECT s2, product_id, user_id FROM fp) x
JOIN stores s ON s.id = x.store_id
GROUP BY s.name ORDER BY fresh DESC, s.name;

-- A.4c FRESCOS, menor distância entre quaisquer observações (alternativa descartada)
--      -> Sacolão 4, Sonda 4, Sendas 1  (Sacolão e Sonda passariam do mínimo de 3)
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation),
md AS (SELECT a.user_id, a.product_id, a.store_id AS s1, b.store_id AS s2,
              min(abs(a.ref_date - b.ref_date)) AS d
       FROM o a JOIN o b
         ON b.user_id = a.user_id AND b.product_id = a.product_id AND b.store_id > a.store_id
       GROUP BY 1, 2, 3, 4)
SELECT s.name, count(DISTINCT x.product_id) AS fresh
FROM (SELECT s1 AS store_id, product_id, user_id FROM md WHERE d <= 90
      UNION SELECT s2, product_id, user_id FROM md WHERE d <= 90) x
JOIN stores s ON s.id = x.store_id
GROUP BY s.name ORDER BY fresh DESC, s.name;

-- A.4d Os dois únicos pares frescos -> cebola kg (Sacolão–Sonda, 31 d); cenoura kg (Sendas–Sonda, 84 d)
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation),
lo AS (SELECT user_id, product_id, store_id, max(ref_date) AS last_date FROM o GROUP BY 1, 2, 3)
SELECT p.name AS produto, sa.name AS loja_a, sb.name AS loja_b,
       abs(la.last_date - lb.last_date) AS dias
FROM lo la
JOIN lo lb ON lb.user_id = la.user_id AND lb.product_id = la.product_id AND lb.store_id > la.store_id
JOIN products p ON p.id = la.product_id
JOIN stores sa  ON sa.id = la.store_id
JOIN stores sb  ON sb.id = lb.store_id
WHERE abs(la.last_date - lb.last_date) <= 90
ORDER BY dias;
```

### A.5 Notificação — elegibilidade e idade do candidato (§5.1)

```sql
-- A.5a Produtos com >=2 lojas frescas (definição do §5.1; última obs. por loja a <=90 d)
--      -> cenoura kg, cebola kg
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation),
lo AS (SELECT user_id, product_id, store_id, max(ref_date) AS last_date FROM o GROUP BY 1, 2, 3),
fp AS (SELECT la.user_id, la.product_id, la.store_id AS s1, lb.store_id AS s2
       FROM lo la JOIN lo lb
         ON lb.user_id = la.user_id AND lb.product_id = la.product_id AND lb.store_id > la.store_id
       WHERE abs(la.last_date - lb.last_date) <= 90)
SELECT p.name, count(DISTINCT x.store_id) AS lojas_frescas
FROM (SELECT user_id, product_id, s1 AS store_id FROM fp
      UNION SELECT user_id, product_id, s2 FROM fp) x
JOIN products p ON p.id = x.product_id
GROUP BY p.name ORDER BY 2 DESC, 1;          -- cebola kg 2 | cenoura kg 2

-- A.5b Idade do conjunto fresco dos produtos elegíveis (§5.1, coluna "alertáveis")
--      -> cebola kg: max 2026-06-10 (107 d) | cenoura kg: max 2026-01-11 (257 d)
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date FROM v_price_aggregation),
lo AS (SELECT user_id, product_id, store_id, max(ref_date) AS last_date FROM o GROUP BY 1, 2, 3),
fp AS (SELECT la.user_id, la.product_id, la.store_id AS s1, lb.store_id AS s2
       FROM lo la JOIN lo lb
         ON lb.user_id = la.user_id AND lb.product_id = la.product_id AND lb.store_id > la.store_id
       WHERE abs(la.last_date - lb.last_date) <= 90)
SELECT p.name AS produto, max(lo.last_date) AS obs_mais_recente,
       (SELECT max(ref_date) FROM v_price_aggregation) - max(lo.last_date) AS idade_d
FROM fp
JOIN lo ON lo.user_id = fp.user_id AND lo.product_id = fp.product_id
       AND lo.store_id IN (fp.s1, fp.s2)
JOIN products p ON p.id = fp.product_id
GROUP BY p.name ORDER BY 2 DESC;

-- A.5c Movimentos válidos (<=30 d entre as duas obs.) com |var| >= 10%, com gap e idade
--      -> 6 candidatos; idade 99 a 313 d, logo 0 alertável sob §5.3.3
WITH o AS (SELECT DISTINCT user_id, product_id, store_id, ref_date, weighted_price
           FROM v_price_aggregation),
t AS (SELECT *, lag(ref_date) OVER w AS prev_date, lag(weighted_price) OVER w AS prev_price
      FROM o WINDOW w AS (PARTITION BY user_id, product_id, store_id ORDER BY ref_date))
SELECT p.name AS produto, s.name AS loja, t.ref_date, t.prev_date,
       (t.ref_date - t.prev_date) AS gap_d,
       round((t.weighted_price - t.prev_price)/nullif(t.prev_price, 0)*100, 2) AS var_pct,
       ((SELECT max(ref_date) FROM v_price_aggregation) - t.ref_date) AS idade_d
FROM t JOIN products p ON p.id = t.product_id JOIN stores s ON s.id = t.store_id
WHERE t.prev_date IS NOT NULL AND (t.ref_date - t.prev_date) <= 30
  AND abs((t.weighted_price - t.prev_price)/nullif(t.prev_price, 0)*100) >= 10
ORDER BY abs((t.weighted_price - t.prev_price)/nullif(t.prev_price, 0)*100) DESC;
```

---

## Referências

- [Spec do painel de comparação — PRD](../../superpowers/specs/2026-10-04-price-comparison-dashboard-prd.md)
  §10.1, §10.4, §10.5, §10.6
- [`db/002_schema.sql`](../../../db/002_schema.sql) — `price_refs`, `price_alerts`, `v_price_aggregation`
- [`db/004_indexes_views.sql`](../../../db/004_indexes_views.sql) — `v_current_prices`, `v_best_price`,
  `compare_baskets`, `v_monthly_spend`
- [`PRD.md`](../../../PRD.md) §6.5 (F15–F17), §13.6, §13.8, §13.12 #3 e #15
- [ADR-0003 — unidades, base price e agregação](../../adr/0003-units-base-price-and-aggregation.md) §5, §Consequências
- [ADR-0004 — catálogo compartilhado e isolamento](../../adr/0004-shared-catalogue-and-data-isolation.md)
- [Decisão — qual banco é canônico](../../decisions/2026-10-05-canonical-database.md)
- [Parecer técnico PRD v2 — achado A-1](../../reviews/2026-10-05-prd-v2-technical-validation.md)
- [Parecer de UX PRD v2 — §5.2, §5.3, §5.4](../../reviews/2026-10-05-prd-v2-ux-validation.md)
- [`docs/DECISIONS.md`](../../DECISIONS.md) — "Próximos temas para discussão": camada de comunicação
- [`CONTEXT.md`](../../../CONTEXT.md) — glossário de domínio

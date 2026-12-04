# PRD — home_shopper (retrato do que existe)

**Versão:** 1.0 · **Data:** 2026-12-04 · **Autor:** Hermes Agent (a partir do código, do schema e das medições)
**Status do produto:** em operação no servidor `ubuntu-hermes`, um titular real, uso pessoal.
**Natureza deste documento:** retrato **as-built** — o que o sistema faz hoje, medido. O
[`PRD.md`](../PRD.md) v2.2 (2026-10-01/10-05) continua sendo a **proposta normativa** do produto,
com as âncoras `PRD §x.y` citadas por seis ADRs. Onde os dois divergirem, valem o código, os
contratos de `docs/api/` e a seção 14 deste documento.
**Fontes:** `api/main.py`, `services/`, `frontend/shell/`, `db/001…039`, ADRs `docs/adr/0001…0007`,
contratos `docs/api/`, specs `docs/superpowers/specs/`, `docs/lgpd/`, e as medições de 2026-12-04.

---

## 1. Em uma frase

`home_shopper` é um **caderno de preços pessoal que se defende de dado errado**: lê o PDF da
NFC-e, obriga o dono a revisar cada linha, mantém um catálogo canônico de produto e apresentação,
e a partir dele compara preços entre lojas na mesma unidade — sem inventar preço, sem esconder
ausência e sem misturar o dado de um titular com o de outro.

## 2. Problema

Quem faz compra de mercado quer responder três perguntas simples: **estou pagando caro?**,
**onde está mais barato?** e **o que mudou desde a última compra?** A resposta honesta depende de
três coisas que nenhum encarte entrega: (a) o preço real que *eu* paguei, (b) o preço por unidade
comparável (R$/kg, R$/L, R$/un) e (c) saber que dois nomes diferentes são o mesmo produto — ou que
o mesmo nome é outro produto.

O caminho do dado é hostil: a nota fiscal traz descrição abreviada e truncada, unidade de venda
que não é a unidade de conteúdo, embalagem com N unidades dentro, item sem cadastro no catálogo e
produto repetido com nome ligeiramente diferente.

## 3. Usuário e contexto

- **Um titular por domicílio.** O modelo é *single-household*: cada linha de preço pertence a um
  usuário e a RLS do PostgreSQL garante que ninguém lê a linha de outro titular — inclusive quando
  o catálogo de produto é compartilhado.
- **Sem equipe, sem convidado, sem compartilhamento de lista.** A segunda conta que existe hoje é
  consequência do cadastro por convite, não um caso de uso de colaboração.
- **Uso desktop no navegador**, servido por HTTPS no hub `jonaskworkshop.duckdns.org`.
- **Volume atual (medido em 2026-12-04):** 2 titulares · 9 lojas · 448 produtos · 436
  apresentações · 49 famílias · 18 notas · 697 linhas consolidadas · 549 observações de preço ·
  176 linhas em staging · 113 pedidos de catálogo · 0 alertas.

## 4. O que ele É

1. **Um ETL de nota fiscal de consumidor, com revisão humana obrigatória.** O dado entra pelo PDF
   da consulta da SEFAZ (camada de texto, não imagem), é validado linha a linha e **nenhuma linha
   vira histórico sem decisão explícita do dono**.
2. **Um catálogo canônico com dois níveis:** *produto* (identidade: nome + marca) e *apresentação*
   (como se vende: unidade de venda, conteúdo, multipack). Preço nunca é atributo do produto; é
   observação de uma apresentação numa loja numa data.
3. **Um normalizador de unidade.** Toda comparação acontece em unidade-base (`G`, `ML`, `UN`), com
   fator de conversão explícito; preço sem unidade não é exibido.
4. **Um comparador com recorte declarado.** Janela de 30 dias ancorada na última observação *do
   titular*, média simples das **outras** lojas (nunca da própria), faixa de estabilidade de ±10%
   inclusiva nos dois limites, e o número de amostras sempre visível.
5. **Um agregador de família de produto.** Duas marcas ou dois tamanhos do mesmo tipo podem ser
   *alternativas de compra* — e o produto diz isso com status (`ALTERNATIVES`, `SINGLE_MEMBER`,
   `NO_FRESH_STORE`, `MIXED_UNITS`) em vez de fingir equivalência.
6. **Um sistema de alerta de variação de preço** com regras conservadoras: mínimo de 3 observações,
   silêncio de 7 dias por par (produto, tipo), 1 alerta por titular por dia, `dedup_key` único, e
   marcação de leitura separada da entrega.
7. **Um produto de LGPD levado a sério:** retenção declarada por tabela em banco, expurgo agendado
   e provado, minimização na ingestão, direitos do titular documentados.
8. **Um servidor de verdade:** PostgreSQL 16 nativo, API FastAPI, BFF Django, proxy Caddy com TLS,
   backup cifrado diário, healthcheck e timers de manutenção.

## 5. O que ele NÃO é

1. **Não é app de compra.** Não tem carrinho, checkout, pagamento, cupom, lista de compras
   compartilhada nem integração com mercadoria.
2. **Não é marketplace nem comparador de encarte.** Não lê oferta de terceiro, não raspa site de
   supermercado, não mostra "preço de hoje na loja": mostra **o preço que o titular registrou**.
3. **Não é app de celular.** É interface web responsiva, sem app nativo, sem PWA, sem offline.
4. **Não é multiusuário colaborativo.** Não existe domicílio com dois logins sobre os mesmos dados,
   nem compartilhar nota com outra pessoa. RLS por titular é regra de dado, não configuração.
5. **Não é OCR.** A entrada é o PDF da SEFAZ com camada de texto; foto de cupom foi descartada por
   decisão, e o QR sozinho não serve (não traz os itens).
6. **Não é previsão.** Não estima preço futuro, não detecta tendência estatística, não faz "preço
   justo". Só descreve o que foi observado, com janela e amostra declaradas.
7. **Não é consultor de economia.** Não calcula "quanto você economizaria", não ranqueia
   oportunidade, não recomenda compra — decisão P02, reafirmada nos riscos de produto.
8. **Não é relatório fiscal.** Não guarda o PDF da nota como documento do titular nem reemite
   cupom; a nota completa é da SEFAZ, não do `home_shopper`.
9. **Não é sistema de retaguarda de loja.** O catálogo é do consumidor: não há preço de custo,
   estoque, fornecedor, margem nem promoção planejada.
10. **Não é "quatro telas prontas".** Três telas têm contrato de leitura completo; a tela de
    revisão é a mais madura; e a curadoria é uma tela operacional separada, com autoridade própria.

## 6. O que ele faz — por jornada

### 6.1 Ingestão da nota (PDF da SEFAZ)

- Recebe `POST /receipts` com o PDF (≤10 MB, ≤20 páginas, camada de texto obrigatória).
- Extrai chave de acesso (com dígito verificador), CNPJ do emitente, data de emissão e itens.
- **Valida aritmética por linha** (quantidade × unitário → total impresso, tolerância de 1 centavo
  para peso) e **fecha o total** (soma das linhas → total, desconto → valor pago).
- Extrai a **medida declarada** do cupom (2×100 UN, C/13, 500 g) e a usa como *proteção do vínculo*,
  não como identidade — e tolera o corte de coluna do cupom (`C/30` → `C/3`).
- Idempotência por chave de acesso: a mesma nota não entra duas vezes.
- Estado da nota: `PENDING` → `IN_REVIEW` → `DONE` (ou `DISCARDED`), com progresso por linha.

### 6.2 Revisão e consolidação (Tela 4)

- Fila de notas e fila de linhas por nota; cada linha mostra cupom, loja, data, quantidade ×
  unitário e total.
- Para cada linha: **confirmar** num par (produto, apresentação), **marcar como "não é nenhum"**
  com motivo, ou **pular**.
- Confirmação roda a validação de medida e grava `line_items` — a camada confiável.
- **Reabrir** linha decidida (`POST …/lines/{id}/reopen`) devolve a linha e a nota a `IN_REVIEW`,
  com trilha em `audit_log`; linha já consolidada não reabre (409) — é a regra que impede duas
  verdades sobre o mesmo preço.
- **Consolidar** a nota cria as observações em `price_refs` (unidade-base, base_price, variação) e
  fecha a nota; a consolidação é o único caminho do staging para o histórico.
- Da revisão nasce o **pedido de catálogo** quando o produto não existe.

### 6.3 Catálogo e curadoria

- **Produto** = identidade (nome canônico + marca + status de marca + origem). **Apresentação** =
  como se vende: `sale_unit`, `content_kind` (`FIXED`/`VARIABLE`/`UNKNOWN`), conteúdo e
  `multipack_quantity`.
- Categorias declaram **eixos** (`product_type`, `variant`, `lactose_free`, `fat_content`…), e o
  formulário de curadoria só mostra os eixos que a categoria tem.
- Curadoria de pedido aberto: **criar produto** (com categoria, eixos, medida), **vincular** a um
  produto existente (busca por nome ou marca) ou **recusar** com motivo.
- **Fusão de duplicados** (`POST /products/{survivor_id}/merge`): re-aponta apresentações, linhas e
  observações para o sobrevivente e faz soft-delete (`merged_into` + `merged_at`) — nunca apaga
  histórico.
- Corrigir nome/marca (`/curation`) e nome/marca/categoria/eixos/medida (`/edit`), com recusa 409
  quando já existe preço consolidado que seria falseado.
- **Famílias de produto**: agrupam membros por eixos da categoria e alimentam as "alternativas
  equivalentes" da Tela 2.

### 6.4 Comparação e leitura (Telas 1–3)

| rota | o que responde |
|---|---|
| `GET /products` | descoberta com `q`, `category_id`, `brand`, `sort`, paginação |
| `GET /products/{id}/prices` | preço por loja, janela e recorte explícitos, nº de amostras |
| `GET /price-movements` | variação por (produto, loja, unidade), com par anterior |
| `GET /market-summary` | ranking de lojas elegíveis no mesmo produto/unidade |
| `GET /families/{id}/alternatives` | alternativas de compra entre marcas/tamanhos |
| `GET /stores/{id}/products` | detalhe de loja com cabeçalho e cobertura |
| `GET /spending/monthly` | gasto somado por mês — total, nunca preço por unidade |
| `GET /coverage` | contadores de limite e cobertura do recorte |
| `GET /price-alerts` | alertas com loja, preço, unidade e data em campos |

Regras transversais: recorte sempre ecoado (`scope`), ausência nunca vira zero, decimal no fio como
string (`-10.00` é `-10.00`), ordenação determinística e cursor keyset.

### 6.5 Alertas

- Avaliação por `scripts/raise_alerts.py` sobre `v_price_movements`: movimento válido, variação
  fora de ±10%, **mínimo de 3 observações em 30 dias**.
- Silêncio por par (titular, produto, tipo) de 7 dias; **1 alerta por titular por dia** (o resto vai
  para `deferred`); `dedup_key` único garantido por índice parcial.
- Marcar como lido (`POST /price-alerts/{id}/read`, idempotente, `changed` explícito) é separado de
  `delivered_at`: entrega e leitura são fatos distintos.

### 6.6 LGPD

- **Retenção por tabela em banco** (`retention_policy`), com prazo, fundamento e data de revisão;
  expurgo semanal (`purge-lgpd.timer`, domingo 04:50 UTC) provado com `ExecMainStatus=0`.
- **Direitos do titular** documentados (`docs/lgpd/titular-rights.md`): acesso, correção,
  eliminação a pedido, informação sobre compartilhamento.
- **Minimização na ingestão**: payload bruto fora do Git e fora do banco, expurgo de imagem de
  cupom, guard de dado pessoal no índice do repositório.
- **Exportação/portabilidade especificada** (`docs/lgpd/2026-12-04-export-portabilidade-spec.md`):
  CSV/JSON/NDJSON a partir de `price_refs`, recorte por titular, sem payload de nota e sem dado de
  terceiro. **Ainda não implementada.**

### 6.7 Conta e acesso

- Cadastro **por convite** (uso único, código em SHA-256) e **e-mail verificado** antes do login.
- Login por e-mail/senha (bcrypt com pepper), access token de 30 minutos, refresh no BFF, logout
  local; limite de tentativas por origem gravado no banco.
- Autoridade separada: **admin do catálogo** (`CATALOG_ADMIN_USER_IDS`) para curadoria e fusão;
  o papel da aplicação (`hs_app`) não escreve no catálogo sem esse gate.
- RLS por `app.user_id` em toda tabela de titular; conexão administrativa só em rota protegida.

## 7. Fora de escopo hoje (declarado, não esquecido)

| fora de escopo | por quê | onde está registrado |
|---|---|---|
| encerramento de conta (ciclo de vida) | depende da exportação existir primeiro | D2, `docs/lgpd/retention-policy.md` §5 |
| exportação/portabilidade implementada | spec e plano prontos, sem código | G-04/M-04 |
| ingestão assíncrona (job + `GET /receipts/{job_id}`) | `POST /receipts` é 201 síncrono | ADR-0006 em `draft` |
| alerta por e-mail | canal existe no modelo, entrega não | `services/alerts.py` (in-app only) |
| tela de administração do catálogo | superfície morta removida em 2026-12-04 (D1) | `docs/api/2026-12-04-…` |
| T11 (limpar apresentação entre abas/BFCache) | risco residual aceito | `docs/SPRINTS.md` R5 |
| comparação por encarte/oferta online | fonte online não escolhida | `docs/superpowers/specs/2026-10-18…` |
| similares/"Comprar"/CSV na comparação | P05 não aprovado | `docs/SPRINTS.md` R8 |
| economia média ("quanto daria para economizar") | P02 recusado | idem |
| previsão/tendência de preço | fora do problema | — |
| app mobile nativo | web responsiva resolve | — |

## 8. Limites conhecidos, medidos em 2026-12-04

| limite | número | consequência |
|---|---|---|
| dado para em 2026-10-23 | 42 dias sem nota | Tela 1, comparação e alertas falam do passado |
| candidatos a alerta com os dados atuais | **0** | alerta nunca dispara sem nota nova; a tela vazia é honesta |
| observações com ≥3 amostras em 30 d | 5 de 549 | a regra de alerta é apertada para a densidade atual |
| latência da rota de detalhe de loja | **9,4 ms** (era 25,5 ms antes do pool) | gargalo era conexão por requisição, não SQL |
| conexões `hs_app` | 1 (pool 1..12) | — |
| estatísticas de tabela pequena | `stores` nunca analisada (`n_live_tup=2` para 9) | inofensivo no volume atual |
| cobertura de teste | 776 testes Python + 311 do shell, zero pulados | gate único `scripts/run_tests.sh` |

## 9. Arquitetura e operação

- **PostgreSQL 16** nativo (`~/pgdata`), 29 tabelas, 14 views, 95 índices, 15 triggers, 8 enums,
  39 migrações (`db/001…039`), toda constraint nomeada (`pk_`/`uk_`/`ck_`/`fk_`).
- **API FastAPI** (uvicorn em `127.0.0.1:8000`), 40 operações, psycopg2 com pool por papel.
- **BFF Django** (gunicorn em `127.0.0.1:8002`) — sessão, CSRF, PRG 303, telas SSR sem JavaScript.
- **Caddy** com TLS: LAN em `:8444`, hub público em `:8443/:8445` com Let's Encrypt.
- **Automação**: backup cifrado diário, healthcheck, expurgo semanal, vácuo de journal, build do
  painel da Central de Operações.
- **Verificação**: gate único que aplica a cadeia inteira num banco descartável, roda provas SQL,
  guard de dado pessoal, suíte Django e suíte Python — o mesmo passo do CI.

## 10. O que "pronto" significa neste produto

Uma entrega só conta como pronta quando:

1. a regra está no **serviço** (não no template), com teste que **falha se a regra sumir**;
2. a leitura tem **recorte declarado** e a ausência é dita, não escondida;
3. a escrita é **PRG 303** com âncora, e reabrir é possível quando a decisão é terminal;
4. o dado de outro titular é **impossível** por RLS e por teste de integração;
5. o **gate** fica verde e o CI do SHA exato passa;
6. o documento que descrevia o estado anterior é corrigido na mesma entrega.

## 11. Métricas de sucesso (e como estão hoje)

| métrica | meta | hoje |
|---|---|---|
| linhas de nota consolidadas sem intervenção manual | crescer com o tempo | 697 consolidadas, 176 em staging |
| tempo entre subir a nota e fechar a revisão | < 15 min por nota | não medido |
| proporção de linhas com vínculo automático aceito | > 50% | não medido formalmente |
| erro de preço por unidade em `line_items` | 0 | corrigido em lote (`recomputar_base_price.py`) |
| alerta falso | 0 tolerado | sem dado recente para medir |
| exportação/portabilidade disponível | sim | **não** (spec pronta) |
| latência de leitura (p95) | < 150 ms | 9,4 ms de mediana na rota mais cara |

## 12. Decisões abertas que afetam o produto

1. **Implementar o export LGPD** (T1–T7 do plano) — destrava o ciclo de vida da conta.
2. **Regra de alerta**: manter 3 amostras (alerta raro) ou flexibilizar por produto.
3. **Ingestão assíncrona**: o PDF grande ainda bloqueia a resposta; recorte mínimo está proposto.
4. **Retomar a entrada de notas** — sem nota nova, metade do produto está congelada em outubro.

## 13. Glossário

- **Nota (purchase_note / staging_receipt):** uma NFC-e do titular, com chave de acesso e loja.
- **Linha:** um item da nota (`staging_line` antes da decisão, `line_item` depois).
- **Produto:** identidade canônica (nome + marca).
- **Apresentação:** como o produto é vendido (unidade, conteúdo, multipack).
- **Observação (`price_ref`):** preço de uma apresentação numa loja numa data, em unidade-base.
- **Unidade-base:** `UN`, `G` ou `ML` — a única em que preço é comparado.
- **Família:** grupo de produtos equivalentes por eixos da categoria.
- **Eixo:** atributo que distingue membros dentro da categoria (`product_type`, `variant`…).
- **Titular:** o dono do dado; o recorte de tudo.
- **Consolidação:** passagem do staging para o histórico confiável.

## 14. Relação com o PRD v2.2 (2026-10)

O `PRD.md` da raiz é a **proposta normativa**, com âncoras citadas por ADRs. Este documento não
substitui aquele: registra o que existe em 2026-12. As diferenças que importam hoje:

**Entrou depois do v2.2**

- **Famílias de produto e alternativas de compra** (spec de 2026-11-29): `product_family`,
  `product_family_attribute`, `products.family_id`, view `v_family_incoherent_members` e a rota
  `GET /families/{id}/alternatives`, com bloco na Tela 2.
- **Fusão de produtos duplicados** (contrato de 2026-11-28): `POST /products/{survivor_id}/merge`
  com soft-delete (`merged_into`, `merged_at`) em vez de exclusão.
- **Curadoria de pedidos de catálogo** como tela operacional própria (2026-12): criar, vincular,
  recusar, corrigir nome/marca e editar categoria/eixos/medida, com busca no catálogo.
- **Cadastro por convite e verificação de e-mail obrigatória** (2026-11-29, `db/031`/`db/032`).
- **Expurgo de retenção agendado** e provado (`purge-lgpd.timer`), com `retention_policy` em banco.
- **Marcar alerta como lido** na Tela 1 (2026-12-04), separando leitura de entrega.

**Saiu por decisão**

- **Superfície morta de produto** (`GET /products/{id}`, `POST`, `PUT`, `DELETE /products`):
  removida em 2026-12-04 (D1) porque não tinha consumidor e o `DELETE` era físico, sem
  soft-delete. Contrato em `docs/api/2026-12-04-remocao-superficie-morta-produtos.md`.

**Continua sem implementação** (declarado nos dois documentos)

- exportação/portabilidade (spec e plano prontos), ciclo de vida da conta, ingestão assíncrona
  (`ADR-0006` em `draft`) e entrega de alerta por e-mail.

**Onde ler o contrato de hoje**

- `docs/api/` tem 12 contratos datados; a API publica **40 operações**.
- `docs/ERD.md` é de 2026-10-06 (base `db/016`); o schema atual tem 29 tabelas, 14 views, 95
  índices, 15 triggers e 8 enums em `db/001…039`.

## 15. Referências

- ADRs: `docs/adr/0001…0007`
- Contratos de API: `docs/api/` (12 documentos)
- Specs: `docs/superpowers/specs/` (7 documentos)
- LGPD: `docs/lgpd/retention-policy.md`, `titular-rights.md`, spec e plano do export
- Schema: `docs/ERD.md` (base de 2026-10-06) e `db/001…039`
- Relatórios de execução: `segundo-cerebro/governanca/fila-noturna/2026-12-04-*.md`

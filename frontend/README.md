# Front-end — home_shopper

Shell de apresentação: HTML renderizado por Django Templates 5.2 LTS, Tailwind
CSS 4 apenas para layout e componentes existentes de `../design_system/`.
Sem SPA, JavaScript de aplicação, ORM, migrations, banco ou chamadas à FastAPI.
HTMX/Alpine não são necessários para os links e o formulário nativos desta etapa.

## Rodar a prévia local

Requer Python 3.12+ (validado com 3.14.4). A partir da raiz do repositório:

```sh
python3 -m venv frontend/.venv
frontend/.venv/bin/python -m pip install -r frontend/requirements.txt
frontend/.venv/bin/python frontend/manage.py runserver 127.0.0.1:8765
```

Abra http://127.0.0.1:8765/. O CSS compilado está versionado; Node não é
necessário para abrir a prévia. Não execute `migrate` ou configure banco.
As configurações são exclusivamente de desenvolvimento (DEBUG, chave pública
local e hosts loopback). Não use este servidor nem estas settings em produção.
Nenhum `.env`, segredo ou login é necessário.

## Estrutura e rotas

```text
frontend/
  config/                  settings e registro das rotas da prévia
  shell/                   contexto textual, URLs e testes sem banco
  templates/
    base.html              shell compartilhado
    components/            cabeçalho, navegação e estado-placeholder
    pages/placeholder.html quatro prévias usando o mesmo shell
  styles/layout.css        entrada Tailwind; tema padrão/preflight desligados
  static/frontend/         layout.css compilado + composição shell.css
  tests/browser_smoke.py   navegador, teclado, responsividade e axe-core
  evidence/                screenshots e relatório da execução local
  requirements*.txt        dependências Python separadas da API
  package*.json            toolchain CSS/auditoria isolado, com lockfile
```

- `/`: visão geral, com indicadores explicitamente não conectados.
- `/products/`: espaço da comparação de produtos.
- `/stores/`: espaço do detalhe de loja; ainda sem uma loja selecionada.
- `/review/`: espaço da revisão de notas.
- `/products/?q=leite`: comprova o formulário GET, preservação e escape do termo.

As quatro telas do shell são placeholders. A comparação de produto da
`TASK-FE-004` é a primeira tela funcional e mora em `/compare/` — ver a seção
"Tela 2 — comparação de produto" abaixo. A busca só
navega para a prévia e informa que não consultou o catálogo. Não mostramos
preços, lojas, notas, resultados vazios de API ou métricas fictícias. A conexão
com dados/autenticação depende do contrato da TASK-FE-002 (Knuckles).
Não confundir `/products/` desta prévia com `/products` da FastAPI em outro processo.

## Design system

Fontes consultadas: `PRD.md` §10, `WIREFRAMES.md`, `DESIGN.md` e o guia
`design_system/design-system.html`. Os dois CSS originais são servidos
diretamente pelo staticfiles do Django sob `/static/design_system/`; não há cópia
nem edição em `api/` ou `design_system/`.

Reutilizamos `nav-top`, `search-pill`, `pill-tab`, `btn-primary`, `badge--store`,
`card-stat`, `empty-state`, `container`, `row`, `stack`, `grid` e tipografia do DS.
Tailwind tem prefixo `tw:`, sem reset/tema padrão, e só mapeia espaçamento para
`var(--space-*)`. `shell.css` compõe o cabeçalho e adiciona foco/skip-link; todos
os valores visuais referenciam os tokens existentes. O único limiar literal de
responsividade é 768px, já especificado no DESIGN.md; não é um token novo.
A navegação mobile permanece visível em pills com quebra de linha.
Optimistic VF não é distribuída: aplica-se o fallback original do DS, sem baixar
fontes proprietárias ou carregar recursos externos.

## Recompilar CSS

Com Node 22+ e npm compatível com a versão do Node:

```sh
cd frontend
npm ci --ignore-scripts
npm run build:css
# Opcional durante edição: npm run watch:css
npm audit
```

Tailwind/CLI estão fixados em 4.3.0; o lockfile resolve `@parcel/watcher` 2.6.0
para evitar a cadeia vulnerável `braces`/`micromatch`. Não usar `npm audit fix
--force` ou reintroduzir o tema padrão. O resultado compilado também passa pelo
validador de tokens dos testes.

## Verificar

Os oito testes do shell são gate de merge: `./scripts/run_frontend_tests.sh` na
raiz (passo 0 de `./scripts/run_tests.sh` e job `frontend-shell` da CI). Ele não
precisa de banco nem de Docker. O navegador/axe (`tests/browser_smoke.py`) fica
fora do gate — decisão em `../docs/decisions/2026-10-29-gate-frontend-shell.md`.

```sh
# Da raiz do repositório, sem servidor ou banco:
frontend/.venv/bin/python frontend/manage.py check
frontend/.venv/bin/python frontend/manage.py test shell -v 2
./scripts/run_frontend_tests.sh        # o mesmo passo, com contagem e trava de vazio

# Para navegador/axe, primeiro instalar dependências e Chromium:
frontend/.venv/bin/python -m pip install -r frontend/requirements-dev.txt
cd frontend
npm ci --ignore-scripts
PLAYWRIGHT_BROWSERS_PATH="$PWD/.venv/browsers" .venv/bin/python -m playwright install chromium
# Em um terminal separado, iniciar o servidor local conforme acima.
.venv/bin/python tests/browser_smoke.py
```

Se o Chromium reportar bibliotecas de sistema ausentes, instale as dependências
Linux indicadas pelo Playwright antes de repetir o teste. O script grava
`evidence/browser-report.json` e captura as quatro telas em 390px e 1440px.
Também verifica 320px e 768px, navegação real, foco, busca por teclado, escape,
funcionamento sem JS, ausência de overflow e auditoria WCAG A/AA (axe-core).
Achados automáticos `incomplete` exigem inspeção; zero violações automatizadas
não equivale a certificação completa de acessibilidade.

## Tela 2 — comparação de produto (TASK-FE-004)

A comparação consome a API **no servidor**: o navegador recebe HTML pronto, não
há chamada de API a partir do navegador, não há `<script>` na página e a URL da
API e o token Bearer nunca aparecem no documento.

| Rota | O que faz |
|---|---|
| `/compare/` | busca por texto (`GET /products/search?q=`) — o caminho de entrada |
| `/compare/<product_id>/` | comparação (`GET /products/{id}/prices`) com janela e recorte |

A prévia estática de `/products/` continua sendo o esqueleto da TASK-FE-001; ela
ganhou um link para `/compare/`. A navegação de quatro pills não mudou.

### Como rodar com dado real

```sh
# 1. API apontando para o banco (o token é emitido pelo próprio api.auth)
export HOME_SHOPPER_API_BASE_URL=http://127.0.0.1:8000
export HOME_SHOPPER_API_TOKEN="$(cat /caminho/seguro/api_token.txt)"   # nunca versionar
frontend/.venv/bin/python frontend/manage.py runserver 127.0.0.1:8765
```

| Variável (servidor) | Padrão | Para quê |
|---|---|---|
| `HOME_SHOPPER_API_BASE_URL` | `http://127.0.0.1:8000` | base da API lida no servidor |
| `HOME_SHOPPER_API_TOKEN` | vazio | bearer da sessão; só no processo do servidor |
| `HOME_SHOPPER_API_TIMEOUT_SECONDS` | `5` | tempo máximo de cada leitura |
| `HOME_SHOPPER_PROGRESSIVE_LOADING` | `1` | `0` desliga a renderização em duas partes e devolve o status HTTP exato do erro |

### Estados da tela

- **vazio** — sem termo de busca; **resultado vazio** — a API respondeu zero
  produtos (texto diferente do vazio);
- **carregando** — a comparação é servida em duas partes: o esqueleto sai antes
  da leitura da API e desaparece quando o resultado chega, sem JavaScript
  (`.compare-body:has(.compare-result)`); navegador sem `:has()` mantém o
  esqueleto visível acima do resultado;
- **API indisponível (503)**, **credencial recusada (401) → entrar novamente**,
  **produto inexistente (404)** e **parâmetro inválido (422)** — cada um com
  texto próprio e sem nenhum preço inventado.

### Regras de produto aplicadas na exibição

- todo preço sai com a unidade-base (`R$ 4,49/UN`); valor sem unidade não é
  renderizado nem quando a resposta traz preço sem `base_unit`;
- `comparison.status` decide o estado: `COMPARISON` destaca **todas** as lojas de
  `best_store_ids`; `SINGLE_STORE_OBSERVATION` é "observação", nunca "melhor
  preço"; `NO_FRESH_STORE` diz ausência; `MIXED_UNITS` explica a unidade
  heterogênea e não mostra menor preço nem média;
- loja do recorte sem observação aparece com ausência explícita;
- `vs_comparator_mean_pct` só com nº de comparadores e data mais recente;
- faixa de estabilidade de ±10% inclusiva sobre `price_change_pct`, com seta,
  rótulo textual (queda/alta/estável) e o percentual exato ao lado;
- loja sem observação e nome de loja nunca são truncados.

### Verificar

```sh
frontend/.venv/bin/python frontend/manage.py test shell -v 2     # 8 testes do shell + 28 da Tela 2
PLAYWRIGHT_BROWSERS_PATH="$PWD/frontend/.venv/browsers" \
  frontend/.venv/bin/python frontend/tests/comparison_smoke.py  --url http://127.0.0.1:8765
```

O script de navegador grava `frontend/evidence/comparison-report.json` e as
capturas de 390px e 1440px. Ele falha se o navegador fizer qualquer requisição
para a API ou para fora de loopback.

## Tela 3 — detalhe da loja (TASK-FE-005)

A tela consome a API **no servidor**: o navegador recebe HTML pronto, não há
chamada de API a partir do navegador, não há `<script>` na página e a URL da API
e o token Bearer nunca aparecem no documento.

| Rota | O que faz |
|---|---|
| `/stores/` | lista de lojas (`GET /stores` — só o cabeçalho) e entrada do detalhe |
| `/stores/<store_id>/` | produtos da loja (`GET /stores/{id}/products`) com preço, unidade-base, data e "vs média" |

`/stores/` deixou de ser placeholder nesta entrega; `/products/` e `/review/`
continuam sendo o esqueleto da TASK-FE-001.

### Regras de produto aplicadas na exibição

- todo preço sai com a unidade-base (`R$ 24,90/UN`, `R$ 0,0349/G`); produto cuja
  resposta não trouxe `base_unit` **não** exibe preço;
- `ref_date` (a âncora da janela) aparece em cada linha, com o número de amostras
  da janela;
- "vs média" mostra os **quatro** insumos de P04: nº de lojas comparadas, média
  com unidade-base, data da observação mais recente do comparador e os
  identificadores das lojas (com o nome do catálogo ao lado, quando resolvível);
- os quatro insumos vindo nulos juntos → só o rótulo `no_base_label` **da
  resposta** ("sem base comparável"); a tela nunca escreve `0` nem `R$ 0,00`;
- o bloco declara o recorte de `comparison` (`window_days`, `window_rule`,
  `comparators_scope`, `mean_rule`) copiado **verbatim** da resposta — a tela não
  reescreve a regra;
- a posição contra a média (acima/abaixo/na média) é conta de exibição sobre dois
  números que a API entregou; a tela **não** elege "melhor preço" (P07 é da Tela 2);
- cobertura e notas fiscais têm **recorte próprio rotulado** (`coverage.scope`,
  `coverage.fiscal.scope`) e não herdam `q`/`category_id`/`limit`/`offset`:
  filtrar a lista não encolhe o bloco (P08 = A). `notes_with_access_key` e
  `notes_without_access_key` aparecem separados, com o que cada um significa;
- paginação usa `page.matched` (total filtrado), `page.returned` e
  `page.has_more`; o tamanho da página nunca é apresentado como total;
- nome de loja e nome de produto nunca são truncados (quebram em linhas);
- cor semântica só na seta da variação contra a média — o resto usa tinta neutra.

### Estados

| Estado | Como aparece |
|---|---|
| vazio (loja sem observação) | 200 com "Esta loja ainda não tem produto com preço observado" + cobertura zerada |
| vazio por filtro | 200 com texto **diferente** ("Nenhum produto desta loja para este filtro") |
| carregando | esqueleto servido antes da leitura da API; sai de cena com `:has()` quando o resultado chega |
| API indisponível | 503 (`PROGRESSIVE_LOADING=0`) / estado no corpo em fluxo |
| credencial recusada | 401 — "Sessão encerrada" |
| loja inexistente / id não-UUID | 404 sem chamar a API de preço |
| parâmetro inválido (`limit`, `offset`, `category_id`) | 422 antes de qualquer leitura |

### Verificar

```sh
frontend/.venv/bin/python frontend/manage.py test shell -v 2      # 63 testes (8 + 28 + 27)

# Evidência com dado sintético (PostgreSQL descartável + API local):
frontend/tests/demo_env.sh                                       # imprime /tmp/hs-fe005-demo.env
# ... suba a API com as variáveis do arquivo e a prévia apontando para ela
PLAYWRIGHT_BROWSERS_PATH="$PWD/frontend/.venv/browsers" \
  frontend/.venv/bin/python frontend/tests/store_detail_smoke.py --url http://127.0.0.1:8767 --api http://127.0.0.1:8011

# Status HTTP exatos (200/401/404/422/503/405):
HOME_SHOPPER_API_BASE_URL=http://127.0.0.1:8011 HOME_SHOPPER_API_TOKEN="$(cat /tmp/token)" \
  frontend/tests/store_detail_http_status.sh
```

O script de navegador grava `frontend/evidence/store-detail-report.json` e as
capturas de 390px e 1440px de cada estado; falha se o navegador fizer qualquer
requisição para a API.

### Defeitos conhecidos da API que esta tela expõe

- `category_id` em `GET /stores/{id}/products` responde **500** (`psycopg2:
  can't adapt type 'UUID'`) — card `t_1ba11a95`. O chip de categoria, portanto,
  cai no estado "API indisponível"; nada é inventado no lugar.
- `GET /stores` e `GET /categories` não exigem Bearer hoje — card `t_31ed8cc4`.


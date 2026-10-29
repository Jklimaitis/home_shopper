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

As quatro telas são placeholders, não telas de produto prontas. A busca só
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

# CLAUDE.md

Guia para agentes que trabalham neste repositório. Responda e documente em português do Brasil.

## Produto

Monitor de preços de supermercado: lê NFC-e de compras reais, mantém um catálogo canônico
(produto × apresentação), compara preços entre lojas na **unidade base** (`base_price`) e expõe
um painel analítico. A equivalência entre nomes de lojas é um **fato aprendido** (tabela
`synonyms`/revisão humana), nunca uma regra de string; EAN quase nunca existe em hortifrúti.

## Stack e arquitetura

- **Banco:** PostgreSQL 16 (`docker-compose.yml`, container `home_shopper-db`). Schema = `db/*.sql`.
- **API:** FastAPI em `api/` (`main.py`, `auth.py`, `database.py`), rodada com `api/` como cwd
  (`uvicorn main:app`); `main.py` põe a raiz no `sys.path` para importar `services/`.
- **Serviços de domínio:** `services/` (matcher, consolidação, nfce_pdf, alertas, merge de produtos,
  curadoria, exportação, sinônimos, normalização de texto etc.). Lógica de negócio vive aqui, não nas rotas.
- **BFF/UI:** Django 5 em `frontend/` (app `shell`) guarda o cookie de sessão; CSS via Tailwind
  (`npm run build:css` em `frontend/`); tokens em `design_system/`.
- **Scripts:** `scripts/` (ingestão, cargas, curadoria, retenção/LGPD, deploy). Fixtures em `tests/fixtures`,
  `fixtures/`, `seeds/`.
- A aplicação conecta como `hs_app` (NOSUPERUSER, NOBYPASSRLS); administração/migrações usam o
  superuser `home_shopper`. RLS depende de `set_config('app.user_id', ...)` vindo do JWT.

## Comandos

Dependências: `requirements.txt` (API/serviços/testes) e `frontend/requirements.txt` (Django).
Use dois interpretadores, escolhidos por variável:

```bash
export PYTHON=/caminho/venv/bin/python            # precisa importar psycopg2 (requirements.txt)
export PYTHON_FRONTEND=/caminho/venv/bin/python   # precisa de Django (frontend/requirements.txt)

./scripts/run_tests.sh                # gate completo (espelho da CI); exige docker e psql
./scripts/run_tests.sh --keep         # mantém o container descartável para inspeção
./scripts/run_frontend_tests.sh       # só o shell Django: sem banco, sem docker
( cd frontend && "$PYTHON_FRONTEND" manage.py test shell -v 2 )
$PYTHON -m unittest discover -s tests -p 'test_alerts.py'  # um arquivo da suíte (testes com banco leem HS_*_TEST_DSN)
```

O gate sobe um `postgres:16-alpine` novo (nunca toca `home_shopper-db`), aplica `db/*.sql` do zero,
roda provas SQL (RLS, órfãos, sessão BFF), reaplica migrações idempotentes, valida constraints nomeadas,
roda `scripts/guard_dados_sensiveis.py` e a suíte `unittest`. Exige `OK` sem `skipped` e nº de testes
rodados == nº de `def test` declarados. Ambiente local: `python3 scripts/prepare_env.py` cria `.env`
a partir de `.env.example` (nunca leia, copie nem imprima `.env`).

## Convenções

- **Testes:** `unittest` (`tests/test_*.py`), **não pytest**. Todo `def test` precisa ser coletado.
- **Commit antes do gate:** `frontend/shell/tests.py::test_protected_trees_are_byte_identical_to_base`
  falha se `api/` ou `design_system/` tiverem diff contra `HEAD` ou arquivos não rastreados.
  Faça commit das mudanças nessas árvores **antes** de rodar o gate.
- **SQL/Python:** `psycopg2` direto, **sem ORM**. Identificadores em inglês, `snake_case`, tabelas no plural.
- **Constraints sempre nomeadas:** `pk_<tabela>`, `fk_<filha>_<mãe>`, `uk_<tabela>_<colunas>`,
  `ck_<tabela>_<regra>`. O gate reprova qualquer constraint sem prefixo.
- **Migrações:** novos `db/NNN_nome.sql` aplicados em **ordem lexicográfica** (próximo número livre).
  A cadeia não é reaplicável por inteiro; migrações listadas na reaplicação do `run_tests.sh` devem ser idempotentes.
- **Permissões:** toda tabela/view nova precisa de `GRANT SELECT ... TO hs_app;` (veja `db/041_store_unit_map.sql`);
  views usam `security_invoker` (`db/027`). Sem GRANT, a API não enxerga o objeto.
- **Dinheiro e quantidades:** `NUMERIC`/`Decimal` no banco e em qualquer cálculo. Na borda HTTP, o
  novo é `Decimal` no modelo de resposta (Pydantic serializa como string, como em `MarketSummary`);
  campos legados `float` de exibição (`PriceRef.base_price`, `LastPurchase.unit_price`/`paid_total`,
  `ProductPriceStore.price*`) são exceção histórica — nunca recompute a partir deles.
- **Privacidade (LGPD):** chave de acesso NFC-e, CPF e `.env` nunca vão para o git; fixtures só com dado sintético.
- Decisões novas: ADR em `docs/adr/` ou nota em `docs/decisions/`; contratos de API em `docs/api/`.

## Onde estão as regras de domínio

- `CONTEXT.md` — glossário (produto canônico, variante, apresentação, unidade de venda, equivalência confirmada,
  candidato GS1). Use esses termos; não trate semelhança de texto como equivalência.
- `PRD.md` — requisitos normativos e retrato as-built (§15–§18); âncoras `PRD §x.y` são citadas por ADRs.
- `docs/adr/` (identidade, revisão/consolidação, unidades e base_price, isolamento, privacidade, idempotência),
  `docs/decisions/`, `docs/api/`, `docs/lgpd/`, `docs/ERD.md`, `docs/DECISIONS.md`, `docs/SPRINTS.md`.
- `DESIGN.md`, `WIREFRAMES.md`, `frontend/README.md` — UI e design system.
- `README.md` — problema, convenções e passo a passo de ambiente/banco.

`.worktrees/` contém worktrees de outras branches: não edite nem busque código lá.

# Gate da CI para o shell Django (frontend) — 2026-10-29

- **Card:** `t_a1ac8358` (`TASK-FE-CI-SHELL`).
- **Âmbito:** infraestrutura de teste. Não é ADR de domínio.
- **Estado:** decidida e implementada; sem commit/push (aguardando autorização).

## Contexto

`frontend/shell/tests.py` tinha 8 testes `SimpleTestCase` que ninguém executava
no gate: nem `scripts/run_tests.sh` nem `.github/workflows/ci.yml` mencionavam
`frontend/`, `manage.py` ou `django`. O shell podia quebrar sem que o gate
percebesse — os testes existiam, mas não bloqueavam merge.

## Decisão

1. O passo do shell é um script próprio, `scripts/run_frontend_tests.sh`.
   `scripts/run_tests.sh` o chama como **passo 0** (antes de subir qualquer
   container) e o job `frontend-shell` da CI roda **o mesmo arquivo**. Um único
   lugar define o comando; duplicar o comando nos dois lados foi o que permitiu
   a divergência anterior (a CI só rodava o que estava escrito duas vezes).
2. O passo **não** depende de Docker, Postgres, psql ou DSN: os 8 testes são
   `SimpleTestCase` (`settings.DATABASES = {}` no `frontend/config/settings.py`).
   Na CI ele roda em `ubuntu-latest` sem `services:`.
3. Regras de gate iguais às dos outros passos:
   - teste vermelho reprova;
   - `OK` com parêntese (pulado) reprova;
   - **zero testes executados reprova**: a contagem `Ran N tests` tem de bater
     com o número de `def test_` em `frontend/shell/tests.py`;
   - `STATICFILES_DIRS` tem de resolver `design_system/tokens.css` e
     `design_system/design-system.css` no runner, provado no log via
     `django.contrib.staticfiles.finders` (com `DEBUG=True`, `{% static %}`
     apenas concatena a URL e não prova que o arquivo existe).

## Fora do gate, por decisão separada

`frontend/tests/browser_smoke.py` (Playwright + axe-core) **não** entra neste
gate. Ele exige Chromium instalado e um servidor local rodando, e não é
pré-requisito dos testes do shell. O pacote `playwright` chega pela
`frontend/requirements-dev.txt`, mas nenhum navegador é baixado na CI e o script
não é executado.

Consequência registrada: a acessibilidade automatizada (WCAG A/AA via axe) e a
verificação de teclado/responsividade continuam dependendo de execução manual
documentada em `frontend/README.md`; quebrar `browser_smoke.py` não reprova
merge hoje. Levar esse smoke para a CI (com download de Chromium e servidor
dedicado) é trabalho de outro card, se for desejado.

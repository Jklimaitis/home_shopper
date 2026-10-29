#!/usr/bin/env bash
# =============================================================================
# run_frontend_tests.sh -- gate do shell Django (frontend/shell/tests.py)
# =============================================================================
#
# Passo do gate que roda a suite do shell de apresentacao: 8 testes
# `SimpleTestCase` (NENHUM toca banco). Por isso este script NAO precisa de
# docker, de postgres, de psql nem de DSN: so' de um python com Django.
#
# Por que e' um script separado:
#   * `scripts/run_tests.sh` o chama como um dos passos (gate completo local);
#   * `.github/workflows/ci.yml` roda ESTE arquivo como job proprio, em runner
#     limpo, sem servico de Postgres. Um unico lugar decide o que e' "o passo"
#     nos dois ambientes -- copiar o comando nos dois lados ja divergiu antes.
#
# Garantias (as mesmas regras do run_tests.sh):
#   * falha o gate se qualquer teste do shell falhar;
#   * imprime a contagem executada;
#   * "zero testes executados" e' FALHA, nao passe no vacuo: a contagem tem de
#     bater com o numero de `def test_` de `frontend/shell/test*.py`;
#   * `STATICFILES_DIRS` tem de resolver `design_system/tokens.css` e
#     `design_system/design-system.css` NO RUNNER -- provado no log por
#     `django.contrib.staticfiles.finders`, nao presumido.
#
# Uso:
#   ./scripts/run_frontend_tests.sh
#   PYTHON_FRONTEND=/caminho/venv/bin/python ./scripts/run_frontend_tests.sh
#
# Requisitos: python 3.12+ com `frontend/requirements.txt` instalado (Django).
# Sem PYTHON_FRONTEND, usa `frontend/.venv/bin/python` e depois `python3`.
#
# Fora do gate, de proposito: `frontend/tests/browser_smoke.py`
# (Playwright/axe-core). Ele exige Chromium + servidor local e nao e'
# pre-requisito dos testes do shell; decisao registrada em
# `docs/decisions/2026-10-29-gate-frontend-shell.md`.
# =============================================================================

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FRONTEND="$ROOT/frontend"
APP="shell"

log()  { printf '%s\n' "$*"; }
titulo() { printf '\n=== %s ===\n' "$*"; }
erro() { printf '\n[ERRO] %s\n' "$*" >&2; exit 1; }

LOGDIR="$(mktemp -d "${TMPDIR:-/tmp}/hs-frontend-tests.XXXXXX")"
LOG="$LOGDIR/shell.log"

titulo "shell Django (frontend) -- sem banco, sem docker"

[ -f "$FRONTEND/manage.py" ] || erro "frontend/manage.py nao existe em $FRONTEND"
[ -f "$FRONTEND/shell/tests.py" ] || erro "frontend/shell/tests.py nao existe"

# -----------------------------------------------------------------------------
# 1. Interpretador com Django
# -----------------------------------------------------------------------------
if [ -n "${PYTHON_FRONTEND:-}" ]; then
    PY="$PYTHON_FRONTEND"
else
    PY=""
    for cand in "$FRONTEND/.venv/bin/python" "$ROOT/.venv/bin/python"; do
        [ -x "$cand" ] && { PY="$cand"; break; }
    done
    [ -n "$PY" ] || PY="$(command -v python3 || true)"
fi
[ -n "$PY" ] || erro "nenhum python encontrado; defina PYTHON_FRONTEND=/caminho/venv/bin/python"

versao_django="$("$PY" -m django --version 2>/dev/null)" \
    || erro "$PY nao importa django; instale frontend/requirements.txt nesse interpretador (ou defina PYTHON_FRONTEND)"
log "python: $PY (Django $versao_django)"

# -----------------------------------------------------------------------------
# 2. STATICFILES_DIRS resolve design_system/ no runner
# -----------------------------------------------------------------------------
# `{% static %}` com DEBUG ligado so' concatena STATIC_URL + caminho: ele NAO
# prova que o arquivo existe. Quem prova e' o finder do staticfiles, que e' o
# mesmo resolvedor que serve os CSS. Sem esta checagem, um checkout sem o
# diretorio `design_system/` passaria com links para arquivos inexistentes.
titulo "STATICFILES_DIRS / design_system no runner"
(
    cd "$FRONTEND"
    "$PY" - <<'PY'
import os
import sys
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django

django.setup()
from django.conf import settings
from django.contrib.staticfiles import finders

for entrada in settings.STATICFILES_DIRS:
    if isinstance(entrada, tuple):
        prefixo, caminho = entrada
        print(f"STATICFILES_DIRS: {prefixo!r} -> {Path(caminho).resolve()}")
    else:
        print(f"STATICFILES_DIRS: {Path(entrada).resolve()}")

esperados = ["design_system/tokens.css", "design_system/design-system.css"]
faltando = []
for rel in esperados:
    achado = finders.find(rel)
    if not achado:
        print(f"FALTA: staticfiles nao resolve {rel}")
        faltando.append(rel)
    else:
        print(f"ok: {rel} -> {achado}")

if faltando:
    print(f"[ERRO] nao resolvido(s): {', '.join(faltando)}", file=sys.stderr)
    sys.exit(1)
PY
) || erro "STATICFILES_DIRS nao resolve design_system/ -- os testes do shell nao tem como passar"

# -----------------------------------------------------------------------------
# 3. Suite do shell
# -----------------------------------------------------------------------------
titulo "manage.py test $APP"
if ! ( cd "$FRONTEND" && "$PY" manage.py test "$APP" -v 2 ) >"$LOG" 2>&1; then
    tail -40 "$LOG" >&2
    erro "suite do shell vermelha (log: $LOG)"
fi
cat "$LOG"

# -----------------------------------------------------------------------------
# 4. Contagem: nao passar no vacuo
# -----------------------------------------------------------------------------
titulo "contagem"
rodados=$(grep -oE '^Ran [0-9]+ tests' "$LOG" | grep -oE '[0-9]+' | head -1 || true)
rodados="${rodados:-0}"
declarados=$(cat "$FRONTEND/$APP"/test*.py 2>/dev/null | grep -c 'def test_' || true)
declarados="${declarados:-0}"

[ "$declarados" -gt 0 ] || erro "nenhum 'def test_' declarado em frontend/$APP/test*.py"
# A trava de vazio vem ANTES do `OK`: com zero testes o Django imprime
# `NO TESTS RAN` e nunca `OK`, mas a mensagem que interessa ao revisor e'
# esta -- "zero testes executados" e' falha explicita do gate.
[ "$rodados" -gt 0 ] || erro "zero testes executados -- o gate nao passa no vacuo"

grep -qE '^OK$' "$LOG" \
    || { tail -20 "$LOG" >&2; erro "suite do shell nao terminou verde limpo (pulado, falha ou erro)"; }

[ "$rodados" -eq "$declarados" ] \
    || erro "rodaram $rodados de $declarados testes do shell -- coleta incompleta"

log "Ran $rodados tests -- OK (declarados: $declarados, zero pulados)"
log "log: $LOG"
log "shell Django verde"

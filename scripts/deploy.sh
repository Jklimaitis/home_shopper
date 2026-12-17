#!/usr/bin/env bash
#
# Deploy do home_shopper no servidor ubuntu-hermes.
#
# O código vive no PC (WSL); o servidor recebe por Git e roda o serviço.
# Este script não copia arquivo: ele publica o que já está commitado.
#
# Uso:
#   scripts/deploy.sh                      # publica origin/main; para se houver migração
#   scripts/deploy.sh --dry-run            # mostra o que faria, sem tocar em nada
#   scripts/deploy.sh --aplicar-migracao   # faz dump, aplica db/*.sql do intervalo e publica
#   scripts/deploy.sh --migracao-aplicada  # pula a migração porque você já aplicou à mão
#   scripts/deploy.sh --so-guard           # emergência declarada: pula a suíte, mantém o guard

# Regras:
#   * Ordem: pre-checagens e plano (so leitura) -> bloqueios -> gate -> backup
#     + DDL -> pull/restart. Nada e alterado no servidor antes do gate verde.
#   * Gate: guard de dados sensiveis + suite completa (`python -m unittest
#     discover`, o mesmo comando do CI). Suite vermelha aborta o deploy.
#     --so-guard pula so a suite; o guard roda sempre.
#   * DDL nunca e aplicado por acidente: exige --aplicar-migracao ou --migracao-aplicada.
#   * So migracao NOVA (A) do intervalo e aplicada. Migracao existente editada
#     ou removida (M/D) e BLOQUEIO: a cadeia db/ nao e reaplicavel por inteiro;
#     --aplicar-migracao recusa sem aplicar nada e pede revisao manual
#     (depois, --migracao-aplicada).
#   * Com --aplicar-migracao o script faz um pg_dump antes e aplica na ordem,
#     parando no primeiro erro (ON_ERROR_STOP).
#   * O conteudo de cada migracao vem do commit publicado (`git show ALVO:arq`),
#     nunca do working tree, e vai por stdin: o arquivo nao precisa existir no
#     servidor antes do pull.
#   * Sem senha na linha de comando: a conexao usa o socket local do Postgres,
#     que e `trust` para `local` no pg_hba.

set -euo pipefail

HOST="${DEPLOY_HOST:-hermes@192.168.68.61}"
KEY="${DEPLOY_KEY:-$HOME/.ssh/id_ed25519_ubuntu_hermes}"
REMOTE_DIR="${DEPLOY_DIR:-/home/hermes/projects/home_shopper}"
SERVICO="${DEPLOY_SERVICO:-home-shopper-api}"
SAUDE="${DEPLOY_SAUDE:-http://127.0.0.1:8000/products}"
BRANCH="${DEPLOY_BRANCH:-main}"

# Postgres do servidor: binário extraído em ~/pg16, socket em /home/hermes.
PG_BIN="${DEPLOY_PG_BIN:-/home/hermes/pg16/usr/lib/postgresql/16/bin}"
PG_LIB="${DEPLOY_PG_LIB:-/home/hermes/pg16/usr/lib/x86_64-linux-gnu:/home/hermes/pg16/usr/lib/postgresql/16/lib}"
PG_SOCK="${DEPLOY_PG_SOCK:-/home/hermes}"
PG_ROLE="${DEPLOY_PG_ROLE:-home_shopper}"   # DONO do banco, não o hs_app da API
PG_DB="${DEPLOY_PG_DB:-home_shopper}"

DRY=0
APLICAR=0
JA_APLICADA=0
SO_GUARD=0
for arg in "$@"; do
  case "$arg" in
    --dry-run|-n)          DRY=1 ;;
    --aplicar-migracao)    APLICAR=1 ;;
    --migracao-aplicada)   JA_APLICADA=1 ;;
    --so-guard)            SO_GUARD=1 ;;
    -h|--help)             sed -n '3,32p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "uso: $0 [--dry-run] [--so-guard] [--aplicar-migracao|--migracao-aplicada]" >&2; exit 64 ;;
  esac
done
if [ "$APLICAR" -eq 1 ] && [ "$JA_APLICADA" -eq 1 ]; then
  echo "escolha um dos dois, nao ambos" >&2; exit 64
fi

erro()   { printf '\nFALHA: %s\n' "$*" >&2; exit 1; }
aviso()  { printf 'aviso: %s\n' "$*" >&2; }
titulo() { printf '\n== %s\n' "$*"; }

remoto() { ssh -o BatchMode=yes -o ConnectTimeout=10 -i "$KEY" "$HOST" "$@"; }

psql_remoto() {
  remoto "export LD_LIBRARY_PATH='$PG_LIB'; '$PG_BIN/psql' -h '$PG_SOCK' -U '$PG_ROLE' -d '$PG_DB' -v ON_ERROR_STOP=1 -q"
}

# --- 1. pre-checagens --------------------------------------------------------
git rev-parse --is-inside-work-tree >/dev/null 2>&1 || erro "rode de dentro do repositorio"
[ -r "$KEY" ] || erro "chave SSH ausente: $KEY"

if git status --porcelain | grep -q .; then
  aviso "ha alteracoes nao commitadas; o deploy publica o commit, nao o working tree"
fi

git fetch -q origin || erro "git fetch falhou"
ALVO="$(git rev-parse "origin/$BRANCH")" || erro "branch origin/$BRANCH nao encontrada"

# --- 2. o que o servidor tem hoje -------------------------------------------
ATUAL="$(remoto "git -C '$REMOTE_DIR' rev-parse HEAD")" \
  || erro "nao consegui ler o HEAD do servidor em $REMOTE_DIR"

if [ "$ATUAL" = "$ALVO" ]; then
  echo "servidor ja esta em ${ALVO:0:7} — nada a publicar."
  exit 0
fi

git cat-file -e "$ATUAL" 2>/dev/null \
  || erro "servidor esta em ${ATUAL:0:7}, commit desconhecido aqui — o deploy exige fast-forward dos dois lados"

titulo "plano"
printf '  servidor : %s %s\n' "${ATUAL:0:7}" "$(git log -1 --format=%s "$ATUAL" | cut -c1-64)"
printf '  destino  : %s %s\n' "${ALVO:0:7}" "$(git log -1 --format=%s "$ALVO" | cut -c1-64)"
printf '  servico  : %s (%s)\n' "$SERVICO" "$HOST"
printf '\n  commits a publicar:\n'
git log --oneline --no-decorate "$ATUAL..$ALVO" | sed 's/^/    /'

# --- 3. migracao no intervalo -----------------------------------------------
# `--no-renames`: migracao renomeada aparece como D + A, nunca some como R.
# Novas (A) sao candidatas a aplicar. Qualquer outra mudanca em db/*.sql
# (M editada, D removida, T tipo trocado) e BLOQUEIO: a cadeia db/ nao e
# reaplicavel por inteiro, entao reaplicar sozinho um arquivo antigo editado
# pode quebrar ou divergir a base. Isso pede revisao humana.
MIGRACOES="$(git diff --no-renames --name-only --diff-filter=A "$ATUAL" "$ALVO" -- 'db/*.sql')" \
  || erro "git diff das migracoes falhou"
ALTERADAS="$(git diff --no-renames --name-status --diff-filter=MDT "$ATUAL" "$ALVO" -- 'db/*.sql')" \
  || erro "git diff das migracoes falhou"

BLOQUEIO=0            # ha migracao e nenhuma flag informada
BLOQUEIO_ALTERADA=0   # ha migracao existente editada/removida no intervalo
if [ -n "$MIGRACOES" ]; then
  titulo "o intervalo traz migracao de banco (nova, a aplicar)"
  printf '%s\n' "$MIGRACOES" | sed 's/^/    /'
fi
if [ -n "$ALTERADAS" ]; then
  titulo "BLOQUEIO: migracao existente foi editada ou removida no intervalo"
  printf '%s\n' "$ALTERADAS" | sed 's/^/    /'
  BLOQUEIO_ALTERADA=1
fi
if { [ -n "$MIGRACOES" ] || [ -n "$ALTERADAS" ]; } \
   && [ "$APLICAR" -eq 0 ] && [ "$JA_APLICADA" -eq 0 ]; then
  BLOQUEIO=1
fi

explicar_alterada() {
  cat <<FIM
  Migracao ja existente (M/D/T acima) mudou entre ${ATUAL:0:7} e ${ALVO:0:7}.
  A cadeia db/ nao e reaplicavel por inteiro: o script NAO reaplica arquivo
  antigo editado, e com --aplicar-migracao nao aplica nada (nem as novas do
  intervalo), para nao deixar a base num meio-caminho. Revise a mudanca e
  aplique o DDL a mao; depois publique com --migracao-aplicada.
FIM
}

# --- 4. dry-run --------------------------------------------------------------
if [ "$DRY" -eq 1 ]; then
  titulo "dry-run (nada foi alterado)"
  if [ "$BLOQUEIO_ALTERADA" -eq 1 ] && [ "$JA_APLICADA" -eq 0 ]; then
    echo "  pararia aqui: BLOQUEIO por migracao existente editada/removida."
    explicar_alterada
    exit 0
  fi
  if [ "$BLOQUEIO" -eq 1 ]; then
    echo "  pararia aqui: migracao pendente e nenhuma flag informada."
    echo "  saida: --aplicar-migracao (faz dump, aplica e publica)"
    exit 0
  fi
  echo "  faria: gate (guard de dados sensiveis$([ "$SO_GUARD" -eq 0 ] && echo ' + suite'))"
  if [ "$APLICAR" -eq 1 ] && [ -n "$MIGRACOES" ]; then
    echo "  faria: pg_dump -Fc como rede de seguranca"
    echo "  faria: aplicar $(printf '%s\n' "$MIGRACOES" | grep -c . || true) arquivo(s) de db/ lidos do commit ${ALVO:0:7}, na ordem, parando no primeiro erro"
  fi
  echo "  faria: git -C $REMOTE_DIR pull --ff-only"
  echo "  faria: systemctl --user restart $SERVICO"
  echo "  verificaria: is-active + HTTP 200 em $SAUDE"
  exit 0
fi

# Migracao existente editada/removida: --aplicar-migracao recusa sem aplicar
# nada (nem as novas); sem flag tambem para. So --migracao-aplicada (o operador
# declara que ja resolveu o DDL a mao) segue adiante.
if [ "$BLOQUEIO_ALTERADA" -eq 1 ] && [ "$JA_APLICADA" -eq 0 ]; then
  printf '\n'
  explicar_alterada
  printf '\n  Nada foi alterado no servidor.\n\n'
  exit 2
fi

if [ "$BLOQUEIO" -eq 1 ]; then
  cat <<FIM

  Nada foi alterado no servidor. Duas saidas:

    scripts/deploy.sh --aplicar-migracao   # o script faz dump, aplica e publica
    scripts/deploy.sh --migracao-aplicada  # se voce ja aplicou a mao

FIM
  exit 2
fi

# --- 5. gate: roda ANTES de qualquer alteracao no servidor ------------------
rodar_gate() {
  titulo "gate: nada vai ao servidor sem passar aqui"
  local guard_out suite_out
  guard_out="$(mktemp)"; suite_out="$(mktemp)"
  # shellcheck disable=SC2064
  trap "rm -f '$guard_out' '$suite_out'" EXIT

  printf '  guard de dados sensiveis ... '
  python3 scripts/guard_dados_sensiveis.py >"$guard_out" 2>&1 \
    || { echo; cat "$guard_out" >&2; erro "o guard reprovou o repositorio — nada foi alterado no servidor"; }
  echo "ok"

  if [ "$SO_GUARD" -eq 1 ]; then
    aviso "--so-guard: a suite NAO foi executada. Publicando sem prova de teste."
    return 0
  fi

  local suite_py="" candidato
  for candidato in api/.venv/bin/python .venv/bin/python venv/bin/python; do
    [ -x "$candidato" ] && { suite_py="$candidato"; break; }
  done
  [ -n "$suite_py" ] || erro "nenhuma venv encontrada (api/.venv, .venv, venv) — o gate exige a suite. Use --so-guard apenas em emergencia declarada"

  printf '  suite (%s) ... ' "$suite_py"
  if ! "$suite_py" -m unittest discover -s tests -p 'test_*.py' >"$suite_out" 2>&1; then
    echo; tail -15 "$suite_out" >&2
    erro "suite vermelha — nada foi alterado no servidor (sem backup, sem DDL, sem pull). Se a falha for banco fora do ar, suba o Postgres antes"
  fi
  echo "ok"
}

# --- 6. aplicar migracao (conteudo do commit ALVO, nunca do working tree) ----
aplicar_migracoes() {
  [ -n "$MIGRACOES" ] || { echo "  nenhuma migracao nova no intervalo"; return 0; }

  # Existencia conferida no objeto do commit antes de qualquer acao remota.
  local arq
  while IFS= read -r arq; do
    [ -n "$arq" ] || continue
    git cat-file -e "$ALVO:$arq" 2>/dev/null \
      || erro "arquivo ausente no commit ${ALVO:0:7}: $arq"
  done <<< "$MIGRACOES"

  titulo "backup antes do DDL"
  local dump
  dump="$(remoto "mkdir -p ~/backups && chmod 700 ~/backups && export LD_LIBRARY_PATH='$PG_LIB' && '$PG_BIN/pg_dump' -h '$PG_SOCK' -U '$PG_ROLE' -d '$PG_DB' -Fc -f ~/backups/pre-deploy-\$(date -u +%Y%m%dT%H%M%SZ).dump && ls -1t ~/backups/pre-deploy-*.dump | head -1")" \
    || erro "pg_dump falhou — migracao NAO aplicada e nada publicado"
  printf '  %s (%s)\n' "$dump" "$(remoto "du -h '$dump' | cut -f1")"

  titulo "aplicando migracao (lida de ${ALVO:0:7})"
  local saida
  while IFS= read -r arq; do
    [ -n "$arq" ] || continue
    printf '  %s\n' "$arq"
    if ! saida="$(git show "$ALVO:$arq" | psql_remoto 2>&1)"; then
      printf '%s\n' "$saida" | sed 's/^/    /' >&2
      erro "migracao falhou em $arq — servidor segue no commit ${ATUAL:0:7}"
    fi
    printf '%s\n' "$saida" | grep -E 'NOTICE' | sed 's/^ */    /' || true
    echo "    aplicada"
  done <<< "$MIGRACOES"

  remoto "export LD_LIBRARY_PATH='$PG_LIB'; '$PG_BIN/psql' -h '$PG_SOCK' -U '$PG_ROLE' -d '$PG_DB' -tAc 'SELECT 1'" >/dev/null \
    || erro "banco nao responde apos a migracao"
  echo "  banco responde OK"
}

rodar_gate

if [ "$APLICAR" -eq 1 ]; then
  aplicar_migracoes
fi

if [ "$JA_APLICADA" -eq 1 ]; then
  aviso "seguindo por --migracao-aplicada: assumo que o DDL ja foi aplicado"
fi

# --- 7. publicar -------------------------------------------------------------
titulo "publicando"
remoto "cd '$REMOTE_DIR' && git pull --ff-only -q" \
  || erro "pull falhou no servidor — verifique se ha alteracao local la (git -C $REMOTE_DIR status)"

remoto "systemctl --user restart '$SERVICO'" || erro "restart falhou"

titulo "verificando"
ESTADO="$(remoto "systemctl --user is-active '$SERVICO'" || true)"
printf '  servico : %s\n' "$ESTADO"

CODIGO="$(remoto "for i in 1 2 3 4 5; do c=\$(curl -s -o /dev/null -w '%{http_code}' '$SAUDE'); \
  if [ \"\$c\" = 200 ]; then echo \"\$c\"; exit 0; fi; sleep 2; done; echo \"\${c:-000}\"; exit 1" || true)"
printf '  saude   : HTTP %s em %s\n' "$CODIGO" "$SAUDE"

if [ "$ESTADO" != "active" ] || [ "$CODIGO" != "200" ]; then
  cat <<FIM

  Deploy NAO confirmado. Rollback do codigo (o DDL nao volta junto — confira a migracao):

    ssh -i $KEY $HOST "cd $REMOTE_DIR && git reset --hard ${ATUAL:0:7} && systemctl --user restart $SERVICO"

FIM
  exit 1
fi

titulo "concluido"
printf '  %s -> %s\n' "${ATUAL:0:7}" "${ALVO:0:7}"

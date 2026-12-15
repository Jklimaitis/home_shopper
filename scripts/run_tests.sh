#!/usr/bin/env bash
# =============================================================================
# run_tests.sh -- espelho local do gate da CI, em banco descartavel
# =============================================================================
#
# Sobe um `postgres:16-alpine` NOVO (nome e porta efemeros), aplica a cadeia
# `db/*.sql` do zero, cria os bancos descartaveis que a suite Python usa, roda
# as provas SQL (RLS, orfao, sessao do BFF), o smoke test e a suite unittest --
# os mesmos passos e os mesmos limiares do `.github/workflows/ci.yml`.
#
# O passo 0 e' a suite do shell Django (`frontend/`, 8 `SimpleTestCase`), que
# NAO usa banco: ele roda antes de qualquer container e e' exatamente o que
# `scripts/run_frontend_tests.sh` faz sozinho -- o mesmo script que o job
# `frontend-shell` da CI executa num runner sem Postgres.
#
# Por que existe: a CI so roda no GitHub. Sem isto, "passou" numa maquina local
# e uma afirmacao sem prova, e a cadeia de migracoes pode estar quebrada num
# banco limpo sem ninguem ver.
#
# Garantias:
#   * NUNCA toca o container canonico `home_shopper-db` nem o banco de
#     producao -- o servidor e um container novo, com volume anonimo, removido
#     no fim (trap), inclusive quando o script falha.
#   * Nenhum segredo e impresso: a senha do banco e gerada por execucao.
#   * Cada log TEM de conter assercao de verdade; um passo que nao imprime
#     nada e tratado como falha (o gate nao passa no vacuo).
#
# Uso:
#   ./scripts/run_tests.sh              # gate completo
#   PYTHON=/caminho/venv/bin/python ./scripts/run_tests.sh
#   ./scripts/run_tests.sh --keep       # nao remove o container no fim
#
# Requisitos: docker, psql (cliente), python com as dependencias de
# requirements.txt e um python com as de frontend/requirements.txt (Django).
# Sem venv encontrada, usa `PYTHON` (suite Python) e `PYTHON_FRONTEND` (shell).
# =============================================================================

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

KEEP=0
[ "${1:-}" = "--keep" ] && KEEP=1

DB_USER="home_shopper"
DB_NAME="home_shopper"
DB_PASSWORD="$(openssl rand -hex 16)"
CONTAINER="hs-tests-$(date +%Y%m%d%H%M%S)-$$"
LOGDIR="$(mktemp -d "${TMPDIR:-/tmp}/hs-tests.XXXXXX")"
DISPOSABLE_DBS=(hs_ingest_test_local hs_consolidation_test_local hs_catalog_requests_test_local hs_product_merge_test_local hs_export_test_local)

log()  { printf '%s\n' "$*"; }
titulo() { printf '\n=== %s ===\n' "$*"; }
erro() { printf '\n[ERRO] %s\n' "$*" >&2; exit 1; }

# Impressao digital da estrutura (colunas, constraints, indices e funcoes de
# `public`, `sess` e `app`). Prova que reaplicar `db/025` nao muda nada.
estrutura() {
    "${PSQL[@]}" -d "$DB_NAME" -tAc "
        SELECT count(*)::text || ' objetos; md5=' || md5(string_agg(x, '|' ORDER BY x))
          FROM (
            SELECT 'col:' || table_schema || '.' || table_name || '.' || column_name || ':' || data_type AS x
              FROM information_schema.columns
             WHERE table_schema IN ('public', 'sess')
            UNION ALL
            SELECT 'con:' || conname || ':' || contype::text FROM pg_constraint
            UNION ALL
            SELECT 'idx:' || schemaname || '.' || indexname FROM pg_indexes
             WHERE schemaname IN ('public', 'sess')
            UNION ALL
            SELECT 'fn:' || p.oid::regprocedure::text || ':' || p.prosecdef::text
              FROM pg_proc p JOIN pg_namespace ns ON ns.oid = p.pronamespace
             WHERE ns.nspname IN ('public', 'sess', 'app')
          ) s"
}

limpar() {
    if [ "$KEEP" -eq 1 ]; then
        log "container preservado: $CONTAINER (logs em $LOGDIR)"
        return
    fi
    docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
}
trap limpar EXIT

# -----------------------------------------------------------------------------
# 0. Shell Django (frontend) -- sem banco, sem docker
# -----------------------------------------------------------------------------
# Mesmo script que o job `frontend-shell` da CI roda: um unico lugar define o
# passo. Falha aqui falha o gate inteiro, como qualquer outro passo.
titulo "shell Django (frontend)"
"$ROOT/scripts/run_frontend_tests.sh" || erro "suite do shell Django vermelha"

command -v docker >/dev/null || erro "docker ausente"
command -v psql   >/dev/null || erro "psql (cliente) ausente"

if [ -n "${PYTHON:-}" ]; then
    SUITE_PY="$PYTHON"
else
    SUITE_PY=""
    for cand in api/.venv/bin/python .venv/bin/python venv/bin/python; do
        [ -x "$cand" ] && { SUITE_PY="$cand"; break; }
    done
    [ -n "$SUITE_PY" ] || SUITE_PY="$(command -v python3 || true)"
fi
[ -n "$SUITE_PY" ] || erro "nenhum python encontrado; defina PYTHON=/caminho/venv/bin/python"
"$SUITE_PY" -c 'import psycopg2' 2>/dev/null \
    || erro "$SUITE_PY nao importa psycopg2; instale requirements.txt nesse interpretador (ou defina PYTHON)"

# -----------------------------------------------------------------------------
# 1. Servidor descartavel
# -----------------------------------------------------------------------------
titulo "servidor descartavel (postgres:16-alpine)"
docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
docker run -d --name "$CONTAINER" \
    -e POSTGRES_USER="$DB_USER" \
    -e POSTGRES_PASSWORD="$DB_PASSWORD" \
    -e POSTGRES_DB="$DB_NAME" \
    -p "127.0.0.1::5432" \
    postgres:16-alpine >/dev/null
PORTA_HOST="$(docker port "$CONTAINER" 5432/tcp | sed -E 's/.*:([0-9]+)$/\1/')"
[ -n "$PORTA_HOST" ] || erro "nao consegui descobrir a porta do container"

export PGPASSWORD="$DB_PASSWORD"
# Sem `-q`: `-q` engole NOTICE, e os self-checks das migracoes falam por NOTICE.
PSQL=(psql -h 127.0.0.1 -p "$PORTA_HOST" -U "$DB_USER" -v ON_ERROR_STOP=1)
for _ in $(seq 1 60); do
    docker exec "$CONTAINER" pg_isready -U "$DB_USER" -d "$DB_NAME" >/dev/null 2>&1 && break
    sleep 1
done
docker exec "$CONTAINER" pg_isready -U "$DB_USER" -d "$DB_NAME" >/dev/null 2>&1 \
    || erro "o servidor descartavel nao subiu"
log "pronto em 127.0.0.1:$PORTA_HOST (container $CONTAINER)"

# -----------------------------------------------------------------------------
# 2. Cadeia de migracoes num banco limpo
# -----------------------------------------------------------------------------
titulo "db/*.sql em banco limpo"
for f in db/*.sql; do
    "${PSQL[@]}" -d "$DB_NAME" -f "$f" >/dev/null \
        || erro "migracao falhou em banco limpo: $f"
    log "ok $f"
done
"${PSQL[@]}" -d "$DB_NAME" -f seeds/2026-10-05-categories-and-attributes.sql >/dev/null \
    || erro "seed de categorias falhou"
log "ok seeds/2026-10-05-categories-and-attributes.sql"
"${PSQL[@]}" -d "$DB_NAME" -f seeds/2026-11-29-laticinios-product-type.sql >/dev/null \
    || erro "seed do eixo product_type (Laticinios) falhou"
log "ok seeds/2026-11-29-laticinios-product-type.sql"
"${PSQL[@]}" -d "$DB_NAME" -f seeds/2026-11-30-laticinios-variant.sql >/dev/null \
    || erro "seed do eixo variant (Laticinios) falhou"
log "ok seeds/2026-11-30-laticinios-variant.sql"

# Reaplicacao: as migracoes estruturais desta cadeia tem de ser no-op na
# segunda passada -- `db/025` (sessao do BFF) e `db/030` (soft-delete de fusao).
# A cadeia inteira NAO e reaplicavel -- `db/001` usa `CREATE TABLE` sem
# `IF NOT EXISTS` --, entao a prova de idempotencia e das migracoes em questao,
# que e o que os cards exigem.
titulo "reaplicacao de db/025, db/030, db/033, db/034, db/035, db/036, db/041 (idempotencia)"
for mig in db/025_bff_session.sql db/030_products_merge_soft_delete.sql db/033_product_family.sql db/034_products_store_made.sql db/036_p3_least_privilege.sql db/037_p3_login_atomic.sql db/038_p4_verify_email_semantics.sql db/039_p4_brand_coherence.sql db/041_store_unit_map.sql; do
    antes=$(estrutura)
    for _ in 1 2; do
        "${PSQL[@]}" -d "$DB_NAME" -f "$mig" >/dev/null \
            || erro "reaplicacao de $mig falhou"
    done
    depois=$(estrutura)
    [ "$antes" = "$depois" ] \
        || erro "a reaplicacao de $mig mudou a estrutura ($antes -> $depois)"
    log "$mig reaplicado 2x sem efeito estrutural"
done
log "estrutura final: $depois"

# -----------------------------------------------------------------------------
# 3. Bancos descartaveis da suite Python
# -----------------------------------------------------------------------------
titulo "bancos descartaveis da suite Python"
for db in "${DISPOSABLE_DBS[@]}"; do
    "${PSQL[@]}" -d postgres -c "CREATE DATABASE $db;" >/dev/null
    for f in db/*.sql; do
        "${PSQL[@]}" -d "$db" -f "$f" >/dev/null 2>"$LOGDIR/chain.err" \
            || { cat "$LOGDIR/chain.err" >&2; erro "migracao falhou em $db: $f"; }
    done
    "${PSQL[@]}" -d "$db" -f seeds/2026-10-05-categories-and-attributes.sql >/dev/null
    "${PSQL[@]}" -d "$db" -f seeds/2026-11-29-laticinios-product-type.sql >/dev/null
    "${PSQL[@]}" -d "$db" -f seeds/2026-11-30-laticinios-variant.sql >/dev/null
    log "ok $db"
done

# -----------------------------------------------------------------------------
# 4. Provas SQL
# -----------------------------------------------------------------------------
titulo "provas SQL"
# `db/020` e `db/025` criam os papeis SEM senha de proposito; aqui o banco e
# descartavel e os papeis recebem a senha da execucao so para autenticar.
"${PSQL[@]}" -d "$DB_NAME" -c "ALTER ROLE hs_app PASSWORD '$DB_PASSWORD';" >/dev/null
"${PSQL[@]}" -d "$DB_NAME" -c "ALTER ROLE hs_session PASSWORD '$DB_PASSWORD';" >/dev/null

rodar() { # rodar <log> <papel> <banco> <arquivo>
    local log="$1" papel="$2" banco="$3" arquivo="$4"
    PGPASSWORD="$DB_PASSWORD" psql -h 127.0.0.1 -p "$PORTA_HOST" -U "$papel" -d "$banco" \
        -v ON_ERROR_STOP=1 -f "$arquivo" >"$LOGDIR/$log" 2>&1 \
        || { tail -20 "$LOGDIR/$log" >&2; erro "prova falhou: $arquivo"; }
}

rodar rls_setup.log      "$DB_USER"    "$DB_NAME"              tests/test_rls_setup.sql
rodar rls_hardening.log  hs_app        "$DB_NAME"              tests/test_rls_hardening.sql
rodar rls_isolation.log  hs_app        "$DB_NAME"              tests/test_rls_isolation.sql
rodar rls_mutation.log   "$DB_USER"    "$DB_NAME"              tests/test_rls_mutation.sql
rodar orphan.log         "$DB_USER"    "${DISPOSABLE_DBS[0]}"  tests/orphan_visibility_test.sql
rodar session_store.log  hs_session    "$DB_NAME"              tests/test_session_store.sql
rodar smoke.log          "$DB_USER"    "$DB_NAME"              tests/smoke_test.sql

# Limiares iguais aos da CI: um passo que nao imprime assercao nao passa.
declare -A MINIMO=(
    [rls_hardening.log]=6
    [rls_isolation.log]=45
    [rls_mutation.log]=9
    [session_store.log]=39
)
for log in "${!MINIMO[@]}"; do
    n=$(grep -cE "\|[[:space:]]*(PASS|FAIL)" "$LOGDIR/$log" || true)
    [ "$n" -ge "${MINIMO[$log]}" ] \
        || erro "$log tem $n assercao(oes); esperado >= ${MINIMO[$log]} -- o passo nao rodou de verdade"
    log "$log: $n assercao(oes)"
done
for log in "$LOGDIR"/*.log; do
    if grep -qE "\|[[:space:]]*FAIL" "$log"; then
        grep -nE "\|[[:space:]]*FAIL" "$log" >&2
        erro "FAIL encontrado em $(basename "$log")"
    fi
done
blocos=$(grep -c "RESULT: PASS" "$LOGDIR/smoke.log" || true)
mencoes=$(grep -c "PASS" "$LOGDIR/smoke.log" || true)
[ "$blocos" -ge 5 ] || erro "smoke test: $blocos blocos de assercao, esperado >= 5"
[ "$mencoes" -ge 20 ] || erro "smoke test: $mencoes mencoes de PASS, esperado >= 20"
log "smoke test: $blocos blocos, $mencoes mencoes de PASS"

# -----------------------------------------------------------------------------
# 4b. Toda constraint de `public` tem prefixo pk_/uk_/ck_/fk_
# -----------------------------------------------------------------------------
# Mesmo passo do ci.yml ("Every constraint is named"): a CI recusa constraint
# sem prefixo e o gate local tem de morder igual, senao "gate verde" nao cobre
# o que a CI reprova.
titulo "constraints nomeadas (pk_/uk_/ck_/fk_)"
sem_nome=$("${PSQL[@]}" -d "$DB_NAME" -tAc "
    SELECT coalesce(string_agg(conname, ', '), '')
      FROM pg_constraint c
      JOIN pg_namespace n ON n.oid = c.connamespace
     WHERE n.nspname = 'public'
       AND c.conname !~ '^(pk|uk|ck|fk)_';")
[ -z "$sem_nome" ] || erro "constraints sem prefixo pk_/uk_/ck_/fk_ em public: $sem_nome"
total_constraints=$("${PSQL[@]}" -d "$DB_NAME" -tAc "
    SELECT count(*) FROM pg_constraint c
      JOIN pg_namespace n ON n.oid = c.connamespace
     WHERE n.nspname = 'public';")
[ "$total_constraints" -ge 100 ] || erro "so $total_constraints constraints em public; o passo nao rodou de verdade"
log "constraints em public: $total_constraints, todas com prefixo pk_/uk_/ck_/fk_"

# -----------------------------------------------------------------------------
# 5. Guard de dado pessoal
# -----------------------------------------------------------------------------
titulo "guard de dado pessoal"
"$SUITE_PY" scripts/guard_dados_sensiveis.py || erro "o guard encontrou dado pessoal"

# -----------------------------------------------------------------------------
# 6. Suite Python
# -----------------------------------------------------------------------------
titulo "suite Python"
DSN_BASE="postgresql://$DB_USER:$DB_PASSWORD@127.0.0.1:$PORTA_HOST"
HS_INGEST_TEST_DSN="$DSN_BASE/${DISPOSABLE_DBS[0]}" \
HS_CONSOLIDATION_TEST_DSN="$DSN_BASE/${DISPOSABLE_DBS[1]}" \
HS_CATALOG_REQUESTS_TEST_DSN="$DSN_BASE/${DISPOSABLE_DBS[2]}" \
HS_PRODUCT_MERGE_TEST_DSN="$DSN_BASE/${DISPOSABLE_DBS[3]}" \
HS_EXPORT_TEST_DSN="$DSN_BASE/${DISPOSABLE_DBS[4]}" \
    "$SUITE_PY" -m unittest discover -s tests -p 'test_*.py' >"$LOGDIR/python.log" 2>&1 \
    || { tail -40 "$LOGDIR/python.log" >&2; erro "suite Python vermelha"; }

# Sem `-q`: o resumo tem de ser exatamente `OK` (sem `skipped=`), e o numero de
# testes rodados tem de bater com o de testes declarados -- a mesma checagem
# da CI, que existe porque uma coleta incompleta ja passou verde uma vez.
grep -qE '^OK$' "$LOGDIR/python.log" || { tail -20 "$LOGDIR/python.log" >&2; erro "suite nao terminou verde limpo (pulado, falha ou erro)"; }
rodados=$(grep -oE '^Ran [0-9]+ tests' "$LOGDIR/python.log" | grep -oE '[0-9]+' || echo 0)
declarados=$(grep -h 'def test' tests/*.py | wc -l | tr -d ' ')
[ "$rodados" -eq "$declarados" ] || erro "rodaram $rodados de $declarados testes -- coleta incompleta"
log "Ran $rodados tests -- OK (declarados: $declarados, zero pulados)"

titulo "GATE VERDE"
log "shell Django | banco limpo: cadeia db/*.sql + seeds | provas SQL | guard | suite Python"
log "logs: $LOGDIR"

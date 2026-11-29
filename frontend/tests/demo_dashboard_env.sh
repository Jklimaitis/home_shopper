#!/usr/bin/env bash
# Sobe um PostgreSQL descartável com o schema do home_shopper, os seeds, os
# dados sintéticos da Tela 3 (`demo_store_detail.sql`, de onde vêm lojas,
# produtos e observações de preço) e os da Tela 1 (`demo_dashboard.sql`:
# compras por mês, bordas da faixa ±10%, unidade mista, alertas e cobertura), e
# deixa as variáveis de conexão num arquivo temporário do host.
#
# Nunca toca o container canônico (`home_shopper-db`) nem o `.env` do
# repositório: o servidor é um container novo, com volume anônimo, e as senhas
# são geradas a cada execução. AUTH_PEPPER e JWT_SECRET_KEY são reaproveitados
# do ambiente do chamador (valores de desenvolvimento deste host).
#
# Uso:
#   AUTH_PEPPER=... JWT_SECRET_KEY=... frontend/tests/demo_dashboard_env.sh
#   docker rm -f hs-fe003-demo            # limpar depois da evidência
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CONTAINER="${CONTAINER:-hs-fe003-demo}"
DB_USER="home_shopper"
DB_NAME="home_shopper"
ENVFILE="${ENVFILE:-/tmp/hs-fe003-demo.env}"
DB_PASSWORD="$(openssl rand -hex 16)"
APP_PASSWORD="$(openssl rand -hex 16)"
API_PORT="${API_PORT:-8015}"

: "${AUTH_PEPPER:?exporte AUTH_PEPPER (valor de desenvolvimento deste host)}"
: "${JWT_SECRET_KEY:?exporte JWT_SECRET_KEY (valor de desenvolvimento deste host)}"

cd "$ROOT"
command -v docker >/dev/null || { echo "docker ausente" >&2; exit 1; }
command -v psql   >/dev/null || { echo "psql ausente" >&2; exit 1; }

docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
docker run -d --name "$CONTAINER" \
    -e POSTGRES_USER="$DB_USER" \
    -e POSTGRES_PASSWORD="$DB_PASSWORD" \
    -e POSTGRES_DB="$DB_NAME" \
    -p "127.0.0.1::5432" \
    postgres:16-alpine >/dev/null
PORT="$(docker port "$CONTAINER" 5432/tcp | sed -E 's/.*:([0-9]+)$/\1/')"
[ -n "$PORT" ] || { echo "porta do container não descoberta" >&2; exit 1; }

for _ in $(seq 1 60); do
    docker exec "$CONTAINER" pg_isready -U "$DB_USER" -d "$DB_NAME" >/dev/null 2>&1 && break
    sleep 1
done

export PGPASSWORD="$DB_PASSWORD"
PSQL=(psql -h 127.0.0.1 -p "$PORT" -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 -q)
for f in db/*.sql; do "${PSQL[@]}" -f "$f" >/dev/null; done
"${PSQL[@]}" -f seeds/2026-10-05-categories-and-attributes.sql >/dev/null
"${PSQL[@]}" -f frontend/tests/demo_store_detail.sql >/dev/null
"${PSQL[@]}" -f frontend/tests/demo_dashboard.sql >/dev/null
"${PSQL[@]}" -c "ALTER ROLE hs_app PASSWORD '$APP_PASSWORD';" >/dev/null

umask 077
cat > "$ENVFILE" <<EOF
export DB_HOST=127.0.0.1
export DB_PORT=$PORT
export DB_NAME=$DB_NAME
export DB_USER=$DB_USER
export DB_PASSWORD=$DB_PASSWORD
export DB_APP_USER=hs_app
export DB_APP_PASSWORD=$APP_PASSWORD
export AUTH_PEPPER=$AUTH_PEPPER
export JWT_SECRET_KEY=$JWT_SECRET_KEY
export API_PORT=$API_PORT
EOF

# Credencial de login do titular sintético (bcrypt + pepper do ambiente). O
# hash é calculado pelo próprio `api/auth.py`, não por uma cópia da regra.
# O venv da API vive no repositório principal, não na worktree: resolve-se pelo
# diretório git comum.
set -a
# shellcheck disable=SC1090
. "$ENVFILE"
set +a
MAIN_REPO="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir | xargs dirname)"
API_PYTHON="${API_PYTHON:-$MAIN_REPO/api/.venv/bin/python}"
[ -x "$API_PYTHON" ] || { echo "python da API ausente em $API_PYTHON" >&2; exit 1; }
"$API_PYTHON" frontend/tests/demo_review_credentials.py >/dev/null

echo "container: $CONTAINER  porta: $PORT  api: $API_PORT"
echo "variáveis: $ENVFILE (modo 600)"

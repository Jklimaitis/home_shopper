#!/usr/bin/env bash
# Sobe um PostgreSQL descartável com o schema do home_shopper, os seeds e os
# dados sintéticos da Tela 3 (`demo_store_detail.sql`), e deixa as variáveis de
# conexão num arquivo temporário do host para a API de prévia.
#
# Nunca toca o container canônico (`home_shopper-db`) nem o `.env` do repositório:
# o servidor é um container novo, com volume anônimo, e a senha é gerada a cada
# execução. Uso:
#   frontend/tests/demo_env.sh            # cria/recria o container
#   docker rm -f hs-fe005-demo            # limpar depois da evidência
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CONTAINER="${CONTAINER:-hs-fe005-demo}"
DB_USER="home_shopper"
DB_NAME="home_shopper"
ENVFILE="${ENVFILE:-/tmp/hs-fe005-demo.env}"
DB_PASSWORD="$(openssl rand -hex 16)"
APP_PASSWORD="$(openssl rand -hex 16)"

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
EOF

echo "container: $CONTAINER  porta: $PORT"
echo "variáveis: $ENVFILE (modo 600)"

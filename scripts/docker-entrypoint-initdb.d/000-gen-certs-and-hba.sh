#!/bin/bash
# 000-gen-certs-and-hba.sh
# Gera certificados TLS auto-assinados e configura pg_hba.conf para scram-sha-256.
# Executado pelo docker-entrypoint antes do PostgreSQL iniciar.

set -e

PGDATA="${PGDATA:-/var/lib/postgresql/data}"

# Gerar certificados TLS (auto-assinados, para desenvolvimento)
if [ ! -f "${PGDATA}/server.crt" ]; then
    echo "[entrypoint] Gerando certificados TLS..."
    openssl req -new -x509 -days 365 -nodes -text \
        -out "${PGDATA}/server.crt" \
        -keyout "${PGDATA}/server.key" \
        -subj "/CN=localhost" \
        -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
    chmod 600 "${PGDATA}/server.key"
    chown postgres:postgres "${PGDATA}/server.crt" "${PGDATA}/server.key"
    echo "[entrypoint] Certificados gerados."
fi

# Configurar PostgreSQL para usar TLS
cat >> "${PGDATA}/postgresql.conf" <<EOF
ssl = on
ssl_cert_file = 'server.crt'
ssl_key_file = 'server.key'
ssl_min_protocol_version = 'TLSv1.2'
EOF

# Configurar pg_hba.conf para exigir scram-sha-256 em conexões TCP
# e permitir trust apenas via socket local
cat > "${PGDATA}/pg_hba.conf" <<EOF
# TYPE  DATABASE        USER            ADDRESS                 METHOD
local   all             all                                     trust
hostssl all             all             127.0.0.1/32            scram-sha-256
hostssl all             all             ::1/128                 scram-sha-256
hostnossl all           all             0.0.0.0/0               reject
hostnossl all             all             ::/0                    reject
EOF

chown postgres:postgres "${PGDATA}/pg_hba.conf"

echo "[entrypoint] pg_hba.conf configurado para scram-sha-256 + TLS obrigatório."

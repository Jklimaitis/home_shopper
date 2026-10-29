#!/usr/bin/env bash
# Prova o status HTTP **exato** da Tela 3 (detalhe da loja).
#
# Com `HOME_SHOPPER_PROGRESSIVE_LOADING=0` a resposta é em bloco e o código do
# erro é o do erro (503/401/404/422). Em renderização progressiva o status já foi
# enviado quando o erro chega, e o estado vai no corpo — os dois modos são
# honestos, mas só o primeiro prova o código.
#
# Sobe três prévias locais para isso: uma com token válido, uma com token
# recusado (401) e uma apontando para uma porta sem API (503). Nada de produção.
#
# Uso:
#   HOME_SHOPPER_API_BASE_URL=http://127.0.0.1:8011 \
#   HOME_SHOPPER_API_TOKEN="$(cat /tmp/token)" \
#     frontend/tests/store_detail_http_status.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="$ROOT/frontend/.venv/bin/python"
API="${HOME_SHOPPER_API_BASE_URL:?defina HOME_SHOPPER_API_BASE_URL}"
TOKEN="${HOME_SHOPPER_API_TOKEN:?defina HOME_SHOPPER_API_TOKEN}"
OUT="${OUT:-$ROOT/frontend/evidence/store-detail-http-status.txt}"
STORE="aaaaaaaa-0000-4000-8000-00000000000a"
MISSING="eeeeeeee-0000-4000-8000-0000000000ff"
DAIRY="9f1c0000-0000-4000-8000-000000000001"
PIDS=()

cleanup() {
  for pid in "${PIDS[@]:-}"; do kill "$pid" >/dev/null 2>&1 || true; done
}
trap cleanup EXIT

serve() { # serve <porta> <token> <api> [extra env...]
  local port="$1" token="$2" api="$3"
  HOME_SHOPPER_PROGRESSIVE_LOADING=0 \
  HOME_SHOPPER_API_BASE_URL="$api" \
  HOME_SHOPPER_API_TOKEN="$token" \
  HOME_SHOPPER_API_TIMEOUT_SECONDS=3 \
    "$PY" "$ROOT/frontend/manage.py" runserver "127.0.0.1:$port" --noreload >/dev/null 2>&1 &
  PIDS+=("$!")
  for _ in $(seq 1 50); do
    curl -s -o /dev/null "http://127.0.0.1:$port/" && return 0
    sleep 0.2
  done
  echo "prévia na porta $port não subiu" >&2
  exit 1
}

code() { curl -s -o /dev/null -w '%{http_code}' "$1"; }
code_post() { curl -s -o /dev/null -X POST -w '%{http_code}' "$1"; }

serve 8771 "$TOKEN" "$API"
serve 8772 "token.recusado.invalido" "$API"
serve 8773 "$TOKEN" "http://127.0.0.1:9"

mkdir -p "$(dirname "$OUT")"
: > "$OUT"
fail=0
check() { # check <esperado> <rótulo> <url>
  local expected="$1" label="$2" url="$3" got
  got="$(code "$url")"
  if [ "$got" = "$expected" ]; then
    printf 'PASS  %s -> %s  (%s)\n' "$got" "$label" "$url" | tee -a "$OUT"
  else
    printf 'FAIL  esperado %s, obtido %s  %s  (%s)\n' "$expected" "$got" "$label" "$url" | tee -a "$OUT"
    fail=1
  fi
}

check 200 "lista de lojas"            "http://127.0.0.1:8771/stores/"
check 200 "detalhe da loja"           "http://127.0.0.1:8771/stores/$STORE/"
check 200 "segunda página"            "http://127.0.0.1:8771/stores/$STORE/?limit=10&offset=10"
check 200 "busca sem resultado"       "http://127.0.0.1:8771/stores/$STORE/?q=zzz"
# Defeito conhecido do G10 (card t_1ba11a95): category_id estoura 500 na API e a
# tela devolve 503 — indisponibilidade, nunca uma lista inventada.
check 503 "categoria (defeito G10)"   "http://127.0.0.1:8771/stores/$STORE/?category_id=$DAIRY"
check 404 "loja inexistente"          "http://127.0.0.1:8771/stores/$MISSING/"
check 404 "id que não é UUID"         "http://127.0.0.1:8771/stores/nao-e-uuid/"
check 422 "limit fora da faixa"       "http://127.0.0.1:8771/stores/$STORE/?limit=0"
check 422 "offset negativo"           "http://127.0.0.1:8771/stores/$STORE/?offset=-1"
check 422 "categoria inválida"        "http://127.0.0.1:8771/stores/$STORE/?category_id=nao-e-uuid"
check 401 "credencial recusada (detalhe)" "http://127.0.0.1:8772/stores/$STORE/"
# A lista de lojas lê `GET /stores`, que hoje NÃO exige bearer na API (card
# t_31ed8cc4). Por isso o 401 não acontece aqui — o que se prova é o 200, e o
# contrato precisa declarar isso em vez de prometer um estado que não existe.
check 200 "credencial recusada não afeta a lista (API aberta)" "http://127.0.0.1:8772/stores/"
check 503 "API indisponível"          "http://127.0.0.1:8773/stores/$STORE/"

post_code="$(code_post "http://127.0.0.1:8771/stores/$STORE/")"
if [ "$post_code" = "405" ]; then
  printf 'PASS  405 -> POST é recusado  (detalhe da loja)\n' | tee -a "$OUT"
else
  printf 'FAIL  esperado 405, obtido %s -> POST  (detalhe da loja)\n' "$post_code" | tee -a "$OUT"
  fail=1
fi

printf '\n%s\n' "$( [ "$fail" -eq 0 ] && echo 'TODOS OS STATUS CONFEREM' || echo 'HOUVE DIVERGÊNCIA' )" | tee -a "$OUT"
exit "$fail"

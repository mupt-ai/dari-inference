#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"
export REPO_ROOT

PROJECT_SUFFIX="$(date +%Y%m%d%H%M%S)-$$"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-dari_e2e_${PROJECT_SUFFIX}}"
export DARI_API_KEY="${DARI_API_KEY:-dari_e2e_key_${PROJECT_SUFFIX}}"
export DARI_DISABLE_UPDATE_CHECK=1

E2E_TMPDIR="${E2E_TMPDIR:-$(mktemp -d "${TMPDIR:-/tmp}/dari-e2e.XXXXXX")}"
export E2E_TMPDIR
export E2E_TEST_LIST="${E2E_TEST_LIST:-$REPO_ROOT/e2e/tests.txt}"
export DARI_CONFIG_DIR="$E2E_TMPDIR/dari-config"
mkdir -p "$DARI_CONFIG_DIR" "$E2E_TMPDIR/bin"

COMPOSE_CMD=(docker compose -f compose.yml -f e2e/compose.e2e.yml)
export E2E_COMPOSE_PROJECT_NAME="$COMPOSE_PROJECT_NAME"

cleanup() {
  local status=$?
  if (( status != 0 )); then
    echo
    echo "e2e failed; dumping compose state and service logs" >&2
    "${COMPOSE_CMD[@]}" ps >&2 || true
    "${COMPOSE_CMD[@]}" logs --no-color api session-worker webhook-receiver db-migrate temporal postgres >&2 || true
  fi

  "${COMPOSE_CMD[@]}" down -v --remove-orphans >/dev/null 2>&1 || true

  if [[ "${E2E_KEEP_TMP:-0}" != "1" ]]; then
    rm -rf "$E2E_TMPDIR"
  else
    echo "kept e2e temp dir: $E2E_TMPDIR" >&2
  fi

  exit "$status"
}
trap cleanup EXIT

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "missing required command: $1" >&2
    exit 127
  fi
}

ensure_typescript_bundle_runtime() {
  if command -v tsx >/dev/null 2>&1; then
    return
  fi

  if command -v node >/dev/null 2>&1 && node --experimental-strip-types -e "" >/dev/null 2>&1; then
    return
  fi

  require_command node
  require_command npm

  echo "installing pinned tsx for TypeScript bundle validation"
  npm install --prefix "$E2E_TMPDIR/node-tools" --no-fund --no-audit tsx@4.20.6 >/dev/null
  export PATH="$E2E_TMPDIR/node-tools/node_modules/.bin:$PATH"
}

wait_for_http() {
  local url="$1"
  local label="$2"
  local timeout_seconds="${3:-120}"
  local deadline=$((SECONDS + timeout_seconds))

  until curl --max-time 2 -fsS "$url" >/dev/null 2>&1; do
    if (( SECONDS >= deadline )); then
      echo "timed out waiting for $label at $url" >&2
      exit 1
    fi
    sleep 2
  done
}

compose_port() {
  local service="$1"
  local port="$2"
  local address
  address="$("${COMPOSE_CMD[@]}" port "$service" "$port")"
  echo "${address##*:}"
}

require_command docker
require_command curl
require_command go
ensure_typescript_bundle_runtime

echo "building Dari CLI for e2e"
(cd dari-cli && go build -o "$E2E_TMPDIR/bin/dari" ./cmd/dari)
export DARI_CLI_BIN="$E2E_TMPDIR/bin/dari"

echo "starting e2e compose project $COMPOSE_PROJECT_NAME"
"${COMPOSE_CMD[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
"${COMPOSE_CMD[@]}" up -d --build postgres temporal db-migrate api session-worker webhook-receiver

api_port="$(compose_port api 8080)"
worker_port="$(compose_port session-worker 8080)"
webhook_port="$(compose_port webhook-receiver 8090)"

export DARI_API_URL="http://127.0.0.1:${api_port}"
export E2E_WORKER_HEALTH_URL="http://127.0.0.1:${worker_port}/healthz"
export E2E_WEBHOOK_RECEIVER_URL="http://127.0.0.1:${webhook_port}"

echo "waiting for API on $DARI_API_URL"
wait_for_http "$DARI_API_URL/healthz" "api" 180
wait_for_http "$E2E_WORKER_HEALTH_URL" "session worker" 180
wait_for_http "$E2E_WEBHOOK_RECEIVER_URL/healthz" "webhook receiver" 120

echo "running e2e tests"
(cd e2e && go test -timeout "${E2E_GO_TEST_TIMEOUT:-60m}" -count=1 -v ./cmd/e2e)

echo "e2e tests passed"

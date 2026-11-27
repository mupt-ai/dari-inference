#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

PROJECT_SUFFIX="$(date +%Y%m%d%H%M%S)-$$"
export COMPOSE_PROJECT_NAME="${BROWSER_TEST_COMPOSE_PROJECT_NAME:-dari_browser_${PROJECT_SUFFIX}}"
export BROWSER_TEST_INTERNAL_TOKEN="${BROWSER_TEST_INTERNAL_TOKEN:-browser-test-internal-token}"
export BUILDKIT_PROGRESS="${BUILDKIT_PROGRESS:-plain}"
export COMPOSE_PROGRESS="${COMPOSE_PROGRESS:-plain}"

BROWSER_TEST_TMPDIR="$(mktemp -d "${TMPDIR:-/tmp}/dari-browser.XXXXXX")"
AUTH_READY_FILE="$BROWSER_TEST_TMPDIR/auth-port"
AUTH_LOG_FILE="$BROWSER_TEST_TMPDIR/auth.log"
export BROWSER_TEST_AUTH_READY_FILE="$AUTH_READY_FILE"
export BROWSER_TEST_AUTH_PUBLIC_HOST="host.docker.internal"

# Exported so the tests' own `docker compose exec` reaches this stack.
export COMPOSE_FILE="$REPO_ROOT/compose.yml:$REPO_ROOT/dari-frontend/browser-tests/compose.browser.yml"
COMPOSE_CMD=(docker compose)
auth_pid=""

cleanup() {
  local status=$?
  if (( status != 0 )); then
    echo
    echo "browser tests failed; dumping stack state and logs" >&2
    "${COMPOSE_CMD[@]}" ps >&2 || true
    "${COMPOSE_CMD[@]}" logs --no-color api db-migrate postgres web routing console >&2 || true
    if [[ -f "$AUTH_LOG_FILE" ]]; then
      echo "test auth server log:" >&2
      sed -n '1,240p' "$AUTH_LOG_FILE" >&2
    fi
  fi

  "${COMPOSE_CMD[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
  if [[ -n "$auth_pid" ]]; then
    kill "$auth_pid" >/dev/null 2>&1 || true
    wait "$auth_pid" >/dev/null 2>&1 || true
  fi
  rm -rf "$BROWSER_TEST_TMPDIR"
  exit "$status"
}
trap cleanup EXIT

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "missing required command: $1" >&2
    exit 127
  fi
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

require_command bun
require_command curl
require_command docker
require_command node

node dari-frontend/browser-tests/test-auth-server.mjs >"$AUTH_LOG_FILE" 2>&1 &
auth_pid=$!
for _ in {1..100}; do
  [[ -s "$AUTH_READY_FILE" ]] && break
  if ! kill -0 "$auth_pid" >/dev/null 2>&1; then
    echo "browser test auth server exited before becoming ready" >&2
    sed -n '1,240p' "$AUTH_LOG_FILE" >&2
    exit 1
  fi
  sleep 0.1
done
if [[ ! -s "$AUTH_READY_FILE" ]]; then
  echo "timed out waiting for browser test auth server" >&2
  exit 1
fi

auth_port="$(tr -d '[:space:]' <"$AUTH_READY_FILE")"
export BROWSER_TEST_SUPABASE_URL="http://host.docker.internal:${auth_port}"
export BROWSER_TEST_AUTH_URL="http://127.0.0.1:${auth_port}"

echo "starting isolated browser test stack $COMPOSE_PROJECT_NAME"
"${COMPOSE_CMD[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
# Routing makes Dari Link apps for the API, as in production.
"${COMPOSE_CMD[@]}" up -d --build postgres db-migrate api web routing console

api_port="$(compose_port api 8080)"
web_port="$(compose_port web 5173)"
routing_port="$(compose_port routing 8080)"
console_port="$(compose_port console 5174)"
export BROWSER_TEST_API_URL="http://127.0.0.1:${api_port}"
export BROWSER_TEST_BASE_URL="http://127.0.0.1:${web_port}"
export BROWSER_TEST_CONSOLE_URL="http://127.0.0.1:${console_port}"

wait_for_http "$BROWSER_TEST_AUTH_URL/health" "test auth server" 30
wait_for_http "$BROWSER_TEST_API_URL/healthz" "API" 180
wait_for_http "http://127.0.0.1:${routing_port}/healthz" "routing" 180
wait_for_http "$BROWSER_TEST_BASE_URL" "web app" 180
wait_for_http "$BROWSER_TEST_CONSOLE_URL" "console" 180

echo "running Playwright browser smoke tests"
(cd dari-frontend && bun run test:browser:playwright -- "$@")

echo "browser smoke tests passed"

#!/usr/bin/env bash

set -euo pipefail

usage() {
  cat >&2 <<'EOF'
Usage: bash scripts/cloud_psql_readonly.sh ENVIRONMENT [PSQL_ARGUMENT...]

Open a read-only diagnostics session against a deployed Dari database.

ENVIRONMENT:
  dev
  prod
EOF
}

if [[ "$#" -eq 0 ]]; then
  usage
  exit 2
fi
if [[ "$1" == "-h" || "$1" == "--help" ]]; then
  usage
  exit 0
fi

readonly ENVIRONMENT="$1"
shift

case "${ENVIRONMENT}" in
  dev)
    readonly PROJECT_ID="dari-agent-host-dev"
    ;;
  prod)
    readonly PROJECT_ID="dari-agent-host-prod"
    ;;
  *)
    usage
    exit 2
    ;;
esac

readonly BASTION_NAME="agent-host-db-bastion"
readonly BASTION_ZONE="us-central1-a"
readonly SQL_INSTANCE="agent-host-postgres"
readonly DATABASE_NAME="agent_host"
readonly LOCAL_PORT="${DARI_DB_LOCAL_PORT:-55432}"

for command in awk gcloud nc psql; do
  if ! command -v "${command}" >/dev/null 2>&1; then
    echo "${command} is required." >&2
    exit 1
  fi
done

if ! [[ "${LOCAL_PORT}" =~ ^[0-9]+$ ]] || ((LOCAL_PORT < 1024 || LOCAL_PORT > 65535)); then
  echo "DARI_DB_LOCAL_PORT must be an integer between 1024 and 65535." >&2
  exit 1
fi

active_account="$({
  gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null
} | head -n 1)"
if [[ -z "${active_account}" ]]; then
  echo "No active gcloud account. Run: gcloud auth login" >&2
  exit 1
fi
if [[ "${active_account}" != *@mupt.ai ]]; then
  echo "The active gcloud account must be an approved @mupt.ai database reader; found ${active_account}." >&2
  exit 1
fi

if nc -z 127.0.0.1 "${LOCAL_PORT}" >/dev/null 2>&1; then
  echo "Local port ${LOCAL_PORT} is already in use. Set DARI_DB_LOCAL_PORT to another port." >&2
  exit 1
fi

database_private_ip="$({
  gcloud sql instances describe "${SQL_INSTANCE}" \
    --account="${active_account}" \
    --project="${PROJECT_ID}" \
    --format='csv[no-heading](ipAddresses[].type,ipAddresses[].ipAddress)'
} | awk -F, '$1 == "PRIVATE" { print $2; exit }')"
if [[ -z "${database_private_ip}" ]]; then
  echo "Cloud SQL did not return a private IP for ${SQL_INSTANCE}." >&2
  exit 1
fi

tunnel_log="$(mktemp -t "dari-${ENVIRONMENT}-db-tunnel.XXXXXX")"
tunnel_pid=""
cleanup() {
  unset PGPASSWORD
  if [[ -n "${tunnel_pid}" ]] && kill -0 "${tunnel_pid}" 2>/dev/null; then
    kill "${tunnel_pid}" 2>/dev/null || true
    wait "${tunnel_pid}" 2>/dev/null || true
  fi
  rm -f "${tunnel_log}"
}
trap cleanup EXIT

gcloud compute ssh "${BASTION_NAME}" \
  --account="${active_account}" \
  --project="${PROJECT_ID}" \
  --ssh-key-expire-after=1h \
  --zone="${BASTION_ZONE}" \
  --tunnel-through-iap \
  --quiet \
  -- \
  -N \
  -T \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveCountMax=3 \
  -o ServerAliveInterval=30 \
  -L "127.0.0.1:${LOCAL_PORT}:${database_private_ip}:5432" \
  >"${tunnel_log}" 2>&1 &
tunnel_pid=$!

tunnel_ready=false
for ((attempt = 0; attempt < 40; attempt++)); do
  if ! kill -0 "${tunnel_pid}" 2>/dev/null; then
    echo "The IAP tunnel exited before it became ready:" >&2
    cat "${tunnel_log}" >&2
    exit 1
  fi
  if nc -z 127.0.0.1 "${LOCAL_PORT}" >/dev/null 2>&1; then
    tunnel_ready=true
    break
  fi
  sleep 0.25
done
if [[ "${tunnel_ready}" != true ]]; then
  echo "Timed out waiting for the IAP tunnel on local port ${LOCAL_PORT}." >&2
  cat "${tunnel_log}" >&2
  exit 1
fi

export PGAPPNAME="dari-${ENVIRONMENT}-human-diagnostics"
export PGCONNECT_TIMEOUT="10"
export PGDATABASE="${DATABASE_NAME}"
export PGHOST="127.0.0.1"
export PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=30s -c idle_in_transaction_session_timeout=60s -c search_path=diagnostics,public"
export PGPASSWORD="$({
  gcloud sql generate-login-token \
    --account="${active_account}" \
    --project="${PROJECT_ID}"
})"
export PGPORT="${LOCAL_PORT}"
export PGSSLMODE="require"
export PGUSER="${active_account}"
export PSQL_HISTORY="/dev/null"

echo "Opening read-only ${ENVIRONMENT} ${DATABASE_NAME} diagnostics as ${active_account}." >&2
psql --no-psqlrc --set=ON_ERROR_STOP=on "$@"

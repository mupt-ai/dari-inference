#!/usr/bin/env bash

set -euo pipefail

readonly SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly PSQL_WRAPPER="${SCRIPT_DIR}/cloud_psql_readonly.sh"

usage() {
  cat >&2 <<'EOF'
Usage: bash scripts/cloud_routing_blob_readonly.sh ENVIRONMENT ROUTING_REQUEST_ID BLOB

Stream one retained routing blob from a deployed Dari environment to stdout.

ENVIRONMENT:
  dev
  prod

BLOB:
  --request          Retained canonical request
  --response         Client-facing response
  --selector-prompt  Selector prompt
  --selector-output  Selector output
EOF
}

if [[ "$#" -ne 3 ]]; then
  usage
  exit 2
fi

readonly ENVIRONMENT="$1"
readonly routing_request_id="$2"
readonly blob_option="$3"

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

readonly ROUTING_LOGS_BUCKET="${PROJECT_ID}-dari-routing-logs"

if ! [[ "${routing_request_id}" =~ ^rreq_[0-9a-f]{32}$ ]]; then
  echo "ROUTING_REQUEST_ID must have the form rreq_ followed by 32 lowercase hexadecimal characters." >&2
  exit 2
fi

case "${blob_option}" in
  --request)
    readonly blob_label="request"
    readonly blob_object_kind="client_request"
    readonly blob_key_column="request_blob_key"
    readonly blob_format_expression="request_blob_format"
    ;;
  --response)
    readonly blob_label="response"
    readonly blob_object_kind="client_response"
    readonly blob_key_column="response_blob_key"
    readonly blob_format_expression="NULL::text"
    ;;
  --selector-prompt)
    readonly blob_label="selector prompt"
    readonly blob_object_kind="selector_prompt"
    readonly blob_key_column="selector_prompt_blob_key"
    readonly blob_format_expression="NULL::text"
    ;;
  --selector-output)
    readonly blob_label="selector output"
    readonly blob_object_kind="selector_output"
    readonly blob_key_column="selector_output_blob_key"
    readonly blob_format_expression="NULL::text"
    ;;
  *)
    usage
    exit 2
    ;;
esac

for command in gcloud jq; do
  if ! command -v "${command}" >/dev/null 2>&1; then
    echo "${command} is required." >&2
    exit 1
  fi
done
if [[ ! -x "${PSQL_WRAPPER}" ]]; then
  echo "${PSQL_WRAPPER} must exist and be executable." >&2
  exit 1
fi

metadata_json="$(
  "${PSQL_WRAPPER}" "${ENVIRONMENT}" \
    --no-align \
    --tuples-only \
    --quiet \
    --set="routing_request_id=${routing_request_id}" <<SQL
SELECT json_build_object(
  'zdr', zdr,
  'blob_bucket', blob_bucket,
  'blob_key', ${blob_key_column},
  'blob_format', ${blob_format_expression},
  'source_protocol', source_protocol
)::text
FROM routing_requests
WHERE id = :'routing_request_id'
LIMIT 1;
SQL
)"

if [[ -z "${metadata_json}" ]]; then
  echo "Routing request ${routing_request_id} was not found." >&2
  exit 1
fi
if ! jq -e 'type == "object"' >/dev/null 2>&1 <<<"${metadata_json}"; then
  echo "The diagnostics query returned invalid routing blob metadata." >&2
  exit 1
fi

zdr="$(jq -r '.zdr' <<<"${metadata_json}")"
if [[ "${zdr}" == "true" ]]; then
  echo "Routing request ${routing_request_id} used Zero Data Retention and has no retained blobs." >&2
  exit 1
fi
if [[ "${zdr}" != "false" ]]; then
  echo "Routing request ${routing_request_id} has invalid retention metadata." >&2
  exit 1
fi

blob_bucket="$(jq -r '.blob_bucket // ""' <<<"${metadata_json}")"
blob_key="$(jq -r '.blob_key // ""' <<<"${metadata_json}")"
blob_format="$(jq -r '.blob_format // ""' <<<"${metadata_json}")"
source_protocol="$(jq -r '.source_protocol // "unknown"' <<<"${metadata_json}")"

if [[ -z "${blob_key}" ]]; then
  echo "Routing request ${routing_request_id} has no retained ${blob_label} blob." >&2
  exit 1
fi
if [[ "${blob_bucket}" != "${ROUTING_LOGS_BUCKET}" ]]; then
  echo "Routing request ${routing_request_id} does not reference the expected ${ENVIRONMENT} routing-log bucket." >&2
  exit 1
fi
readonly blob_key_pattern="^routing/[[:alnum:]_.-]+/${routing_request_id}/${blob_object_kind}\\.json$"
if ! [[ "${blob_key}" =~ ${blob_key_pattern} ]]; then
  echo "Routing request ${routing_request_id} has an invalid ${blob_label} object key." >&2
  exit 1
fi

if [[ -n "${blob_format}" ]]; then
  echo "Streaming ${ENVIRONMENT} ${blob_label} for ${routing_request_id} (${source_protocol}, ${blob_format})." >&2
else
  echo "Streaming ${ENVIRONMENT} ${blob_label} for ${routing_request_id} (${source_protocol})." >&2
fi

exec gcloud storage cat "gs://${blob_bucket}/${blob_key}"

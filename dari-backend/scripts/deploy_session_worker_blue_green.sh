#!/usr/bin/env bash

set -euo pipefail

session_worker_image="${1:-}"
if [ -z "${session_worker_image}" ]; then
  echo "usage: $0 <session-worker-image>" >&2
  exit 2
fi

: "${CLOUD_RUN_SESSION_WORKER_POOL_NAME:?}"
: "${GCP_REGION:?}"
: "${GCP_PROJECT_ID:?}"

if ! command -v jq >/dev/null 2>&1; then
  echo "jq is required to parse Cloud Run worker-pool state." >&2
  exit 1
fi

describe_worker_pool() {
  gcloud beta run worker-pools describe "${CLOUD_RUN_SESSION_WORKER_POOL_NAME}" \
    --region "${GCP_REGION}" \
    --project "${GCP_PROJECT_ID}" \
    "$@"
}

update_worker_pool() {
  gcloud beta run worker-pools update "${CLOUD_RUN_SESSION_WORKER_POOL_NAME}" \
    --region "${GCP_REGION}" \
    --project "${GCP_PROJECT_ID}" \
    --quiet \
    "$@"
}

update_instance_split() {
  gcloud beta run worker-pools update-instance-split "${CLOUD_RUN_SESSION_WORKER_POOL_NAME}" \
    --region "${GCP_REGION}" \
    --project "${GCP_PROJECT_ID}" \
    --quiet \
    "$@"
}

worker_pool_json="$(describe_worker_pool --format=json)"

current_instances="$(jq -r '
  .scaling.manualInstanceCount
  // .spec.scaling.manualInstanceCount
  // .metadata.annotations["run.googleapis.com/manualInstanceCount"]
  // empty
' <<<"${worker_pool_json}")"
if ! [[ "${current_instances}" =~ ^[1-9][0-9]*$ ]]; then
  echo "Expected ${CLOUD_RUN_SESSION_WORKER_POOL_NAME} to have a positive manual instance count; got ${current_instances:-unset}." >&2
  exit 1
fi

current_revision="$(jq -r '
  .status.instanceSplits[0].revisionName
  // .status.instanceSplitStatuses[0].revision
  // .instanceSplitStatuses[0].revision
  // .status.latestReadyRevisionName
  // .status.latestReadyRevision
  // .latestReadyRevision
  // .latestReadyRevisionName
  // empty
' <<<"${worker_pool_json}")"
if [ -z "${current_revision}" ]; then
  echo "Could not determine current serving revision for ${CLOUD_RUN_SESSION_WORKER_POOL_NAME}." >&2
  exit 1
fi

rollout_instances=$((current_instances + 1))
canary_percent=$(((100 + rollout_instances - 1) / rollout_instances))

restore_worker_pool_on_error() {
  echo "Session worker rollout failed; restoring ${CLOUD_RUN_SESSION_WORKER_POOL_NAME} to ${current_revision} at ${current_instances} instances." >&2
  update_instance_split --to-revisions "${current_revision}=100" || true
  update_worker_pool --instances "${current_instances}" || true
}

restore_instance_count_after_promotion() {
  local attempt

  for attempt in 1 2 3; do
    if update_worker_pool --instances "${current_instances}"; then
      return 0
    fi
    if [ "${attempt}" -lt 3 ]; then
      sleep $((attempt * 10))
    fi
  done

  return 1
}
trap restore_worker_pool_on_error ERR

echo "Creating a new session worker revision without moving instances to it yet."
update_worker_pool \
  --image "${session_worker_image}" \
  --no-promote

echo "Temporarily scaling ${CLOUD_RUN_SESSION_WORKER_POOL_NAME} from ${current_instances} to ${rollout_instances} instances."
update_worker_pool --instances "${rollout_instances}"

echo "Assigning ${canary_percent}% of worker instances to the new revision while old workers keep polling."
update_instance_split --to-revisions "LATEST=${canary_percent}"

echo "Waiting for the new worker revision to start polling."
sleep 30

echo "Promoting the new session worker revision to 100% of instances."
update_instance_split --to-latest
trap - ERR

echo "Restoring ${CLOUD_RUN_SESSION_WORKER_POOL_NAME} to ${current_instances} instances."
if ! restore_instance_count_after_promotion; then
  echo "::warning title=Session worker instance restore failed::${CLOUD_RUN_SESSION_WORKER_POOL_NAME} is serving the new revision, but its instance count may still be ${rollout_instances}; restore it to ${current_instances} manually."
fi

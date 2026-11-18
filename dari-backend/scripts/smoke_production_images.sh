#!/usr/bin/env bash

set -euo pipefail

API_IMAGE="dari-api-smoke:${GITHUB_SHA:-local}"
ROUTING_IMAGE="dari-routing-smoke:${GITHUB_SHA:-local}"
API_CONTAINER="dari-api-smoke-${RANDOM}"
ROUTING_CONTAINER="dari-routing-smoke-${RANDOM}"
POSTGRES_CONTAINER="dari-postgres-smoke-${RANDOM}"
NETWORK="dari-production-smoke-${RANDOM}"

cleanup() {
  docker rm -f \
    "${API_CONTAINER}" \
    "${ROUTING_CONTAINER}" \
    "${POSTGRES_CONTAINER}" >/dev/null 2>&1 || true
  docker network rm "${NETWORK}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

wait_for_health() {
  local container="$1"
  local port="$2"
  local url="http://127.0.0.1:${port}/healthz"

  for _ in $(seq 1 30); do
    if curl --silent --show-error --fail "${url}" >/dev/null; then
      return 0
    fi
    if [ "$(docker inspect --format '{{.State.Running}}' "${container}")" != "true" ]; then
      echo "${container} exited before becoming healthy." >&2
      docker logs "${container}" >&2
      return 1
    fi
    sleep 1
  done

  echo "${container} did not become healthy at ${url}." >&2
  docker logs "${container}" >&2
  return 1
}

echo "Building production API image..."
docker build \
  -f dari-backend/services/api/Dockerfile \
  -t "${API_IMAGE}" \
  dari-backend

docker network create "${NETWORK}" >/dev/null
docker run --detach \
  --name "${POSTGRES_CONTAINER}" \
  --network "${NETWORK}" \
  --env POSTGRES_DB=agent_host \
  --env POSTGRES_USER=agent_host_app \
  --env POSTGRES_PASSWORD=agent_host_dev \
  postgres:16 >/dev/null
# Probe over TCP. The image's init phase runs a temporary server on the Unix
# socket only, so a socket probe can report ready and then find it shut down.
for _ in $(seq 1 30); do
  if docker exec "${POSTGRES_CONTAINER}" pg_isready \
    -h 127.0.0.1 \
    -U agent_host_app \
    -d agent_host >/dev/null; then
    break
  fi
  sleep 1
done
if ! docker exec "${POSTGRES_CONTAINER}" pg_isready \
  -h 127.0.0.1 \
  -U agent_host_app \
  -d agent_host >/dev/null; then
  echo "Postgres did not become ready." >&2
  docker logs "${POSTGRES_CONTAINER}" >&2
  exit 1
fi

echo "Booting production API image..."
docker run --detach \
  --name "${API_CONTAINER}" \
  --network "${NETWORK}" \
  --publish 127.0.0.1::8080 \
  --env DATABASE_HOST="${POSTGRES_CONTAINER}" \
  --env DATABASE_PORT=5432 \
  --env DATABASE_NAME=agent_host \
  --env DATABASE_USER=agent_host_app \
  --env DATABASE_PASSWORD=agent_host_dev \
  --env OBJECT_STORE_BACKEND=memory \
  --env CREDENTIALS_CIPHER_BACKEND=insecure \
  --env DARI_ENV=local \
  "${API_IMAGE}" >/dev/null
API_PORT="$(docker port "${API_CONTAINER}" 8080/tcp | awk -F: 'NR == 1 { print $NF }')"
wait_for_health "${API_CONTAINER}" "${API_PORT}"

echo "Building production routing image..."
docker build \
  -f dari-routing-backend/Dockerfile \
  -t "${ROUTING_IMAGE}" \
  .

echo "Booting production routing image..."
docker run --detach \
  --name "${ROUTING_CONTAINER}" \
  --publish 127.0.0.1::8080 \
  --env DARI_ROUTING_SELECTOR_API_KEY=smoke-test \
  --env DARI_ROUTING_GRPO_POLICY_ENDPOINT=https://example.invalid \
  --env DARI_ROUTING_GRPO_POLICY_TOKEN=smoke-test \
  --env DARI_ROUTING_GRPO_POLICY_MODEL=smoke-test \
  --env DARI_ROUTING_JEV_API_KEY=smoke-test \
  --env DARI_ACTIVITY_DATABASE_URL=postgres://smoke@127.0.0.1:1/smoke \
  "${ROUTING_IMAGE}" >/dev/null
ROUTING_PORT="$(docker port "${ROUTING_CONTAINER}" 8080/tcp | awk -F: 'NR == 1 { print $NF }')"
wait_for_health "${ROUTING_CONTAINER}" "${ROUTING_PORT}"

echo "Production API and routing images passed startup smoke tests."

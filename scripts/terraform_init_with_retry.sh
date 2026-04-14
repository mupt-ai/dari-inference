#!/usr/bin/env bash

set -euo pipefail

max_attempts="${TERRAFORM_INIT_MAX_ATTEMPTS:-5}"
backoff_seconds="${TERRAFORM_INIT_INITIAL_BACKOFF_SECONDS:-5}"

if ! [[ "${max_attempts}" =~ ^[1-9][0-9]*$ ]]; then
  echo "TERRAFORM_INIT_MAX_ATTEMPTS must be a positive integer." >&2
  exit 2
fi

if ! [[ "${backoff_seconds}" =~ ^[1-9][0-9]*$ ]]; then
  echo "TERRAFORM_INIT_INITIAL_BACKOFF_SECONDS must be a positive integer." >&2
  exit 2
fi

attempt=1
while true; do
  echo "Running terraform init (attempt ${attempt}/${max_attempts})..."
  if terraform init "$@"; then
    exit 0
  else
    exit_code=$?
  fi
  if [ "${attempt}" -ge "${max_attempts}" ]; then
    echo "terraform init failed after ${attempt} attempts." >&2
    exit "${exit_code}"
  fi

  echo "terraform init failed on attempt ${attempt}/${max_attempts}; retrying in ${backoff_seconds}s..." >&2
  sleep "${backoff_seconds}"
  attempt=$((attempt + 1))
  backoff_seconds=$((backoff_seconds * 2))
done

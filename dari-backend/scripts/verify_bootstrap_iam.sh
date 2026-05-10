#!/usr/bin/env bash

set -euo pipefail

if [[ -z "${GCP_PROJECT_ID:-}" ]]; then
  echo "GCP_PROJECT_ID is required" >&2
  exit 1
fi

if [[ -z "${TERRAFORM_DEPLOYER_SERVICE_ACCOUNT:-}" ]]; then
  echo "TERRAFORM_DEPLOYER_SERVICE_ACCOUNT is required" >&2
  exit 1
fi

readonly MEMBER="serviceAccount:${TERRAFORM_DEPLOYER_SERVICE_ACCOUNT}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly ROLES_FILE="${REPO_ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}/terraform/modules/bootstrap/terraform_deployer_roles.txt"

if [[ ! -f "${ROLES_FILE}" ]]; then
  echo "Bootstrap roles file not found at ${ROLES_FILE}" >&2
  exit 1
fi

REQUIRED_ROLES=()
while IFS= read -r role; do
  [[ -z "${role}" || "${role}" =~ ^[[:space:]]*# ]] && continue
  REQUIRED_ROLES+=("${role}")
done < "${ROLES_FILE}"

current_roles="$(
  gcloud projects get-iam-policy "${GCP_PROJECT_ID}" \
    --flatten="bindings[].members" \
    --filter="bindings.members=${MEMBER}" \
    --format="value(bindings.role)" \
    | sort -u
)"

missing_roles=()
for role in "${REQUIRED_ROLES[@]}"; do
  if ! grep -qx "${role}" <<<"${current_roles}"; then
    missing_roles+=("${role}")
  fi
done

if [[ ${#missing_roles[@]} -eq 0 ]]; then
  exit 0
fi

missing_roles_csv="$(IFS=,; echo "${missing_roles[*]}")"
echo "::error title=Bootstrap apply required::${TERRAFORM_DEPLOYER_SERVICE_ACCOUNT} is missing bootstrap IAM roles: ${missing_roles_csv}. Apply terraform/bootstrap/${TARGET_ENVIRONMENT} before rerunning this workflow."
exit 1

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
readonly REQUIRED_ROLES=(
  "roles/artifactregistry.admin"
  "roles/cloudkms.admin"
  "roles/cloudsql.admin"
  "roles/compute.loadBalancerAdmin"
  "roles/compute.networkAdmin"
  "roles/iam.serviceAccountAdmin"
  "roles/iam.serviceAccountKeyAdmin"
  "roles/iam.serviceAccountUser"
  "roles/resourcemanager.projectIamAdmin"
  "roles/run.admin"
  "roles/secretmanager.admin"
  "roles/serviceusage.serviceUsageAdmin"
  "roles/storage.admin"
  "roles/vpcaccess.admin"
)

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

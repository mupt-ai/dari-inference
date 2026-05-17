#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
COVERAGE_FILE_PATH="${REPO_ROOT}/.coverage"
COVERAGE_RCFILE_PATH="${REPO_ROOT}/pyproject.toml"

cd "${REPO_ROOT}"

export COVERAGE_FILE="${COVERAGE_FILE_PATH}"
export COVERAGE_RCFILE="${COVERAGE_RCFILE_PATH}"

uv run --frozen coverage erase
uv run --frozen coverage run --parallel-mode --source=agent_host -m pytest tests

(
  cd services/api
  COVERAGE_FILE="${COVERAGE_FILE_PATH}" \
  COVERAGE_RCFILE="${COVERAGE_RCFILE_PATH}" \
    uv run --frozen coverage run --parallel-mode --source=app,agent_host -m pytest -q
)

(
  cd services/worker
  COVERAGE_FILE="${COVERAGE_FILE_PATH}" \
  COVERAGE_RCFILE="${COVERAGE_RCFILE_PATH}" \
    uv run --frozen coverage run --parallel-mode --source=app,agent_host -m pytest -q
)

uv run --frozen coverage combine

set +e
coverage_report="$(uv run --frozen coverage report 2>&1)"
coverage_status=$?
set -e

printf '%s\n' "${coverage_report}"

if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### Backend coverage"
    echo
    echo '```'
    printf '%s\n' "${coverage_report}"
    echo '```'
  } >> "${GITHUB_STEP_SUMMARY}"
fi

exit "${coverage_status}"

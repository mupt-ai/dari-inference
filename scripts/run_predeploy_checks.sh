#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${REPO_ROOT}"

uv sync --group dev --frozen
uv run pre-commit run --all-files --show-diff-on-failure
bash scripts/check_api_lint.sh
uv run pytest tests
bash scripts/run_db_migration_checks.sh

(
  cd services/cli
  uv sync --group dev --frozen
  uv run pytest tests -q
)

(
  cd services/api
  uv sync --group dev --frozen
  uv run pytest -q
)

(
  cd services/worker
  uv sync --group dev --frozen
  uv run pytest -q
)

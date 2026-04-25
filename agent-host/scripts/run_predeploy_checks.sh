#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
MONOREPO_ROOT="$(cd "${REPO_ROOT}/.." && pwd)"

cd "${REPO_ROOT}"

uv sync --group dev --frozen

# Run pre-commit from the monorepo root so the delegator config scopes hooks
# to agent-host/ files (otherwise unfiltered hooks walk dari-cli/, dari-dev-examples/).
# PATH puts agent-host's venv pre-commit first so the delegator's inner
# `pre-commit run --files ...` call resolves too.
(
  cd "${MONOREPO_ROOT}"
  PATH="${REPO_ROOT}/.venv/bin:$PATH" \
    pre-commit run --all-files --show-diff-on-failure
)

bash scripts/check_api_lint.sh
uv run pytest tests
bash scripts/run_db_migration_checks.sh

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

(
  cd services/pi-worker

  if [[ -z "${GITHUB_TOKEN:-}" ]]; then
    echo "GITHUB_TOKEN must be set to install @mupt-ai packages from GitHub Packages." >&2
    exit 1
  fi

  cleanup_npmrc() { rm -f .npmrc; }
  trap cleanup_npmrc EXIT

  printf '%s\n' \
    '@mupt-ai:registry=https://npm.pkg.github.com' \
    "//npm.pkg.github.com/:_authToken=${GITHUB_TOKEN}" \
    'always-auth=true' > .npmrc

  npm ci --no-fund --no-audit --loglevel=error
  npm test
)

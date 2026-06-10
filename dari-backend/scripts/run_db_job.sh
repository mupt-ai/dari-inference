#!/usr/bin/env bash

set -euo pipefail

cd /app

export PYTHONPATH="/app/libs/application/src:/app/libs/db/src:/app/libs/domain/src:/app/libs/contracts/src:/app/libs/observability/src:/app/libs/execution/src:${PYTHONPATH:-}"

case "${1:-}" in
  migrate)
    shift
    alembic -c libs/db/alembic.ini upgrade head "$@"
    ;;
  sync-public-benchmark-evals)
    shift
    python scripts/sync_public_benchmark_evals.py "$@"
    ;;
  *)
    echo "Usage: $0 {migrate|sync-public-benchmark-evals}" >&2
    exit 2
    ;;
esac

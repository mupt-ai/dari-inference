#!/usr/bin/env bash

set -euo pipefail

uv run ruff check services/api/app services/api/tests libs
uv run ruff check --config=services/worker/pyproject.toml services/worker/app services/worker/tests
uv run ruff format --check --config=services/worker/pyproject.toml services/worker/app services/worker/tests

#!/usr/bin/env bash

set -euo pipefail

uv run ruff check services/api/app services/api/tests libs

# Build from the repository root: docker build -f dari-benchmark-sync/Dockerfile .
# The sync reads the backend's shared libraries and config in place, so both
# trees are copied under the same parent and the path dependency resolves.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

WORKDIR /app

COPY dari-backend/pyproject.toml dari-backend/uv.lock dari-backend/README.md ./dari-backend/
COPY dari-backend/config ./dari-backend/config
COPY dari-backend/libs ./dari-backend/libs

COPY dari-benchmark-sync/pyproject.toml dari-benchmark-sync/uv.lock dari-benchmark-sync/README.md ./dari-benchmark-sync/
COPY dari-benchmark-sync/src ./dari-benchmark-sync/src

WORKDIR /app/dari-benchmark-sync
RUN uv sync --frozen --no-dev

ENV PATH="/app/dari-benchmark-sync/.venv/bin:${PATH}"

CMD ["python", "-m", "dari_benchmark_sync"]

# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ENV GIT_SHA=$GIT_SHA \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/api

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY config ./config
COPY libs ./libs
COPY services/api/pyproject.toml ./services/api/pyproject.toml
COPY services/api/uv.lock ./services/api/uv.lock

WORKDIR /app/services/api

# Compile bytecode at build time: without it every new instance recompiles the
# whole dependency tree from source before it can serve, a cold start of 10-25 s.
RUN uv sync --frozen --no-dev --compile-bytecode

COPY services/api/app ./app
RUN /app/services/api/.venv/bin/python -m compileall -q /app/services/api/app /app/libs

RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["/app/services/api/.venv/bin/python", "-m", "app"]

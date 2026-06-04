# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ARG PI_AI_NPM_VERSION=0.74.0
ENV GIT_SHA=$GIT_SHA \
    DARI_PI_AI_IMPORT=/opt/dari-pi-sdk/node_modules/@earendil-works/pi-ai \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/dari-routing

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates nodejs npm \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY dari-backend/pyproject.toml dari-backend/uv.lock dari-backend/README.md ./dari-backend/
COPY dari-backend/libs ./dari-backend/libs
COPY dari-routing/pyproject.toml dari-routing/uv.lock ./dari-routing/

WORKDIR /app/dari-routing

RUN uv sync --frozen --no-dev

RUN set -eu; \
    mkdir -p /opt/dari-pi-sdk; \
    npm install --prefix /opt/dari-pi-sdk --omit=dev "@earendil-works/pi-ai@${PI_AI_NPM_VERSION}"

COPY dari-routing/app ./app

RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

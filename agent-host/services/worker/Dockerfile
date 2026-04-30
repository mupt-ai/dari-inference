# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ARG MUPT_PI_NPM_VERSION="0.70.8"
ARG PI_AI_NPM_VERSION="0.70.6"
ENV GIT_SHA=$GIT_SHA \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/worker \
    PI_SDK_IMPORT=/opt/dari-pi-sdk/node_modules/@mupt-ai/pi-coding-agent \
    DARI_PI_AI_IMPORT=/opt/dari-pi-sdk/node_modules/@mariozechner/pi-ai

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates nodejs npm \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY libs ./libs
COPY services/worker/pyproject.toml ./services/worker/pyproject.toml
COPY services/worker/uv.lock ./services/worker/uv.lock

WORKDIR /app/services/worker

RUN uv sync --frozen --no-dev

RUN --mount=type=secret,id=github_token \
    set -eu; \
    token="$(cat /run/secrets/github_token)"; \
    printf '@mupt-ai:registry=https://npm.pkg.github.com\n//npm.pkg.github.com/:_authToken=%s\n' "$token" > /tmp/.npmrc; \
    mkdir -p /opt/dari-pi-sdk; \
    cd /opt/dari-pi-sdk; \
    npm init -y >/dev/null; \
    NPM_CONFIG_USERCONFIG=/tmp/.npmrc npm install --ignore-scripts --no-fund --no-audit --loglevel=error --no-save \
        "@mariozechner/pi-ai@${PI_AI_NPM_VERSION}" \
        "@mupt-ai/pi-agent-core@${MUPT_PI_NPM_VERSION}" \
        "@mupt-ai/pi-coding-agent@${MUPT_PI_NPM_VERSION}"; \
    rm -f /tmp/.npmrc

COPY services/worker/app ./app
RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

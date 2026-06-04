# syntax=docker/dockerfile:1.7

FROM node:22.19.0-slim AS node-runtime

FROM python:3.12-slim

ARG GIT_SHA=""
ARG PI_AI_PACKAGE="@mupt-ai/pi-ai"
ARG PI_AI_NPM_VERSION="0.78.0-mupt.1"
ENV GIT_SHA=$GIT_SHA \
    DARI_PI_AI_IMPORT=/opt/dari-pi-sdk/node_modules/${PI_AI_PACKAGE}/dist/index.js \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/dari-routing

WORKDIR /app

COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules /usr/local/lib/node_modules

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY dari-backend/pyproject.toml dari-backend/uv.lock dari-backend/README.md ./dari-backend/
COPY dari-backend/libs ./dari-backend/libs
COPY dari-routing/pyproject.toml dari-routing/uv.lock ./dari-routing/

WORKDIR /app/dari-routing

RUN uv sync --frozen --no-dev

RUN set -eu; \
    mkdir -p /opt/dari-pi-sdk; \
    cd /opt/dari-pi-sdk; \
    npm init -y >/dev/null; \
    npm install --ignore-scripts --omit=dev --no-fund --no-audit --loglevel=error --no-save \
        "${PI_AI_PACKAGE}@${PI_AI_NPM_VERSION}"

COPY dari-routing/app ./app

RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

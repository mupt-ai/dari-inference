# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ARG MUPT_PI_NPM_VERSION
ARG PI_AI_NPM_VERSION
ENV GIT_SHA=$GIT_SHA \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/worker \
    DARI_PI_AI_IMPORT=/opt/dari-pi-sdk/node_modules/@earendil-works/pi-ai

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

RUN set -eu; \
    test -n "$MUPT_PI_NPM_VERSION"; \
    test -n "$PI_AI_NPM_VERSION"; \
    mkdir -p /opt/dari-pi-sdk /opt/dari-pi-sdk-packages; \
    npm pack --pack-destination /opt/dari-pi-sdk-packages \
        "@earendil-works/pi-ai@${PI_AI_NPM_VERSION}" \
        "@earendil-works/pi-tui@${MUPT_PI_NPM_VERSION}" \
        "@mupt-ai/pi-agent-core@${MUPT_PI_NPM_VERSION}" \
        "@mupt-ai/pi-coding-agent@${MUPT_PI_NPM_VERSION}"; \
    cd /opt/dari-pi-sdk; \
    npm init -y >/dev/null; \
    npm install --ignore-scripts --no-fund --no-audit --loglevel=error --no-save \
        "@earendil-works/pi-ai@${PI_AI_NPM_VERSION}" \
        "@earendil-works/pi-tui@${MUPT_PI_NPM_VERSION}" \
        "@mupt-ai/pi-agent-core@${MUPT_PI_NPM_VERSION}" \
        "@mupt-ai/pi-coding-agent@${MUPT_PI_NPM_VERSION}"

COPY services/worker/app ./app
RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

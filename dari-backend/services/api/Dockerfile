# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ARG MUPT_PI_NPM_VERSION
ARG PI_AI_NPM_VERSION
ENV GIT_SHA=$GIT_SHA \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/api

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates nodejs npm \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY config ./config
COPY libs ./libs
COPY services/api/pyproject.toml ./services/api/pyproject.toml
COPY services/api/uv.lock ./services/api/uv.lock

WORKDIR /app/services/api

RUN uv sync --frozen --no-dev

RUN set -eu; \
    test -n "$MUPT_PI_NPM_VERSION"; \
    test -n "$PI_AI_NPM_VERSION"; \
    mkdir -p /opt/dari-pi-sdk-packages; \
    npm pack --pack-destination /opt/dari-pi-sdk-packages \
        "@earendil-works/pi-ai@${PI_AI_NPM_VERSION}" \
        "@earendil-works/pi-tui@${MUPT_PI_NPM_VERSION}" \
        "@mupt-ai/pi-agent-core@${MUPT_PI_NPM_VERSION}" \
        "@mupt-ai/pi-coding-agent@${MUPT_PI_NPM_VERSION}"

COPY services/api/app ./app

RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

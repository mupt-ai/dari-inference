# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ARG PI_NPM_VERSION="0.70.6"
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

RUN mkdir -p /opt/dari-pi-sdk \
    && cd /opt/dari-pi-sdk \
    && npm init -y >/dev/null \
    && npm install --ignore-scripts --no-fund --no-audit --loglevel=error --no-save \
        "@mariozechner/pi-ai@${PI_NPM_VERSION}" \
        "@mariozechner/pi-coding-agent@${PI_NPM_VERSION}" \
    && mkdir -p node_modules/@mupt-ai \
    && ln -s ../@mariozechner/pi-coding-agent node_modules/@mupt-ai/pi-coding-agent

COPY services/worker/app ./app
RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

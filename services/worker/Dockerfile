FROM python:3.12-slim

ARG NODE_AUTH_TOKEN

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/worker \
    PI_RUNTIME_ROOT=/opt/pi_runtime

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
        | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_20.x nodistro main" \
        > /etc/apt/sources.list.d/nodesource.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY libs ./libs
COPY services/worker/pyproject.toml ./services/worker/pyproject.toml
COPY services/worker/uv.lock ./services/worker/uv.lock
COPY libs/execution/pi_runtime /opt/pi_runtime

RUN if [ -z "${NODE_AUTH_TOKEN}" ]; then echo "NODE_AUTH_TOKEN is required to install @mupt-ai/pi-coding-agent" >&2; exit 1; fi \
    && cd /opt/pi_runtime \
    && NODE_AUTH_TOKEN="${NODE_AUTH_TOKEN}" npm install --ignore-scripts --no-fund --no-audit --loglevel=error

WORKDIR /app/services/worker

RUN uv sync --frozen --no-dev

COPY services/worker/app ./app
RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

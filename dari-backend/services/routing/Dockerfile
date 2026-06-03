# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ENV GIT_SHA=$GIT_SHA \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/routing

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY libs ./libs
COPY services/routing/pyproject.toml ./services/routing/pyproject.toml
COPY services/routing/uv.lock ./services/routing/uv.lock

WORKDIR /app/services/routing

RUN uv sync --frozen --no-dev

COPY services/routing/app ./app

RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

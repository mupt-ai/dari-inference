# syntax=docker/dockerfile:1.7

FROM python:3.12-slim

ARG GIT_SHA=""
ENV GIT_SHA=$GIT_SHA \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/dari-routing

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY dari-backend/pyproject.toml dari-backend/uv.lock dari-backend/README.md ./dari-backend/
COPY dari-backend/libs ./dari-backend/libs
COPY dari-routing/pyproject.toml dari-routing/uv.lock ./dari-routing/

WORKDIR /app/dari-routing

RUN uv sync --frozen --no-dev

COPY dari-routing/app ./app

RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

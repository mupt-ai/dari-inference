FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/api

WORKDIR /app

RUN groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY libs ./libs
COPY services/cli/dari_cli ./services/cli/dari_cli
COPY services/api/pyproject.toml ./services/api/pyproject.toml
COPY services/api/uv.lock ./services/api/uv.lock

WORKDIR /app/services/api

RUN uv sync --frozen --no-dev

COPY services/api/app ./app

RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/worker

WORKDIR /app

RUN groupadd --system app && useradd --system --gid app --home-dir /app app \
    && pip install --no-cache-dir uv

COPY pyproject.toml uv.lock README.md ./
COPY libs ./libs
COPY services/cli/dari_cli ./services/cli/dari_cli
COPY services/worker/pyproject.toml ./services/worker/pyproject.toml
COPY services/worker/uv.lock ./services/worker/uv.lock

WORKDIR /app/services/worker

RUN uv sync --frozen --no-dev

COPY services/worker/app ./app
RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uv", "run", "python", "-m", "app"]

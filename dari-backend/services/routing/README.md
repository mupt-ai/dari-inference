# Dari Routing Service

Standalone public routing API backed by `pi-ai`.

Local run:

```bash
uv sync --group dev
uv run python -m app
```

Initial routes:

- `GET /health`
- `GET /healthz`
- `GET /v1/models`
- `POST /v1/chat/completions`

`POST /v1/chat/completions` currently validates the OpenAI-compatible request subset and fails explicitly until Pi-AI execution is wired.

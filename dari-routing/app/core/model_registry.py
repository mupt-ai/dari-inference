"""Public model registry for the routing MVP."""

from __future__ import annotations

from app.schemas.openai_models import ModelInfo

_PUBLIC_MODEL_IDS = (
    "openai/gpt-4.1",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4-5",
    "openrouter/x-ai/grok-code-fast-1",
)


def list_public_models() -> list[ModelInfo]:
    """Return public Pi-style model identities."""
    return [
        ModelInfo(
            id=model_id,
            object="model",
            created=0,
            owned_by="dari",
        )
        for model_id in _PUBLIC_MODEL_IDS
    ]

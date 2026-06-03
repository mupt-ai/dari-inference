"""Public model registry for the routing MVP."""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.openai_models import ModelInfo

from app.core.errors import RouteSelectionError


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """Concrete Pi model identity selected for execution."""

    public_id: str
    provider: str
    model_id: str
    api: str
    input: tuple[str, ...]


_PUBLIC_MODELS = (
    ResolvedModel(
        public_id="openai/gpt-4.1",
        provider="openai",
        model_id="gpt-4.1",
        api="openai-responses",
        input=("text", "image"),
    ),
    ResolvedModel(
        public_id="openai/gpt-4.1-mini",
        provider="openai",
        model_id="gpt-4.1-mini",
        api="openai-responses",
        input=("text", "image"),
    ),
    ResolvedModel(
        public_id="openai/gpt-4o-mini",
        provider="openai",
        model_id="gpt-4o-mini",
        api="openai-completions",
        input=("text", "image"),
    ),
    ResolvedModel(
        public_id="anthropic/claude-haiku-4-5-20251001",
        provider="anthropic",
        model_id="claude-haiku-4-5-20251001",
        api="anthropic-messages",
        input=("text", "image"),
    ),
    ResolvedModel(
        public_id="anthropic/claude-sonnet-4-5",
        provider="anthropic",
        model_id="claude-sonnet-4-5",
        api="anthropic-messages",
        input=("text", "image"),
    ),
    ResolvedModel(
        public_id="openrouter/openai/gpt-4o-mini",
        provider="openrouter",
        model_id="openai/gpt-4o-mini",
        api="openai-completions",
        input=("text", "image"),
    ),
    ResolvedModel(
        public_id="openrouter/openai/gpt-oss-20b",
        provider="openrouter",
        model_id="openai/gpt-oss-20b",
        api="openai-completions",
        input=("text",),
    ),
    ResolvedModel(
        public_id="openrouter/x-ai/grok-4.3",
        provider="openrouter",
        model_id="x-ai/grok-4.3",
        api="openai-completions",
        input=("text", "image"),
    ),
)
_PUBLIC_MODELS_BY_ID = {model.public_id: model for model in _PUBLIC_MODELS}


def list_public_models() -> list[ModelInfo]:
    """Return public Pi-style model identities."""
    return [
        ModelInfo(
            id=model.public_id,
            object="model",
            created=0,
            owned_by="dari",
        )
        for model in _PUBLIC_MODELS
    ]


def resolve_public_model(model_id: str, *, param: str = "model") -> ResolvedModel:
    """Resolve a public model slug or raise an OpenAI-style request error."""
    resolved = _PUBLIC_MODELS_BY_ID.get(model_id)
    if resolved is not None:
        return resolved

    raise RouteSelectionError(
        f"`{model_id}` is not a supported Dari routing model.",
        param=param,
        code="unsupported_model",
    )

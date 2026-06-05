"""Public model registry for the routing MVP."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from app.schemas.openai_models import ModelInfo, ReasoningLevel

from app.core.errors import RouteSelectionError


@dataclass(frozen=True, slots=True)
class ModelPricing:
    """Per-million-token model pricing metadata."""

    input: float
    output: float
    cache_read: float
    cache_write: float


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """Concrete Pi model identity selected for execution."""

    public_id: str
    name: str
    owned_by: str
    provider: str
    model_id: str
    api: str
    base_url: str | None
    input: tuple[str, ...]
    reasoning: bool
    reasoning_levels: tuple[str, ...]
    context_window: int
    max_tokens: int
    pricing: ModelPricing


_REGISTRY_PATH = Path(__file__).parents[1] / "generated" / "models.json"
_PUBLIC_MODELS: tuple[ResolvedModel, ...]
_PUBLIC_MODELS_BY_ID: dict[str, ResolvedModel]


class _GeneratedModelPricing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: float
    output: float
    cache_read: float
    cache_write: float


class _GeneratedModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    object: Literal["model"]
    owned_by: str
    name: str
    provider: str
    model_id: str
    api: str
    base_url: str | None
    input: list[Literal["text", "image"]]
    reasoning: bool
    reasoning_levels: list[ReasoningLevel]
    context_window: int
    max_tokens: int
    pricing: _GeneratedModelPricing

    @field_validator(
        "id",
        "owned_by",
        "name",
        "provider",
        "model_id",
        "api",
    )
    @classmethod
    def _non_empty_string(cls, value: str) -> str:
        if not value:
            raise ValueError("must be non-empty")
        return value

    @field_validator("input")
    @classmethod
    def _requires_text_input(
        cls,
        value: list[Literal["text", "image"]],
    ) -> list[Literal["text", "image"]]:
        if "text" not in value:
            raise ValueError("must include text input")
        return value

    @field_validator("reasoning_levels")
    @classmethod
    def _requires_reasoning_levels(
        cls,
        value: list[ReasoningLevel],
    ) -> list[ReasoningLevel]:
        if not value:
            raise ValueError("must include at least one reasoning level")
        return value


class _GeneratedModelRegistry(BaseModel):
    model_config = ConfigDict(extra="allow")

    models: list[_GeneratedModel]


def list_public_models() -> list[ModelInfo]:
    """Return public Pi-style model identities and supported metadata."""
    return [
        ModelInfo(
            id=model.public_id,
            object="model",
            owned_by=model.owned_by,
            name=model.name,
            provider=model.provider,
            model_id=model.model_id,
            api=model.api,
            input=list(model.input),
            reasoning=model.reasoning,
            reasoning_levels=list(model.reasoning_levels),
            context_window=model.context_window,
            max_tokens=model.max_tokens,
            pricing={
                "input": model.pricing.input,
                "output": model.pricing.output,
                "cache_read": model.pricing.cache_read,
                "cache_write": model.pricing.cache_write,
            },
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


def _load_public_models() -> list[ResolvedModel]:
    try:
        registry = _GeneratedModelRegistry.model_validate_json(
            _REGISTRY_PATH.read_text(encoding="utf-8")
        )
    except ValueError as exc:
        raise RuntimeError("Generated model registry is invalid.") from exc

    return [
        ResolvedModel(
            public_id=model.id,
            name=model.name,
            owned_by=model.owned_by,
            provider=model.provider,
            model_id=model.model_id,
            api=model.api,
            base_url=model.base_url,
            input=tuple(model.input),
            reasoning=model.reasoning,
            reasoning_levels=tuple(model.reasoning_levels),
            context_window=model.context_window,
            max_tokens=model.max_tokens,
            pricing=ModelPricing(
                input=model.pricing.input,
                output=model.pricing.output,
                cache_read=model.pricing.cache_read,
                cache_write=model.pricing.cache_write,
            ),
        )
        for model in registry.models
    ]


_PUBLIC_MODELS = tuple(_load_public_models())
_PUBLIC_MODELS_BY_ID = {model.public_id: model for model in _PUBLIC_MODELS}

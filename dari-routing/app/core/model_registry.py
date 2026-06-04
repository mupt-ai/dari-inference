"""Public model registry for the routing MVP."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from app.schemas.openai_models import ModelInfo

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
    decoded = json.loads(_REGISTRY_PATH.read_text(encoding="utf-8"))
    raw_models = decoded.get("models")
    if not isinstance(raw_models, list):
        raise RuntimeError("Generated model registry is missing `models`.")

    models: list[ResolvedModel] = []
    for raw_model in raw_models:
        if not isinstance(raw_model, dict):
            continue
        pricing = _dict_value(raw_model, "pricing")
        models.append(
            ResolvedModel(
                public_id=_str_value(raw_model, "id"),
                name=_str_value(raw_model, "name"),
                owned_by=_str_value(raw_model, "owned_by"),
                provider=_str_value(raw_model, "provider"),
                model_id=_str_value(raw_model, "model_id"),
                api=_str_value(raw_model, "api"),
                base_url=_optional_str_value(raw_model, "base_url"),
                input=tuple(_input_value(raw_model)),
                reasoning=_bool_value(raw_model, "reasoning"),
                reasoning_levels=tuple(_reasoning_levels_value(raw_model)),
                context_window=_int_value(raw_model, "context_window"),
                max_tokens=_int_value(raw_model, "max_tokens"),
                pricing=ModelPricing(
                    input=_float_value(pricing, "input"),
                    output=_float_value(pricing, "output"),
                    cache_read=_float_value(pricing, "cache_read"),
                    cache_write=_float_value(pricing, "cache_write"),
                ),
            )
        )
    return models


def _dict_value(data: dict[str, object], key: str) -> dict[str, object]:
    value = data.get(key)
    if not isinstance(value, dict):
        raise RuntimeError(f"Generated model registry field `{key}` must be an object.")
    return value


def _str_value(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"Generated model registry field `{key}` must be a string.")
    return value


def _optional_str_value(data: dict[str, object], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise RuntimeError(
            f"Generated model registry field `{key}` must be a string or null."
        )
    return value


def _input_value(data: dict[str, object]) -> list[str]:
    value = data.get("input")
    if not isinstance(value, list):
        raise RuntimeError("Generated model registry field `input` must be a list.")
    inputs = [item for item in value if item in {"text", "image"}]
    if "text" not in inputs:
        raise RuntimeError("Generated model registry entries must support text input.")
    return inputs


def _reasoning_levels_value(data: dict[str, object]) -> list[str]:
    value = data.get("reasoning_levels")
    if not isinstance(value, list):
        raise RuntimeError(
            "Generated model registry field `reasoning_levels` must be a list."
        )
    allowed = {"off", "minimal", "low", "medium", "high", "xhigh"}
    levels = [item for item in value if item in allowed]
    if not levels:
        raise RuntimeError(
            "Generated model registry entries must include reasoning levels."
        )
    return levels


def _bool_value(data: dict[str, object], key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise RuntimeError(f"Generated model registry field `{key}` must be a boolean.")
    return value


def _int_value(data: dict[str, object], key: str) -> int:
    value = data.get(key)
    if not isinstance(value, int):
        raise RuntimeError(
            f"Generated model registry field `{key}` must be an integer."
        )
    return value


def _float_value(data: dict[str, object], key: str) -> float:
    value = data.get(key)
    if not isinstance(value, int | float):
        raise RuntimeError(f"Generated model registry field `{key}` must be a number.")
    return float(value)


_PUBLIC_MODELS = tuple(_load_public_models())
_PUBLIC_MODELS_BY_ID = {model.public_id: model for model in _PUBLIC_MODELS}

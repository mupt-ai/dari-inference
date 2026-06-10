"""Canonical router model catalog."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RouterModelCost:
    input: float
    output: float


@dataclass(frozen=True, slots=True)
class RouterModelCatalogEntry:
    id: str
    provider: str
    display_name: str
    cost: RouterModelCost


@dataclass(frozen=True, slots=True)
class RouterModelCatalogGroup:
    provider: str
    provider_label: str
    models: tuple[RouterModelCatalogEntry, ...]


def _short_model_name(model_id: str) -> str:
    slash = model_id.find("/")
    return model_id if slash == -1 else model_id[slash + 1 :]


def _model(
    provider: str, model_id: str, input_cost: float, output_cost: float
) -> RouterModelCatalogEntry:
    return RouterModelCatalogEntry(
        id=model_id,
        provider=provider,
        display_name=_short_model_name(model_id),
        cost=RouterModelCost(input=input_cost, output=output_cost),
    )


ROUTER_MODEL_CATALOG_GROUPS: tuple[RouterModelCatalogGroup, ...] = (
    RouterModelCatalogGroup(
        provider="openai",
        provider_label="OpenAI",
        models=(
            _model("openai", "openai/gpt-5.5-pro", 30, 180),
            _model("openai", "openai/gpt-5.5", 5, 30),
            _model("openai", "openai/gpt-4.1-mini", 0.4, 1.6),
            _model("openai", "openai/o3", 2, 8),
            _model("openai", "openai/o4-mini", 1.1, 4.4),
            _model("openai", "openai/gpt-5.4-mini", 0.75, 4.5),
            _model("openai", "openai/gpt-5.4-nano", 0.2, 1.25),
        ),
    ),
    RouterModelCatalogGroup(
        provider="anthropic",
        provider_label="Anthropic",
        models=(
            _model("anthropic", "anthropic/claude-fable-5", 10, 50),
            _model("anthropic", "anthropic/claude-opus-4-8", 5, 25),
            _model("anthropic", "anthropic/claude-sonnet-4-6", 3, 15),
            _model("anthropic", "anthropic/claude-haiku-4-5", 1, 5),
        ),
    ),
    RouterModelCatalogGroup(
        provider="openrouter",
        provider_label="OpenRouter",
        models=(
            _model("openrouter", "openrouter/google/gemini-3.1-pro-preview", 2, 12),
            _model("openrouter", "openrouter/google/gemini-3.5-flash", 1.5, 9),
            _model("openrouter", "openrouter/google/gemini-2.5-pro", 1.25, 10),
            _model("openrouter", "openrouter/x-ai/grok-4.3", 1.25, 2.5),
            _model("openrouter", "openrouter/qwen/qwen3.7-max", 1.25, 3.75),
            _model("openrouter", "openrouter/deepseek/deepseek-v4-pro", 0.435, 0.87),
            _model("openrouter", "openrouter/moonshotai/kimi-k2.6", 0.684, 3.42),
        ),
    ),
)

_ROUTER_MODEL_PROVIDERS = {
    model.id: group.provider
    for group in ROUTER_MODEL_CATALOG_GROUPS
    for model in group.models
}
_ROUTER_MODEL_COSTS = {
    model.id: model.cost
    for group in ROUTER_MODEL_CATALOG_GROUPS
    for model in group.models
}
_PROVIDER_LABELS = {
    group.provider: group.provider_label for group in ROUTER_MODEL_CATALOG_GROUPS
}
_SUPPORTED_ROUTING_PROVIDERS = frozenset(_PROVIDER_LABELS)


def router_model_catalog_groups() -> tuple[RouterModelCatalogGroup, ...]:
    return ROUTER_MODEL_CATALOG_GROUPS


def supported_routing_providers() -> frozenset[str]:
    return _SUPPORTED_ROUTING_PROVIDERS


def provider_for_model(model: str) -> str:
    normalized = model.strip()
    provider = _ROUTER_MODEL_PROVIDERS.get(normalized)
    if provider is None:
        raise ValueError(f"Unsupported routing model {model!r}.")
    return provider


def provider_label(provider: str) -> str:
    return _PROVIDER_LABELS.get(provider, provider)


def router_model_cost(model: str) -> RouterModelCost | None:
    """Catalog price for one router model, or None when unknown."""
    return _ROUTER_MODEL_COSTS.get(model.strip())

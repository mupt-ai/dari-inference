"""Where each enabled router model is served from: its sources.

Mirrors `checkSources` and the hosted default in the gateway's
`models/sources.ts`, which holds the policy itself.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from typing import Any

SOURCES = ("plan", "reset", "key", "managed")
DEFAULT_SOURCES = ("plan",)
# A custom model is served by its own catalog entry's key.
CUSTOM_DEFAULT_SOURCES = ("key",)
DEFAULT_RESET_MIN_HOURS = 24

# Providers only a personal subscription serves: flat plans with no
# pay-as-you-go API behind them.
SUBSCRIPTION_ONLY_PROVIDERS = frozenset({"opencode-go", "vercel-token-pass"})


def check_sources(value: object) -> list[str]:
    """The list as given, or ValueError saying why it is not valid."""
    if not isinstance(value, list):
        raise ValueError("Sources must be a list of plan, reset, key, and managed.")
    sources: list[str] = []
    for item in value:
        if item not in SOURCES:
            raise ValueError(
                f"Unknown source {json.dumps(item)}; use plan, reset, key, or managed."
            )
        if item in sources:
            raise ValueError(f"Source {item} is listed twice.")
        sources.append(item)
    if "reset" in sources:
        index = sources.index("reset")
        if index == 0 or sources[index - 1] != "plan":
            raise ValueError("Source reset must come right after plan.")
    return sources


def requested_sources(
    value: Mapping[str, object] | None,
    *,
    models: Sequence[str],
    custom_models: set[str],
    current: Mapping[str, list[str]],
) -> dict[str, list[str]]:
    """Sources for the enabled models: the requested list for a listed
    model, else its current one, else the default."""
    requested = value or {}
    for model in requested:
        if model not in models:
            raise ValueError(
                f"Sources model {model!r} must be one of the router's enabled models."
            )
    result: dict[str, list[str]] = {}
    for model in models:
        if model in requested:
            result[model] = check_sources(requested[model])
        elif model in current:
            result[model] = list(current[model])
        else:
            result[model] = default_sources(model, custom_models)
    return result


def custom_models(model_configs: Mapping[str, Any]) -> set[str]:
    """Custom models: their catalog entry carries their own key."""
    models = set()
    for model, config in model_configs.items():
        if config.credential_id is not None:
            models.add(model)
    return models


def default_sources(model: str, custom_models: set[str]) -> list[str]:
    """Sources for a model added without a list."""
    if model in custom_models:
        return list(CUSTOM_DEFAULT_SOURCES)
    return list(DEFAULT_SOURCES)


def key_providers(
    sources: Mapping[str, list[str]], model_providers: Mapping[str, str]
) -> set[str]:
    """Providers with a model listing "key": the ones that need a saved key."""
    providers = set()
    for model, model_sources in sources.items():
        if "key" in model_sources:
            providers.add(model_providers[model])
    return providers

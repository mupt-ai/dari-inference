"""Validation helpers for router model catalog entries."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from urllib.parse import urlparse

from agent_host.contracts import REASONING_EFFORT_VALUES
from agent_host.contracts.helpers.numbers import (
    normalize_nonnegative_float,
    normalize_optional_nonnegative_float,
    normalize_optional_positive_int,
)

from .providers import provider_label, validate_provider_name
from .types import RouterModelCatalogEntry, RouterModelCost


def normalize_catalog_entries(
    models: Iterable[RouterModelCatalogEntry],
    *,
    organization_id: str | None,
    require_base_url: bool = False,
) -> tuple[RouterModelCatalogEntry, ...]:
    normalized: list[RouterModelCatalogEntry] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(models):
        model_id = _required_string(item.id, f"models[{index}].id")
        provider = _required_string(item.provider, f"models[{index}].provider").lower()
        validate_provider_name(provider, label=f"models[{index}].provider")
        mapping_key = (model_id, provider)
        if mapping_key in seen:
            raise ValueError(f"Duplicate router provider mapping {mapping_key!r}.")
        display_name = _required_string(
            item.display_name, f"models[{index}].display_name"
        )
        native_model_id = _optional_string(
            item.native_model_id, f"models[{index}].native_model_id"
        )
        base_url = _optional_base_url(item.base_url, f"models[{index}].base_url")
        if require_base_url and base_url is None:
            raise ValueError(f"models[{index}].base_url must be a non-empty HTTPS URL.")
        credential_id = _optional_string(
            item.credential_id, f"models[{index}].credential_id"
        )
        if organization_id is not None and credential_id is None:
            raise ValueError(
                f"models[{index}].credential_id must be a non-empty string."
            )
        api = _optional_string(item.api, f"models[{index}].api")
        if api is not None and api not in {
            "openai-completions",
            "openai-responses",
            "azure-openai-responses",
            "anthropic-messages",
            "bedrock-converse-stream",
            "google-generative-ai",
        }:
            raise ValueError(
                f"models[{index}].api must be 'openai-completions', 'openai-responses', "
                "'azure-openai-responses', 'anthropic-messages', "
                "'bedrock-converse-stream', or 'google-generative-ai'."
            )
        if organization_id is not None and api is None:
            api = "openai-completions"
        supported_levels = normalize_supported_thinking_levels(
            item.supported_thinking_levels,
            label=f"models[{index}].supported_thinking_levels",
        )
        thinking_level_aliases = normalize_thinking_level_aliases(
            item.thinking_level_aliases,
            supported_levels=supported_levels,
            label=f"models[{index}].thinking_level_aliases",
        )
        default_thinking_level = normalize_default_thinking_level(
            item.default_thinking_level,
            supported_levels=supported_levels,
            label=f"models[{index}].default_thinking_level",
        )
        context_window = normalize_optional_positive_int(
            item.context_window, label=f"models[{index}].context_window"
        )
        max_output_tokens = normalize_optional_positive_int(
            item.max_output_tokens, label=f"models[{index}].max_output_tokens"
        )
        if (
            context_window is not None
            and max_output_tokens is not None
            and max_output_tokens > context_window
        ):
            raise ValueError(
                f"models[{index}].max_output_tokens must not exceed context_window."
            )
        supports_fast_mode = (
            item.supports_fast_mode if organization_id is None else False
        )
        fast_mode_cost = (
            normalize_cost(
                item.fast_mode_cost,
                label=f"models[{index}].fast_mode_cost",
            )
            if organization_id is None and item.fast_mode_cost is not None
            else None
        )
        if supports_fast_mode != (fast_mode_cost is not None):
            raise ValueError(
                f"models[{index}] must set supports_fast_mode and fast_mode_cost together."
            )
        seen.add(mapping_key)
        normalized.append(
            RouterModelCatalogEntry(
                id=model_id,
                provider=provider,
                provider_label=_optional_string(
                    item.provider_label, f"models[{index}].provider_label"
                )
                or provider_label(provider),
                display_name=display_name,
                default_provider=(
                    item.default_provider if organization_id is None else None
                ),
                deprecated=item.deprecated if organization_id is None else False,
                native_model_id=native_model_id,
                base_url=base_url,
                credential_id=credential_id,
                api=api,
                context_window=context_window,
                standard_context_limit=normalize_optional_positive_int(
                    item.standard_context_limit,
                    label=f"models[{index}].standard_context_limit",
                ),
                max_output_tokens=max_output_tokens,
                supported_thinking_levels=supported_levels,
                default_thinking_level=default_thinking_level,
                thinking_level_aliases=thinking_level_aliases,
                average_output_tokens=normalize_average_output_tokens(
                    item.average_output_tokens,
                    supported_levels=supported_levels,
                    label=f"models[{index}].average_output_tokens",
                ),
                supports_managed_key=(
                    item.supports_managed_key if organization_id is None else False
                ),
                supports_fast_mode=supports_fast_mode,
                fast_mode_cost=fast_mode_cost,
                organization_id=organization_id,
                cost=normalize_cost(
                    item.cost,
                    label=f"models[{index}].cost",
                ),
            )
        )
    if not normalized:
        raise ValueError("At least one router model is required.")
    return tuple(normalized)


def normalize_cost(cost: RouterModelCost, *, label: str) -> RouterModelCost:
    return RouterModelCost(
        input=normalize_nonnegative_float(cost.input, label=f"{label}.input"),
        output=normalize_nonnegative_float(cost.output, label=f"{label}.output"),
        cached_input=normalize_optional_nonnegative_float(
            cost.cached_input,
            label=f"{label}.cached_input",
        ),
        cache_write=normalize_optional_nonnegative_float(
            cost.cache_write,
            label=f"{label}.cache_write",
        ),
        cached_input_set=cost.cached_input_set,
        cache_write_set=cost.cache_write_set,
        tiers=cost.tiers,
    )


def normalize_supported_thinking_levels(
    value: object,
    *,
    label: str,
) -> tuple[str, ...] | None:
    if value is None:
        return None
    if not isinstance(value, Sequence) or isinstance(value, str | bytes):
        raise ValueError(f"{label} must be a list of supported thinking levels.")
    normalized: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str):
            raise ValueError(f"{label}[{index}] must be a string.")
        level = item.strip().lower()
        if level not in REASONING_EFFORT_VALUES:
            supported = ", ".join(REASONING_EFFORT_VALUES)
            raise ValueError(f"{label}[{index}] must be one of: {supported}.")
        if level not in normalized:
            normalized.append(level)
    if not normalized:
        raise ValueError(f"{label} must include at least one thinking level.")
    return tuple(normalized)


def normalize_average_output_tokens(
    value: object,
    *,
    supported_levels: tuple[str, ...] | None,
    label: str,
) -> dict[str, int] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object keyed by thinking level.")
    normalized: dict[str, int] = {}
    for raw_level, raw_tokens in value.items():
        if not isinstance(raw_level, str):
            raise ValueError(f"{label} keys must be strings.")
        level = raw_level.strip().lower()
        if level not in REASONING_EFFORT_VALUES:
            supported = ", ".join(REASONING_EFFORT_VALUES)
            raise ValueError(f"{label} key {raw_level!r} must be one of: {supported}.")
        if (
            isinstance(raw_tokens, bool)
            or not isinstance(raw_tokens, int)
            or raw_tokens <= 0
        ):
            raise ValueError(f"{label}.{level} must be a positive integer.")
        if level in normalized:
            raise ValueError(f"{label} contains duplicate thinking level {level!r}.")
        normalized[level] = raw_tokens
    if supported_levels is None:
        raise ValueError(f"{label} requires supported_thinking_levels.")
    if set(normalized) != set(supported_levels):
        raise ValueError(
            f"{label} must contain exactly the model's supported thinking levels."
        )
    return normalized


def normalize_thinking_level_aliases(
    value: object,
    *,
    supported_levels: tuple[str, ...] | None,
    label: str,
) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object keyed by legacy thinking level.")
    if supported_levels is None:
        raise ValueError(f"{label} requires supported_thinking_levels.")

    normalized: dict[str, str] = {}
    for raw_source, raw_target in value.items():
        if not isinstance(raw_source, str) or not isinstance(raw_target, str):
            raise ValueError(f"{label} keys and values must be strings.")
        source = raw_source.strip().lower()
        target = raw_target.strip().lower()
        if source not in REASONING_EFFORT_VALUES:
            supported = ", ".join(REASONING_EFFORT_VALUES)
            raise ValueError(f"{label} key {raw_source!r} must be one of: {supported}.")
        if target not in REASONING_EFFORT_VALUES:
            supported = ", ".join(REASONING_EFFORT_VALUES)
            raise ValueError(f"{label}.{source} must be one of: {supported}.")
        if source in supported_levels:
            raise ValueError(
                f"{label} key {source!r} is already a supported thinking level."
            )
        if target not in supported_levels:
            raise ValueError(
                f"{label}.{source} must map to a supported thinking level."
            )
        if source in normalized:
            raise ValueError(f"{label} contains duplicate thinking level {source!r}.")
        normalized[source] = target
    if not normalized:
        raise ValueError(f"{label} must include at least one thinking-level alias.")
    return normalized


def normalize_default_thinking_level(
    value: object,
    *,
    supported_levels: tuple[str, ...] | None,
    label: str,
) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string.")
    level = value.strip().lower()
    if level not in REASONING_EFFORT_VALUES:
        supported = ", ".join(REASONING_EFFORT_VALUES)
        raise ValueError(f"{label} must be one of: {supported}.")
    if supported_levels is None or level not in supported_levels:
        raise ValueError(
            f"{label} must be one of the model's supported thinking levels."
        )
    return level


def _required_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value.strip()


def _optional_string(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string.")
    normalized = value.strip()
    return normalized or None


def _optional_base_url(value: object, label: str) -> str | None:
    normalized = _optional_string(value, label)
    if normalized is None:
        return None
    parsed = urlparse(normalized)
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError(f"{label} must be an HTTPS URL.") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(f"{label} must be an HTTPS URL.")
    return normalized.rstrip("/")

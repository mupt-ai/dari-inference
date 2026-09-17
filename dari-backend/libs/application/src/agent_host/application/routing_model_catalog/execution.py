"""Execution-config derivation for router model catalog entries."""

from __future__ import annotations

from .providers import default_api, default_base_url, endpoint_from_credential
from .types import RouterModelCatalogEntry, RouterModelExecutionConfig


def validate_platform_execution_metadata(entry: RouterModelCatalogEntry) -> None:
    if not entry.native_model_id:
        raise ValueError(f"Router model {entry.id!r} is missing native_model_id.")
    if (
        entry.base_url is None
        and default_base_url(entry.provider) is None
        and not endpoint_from_credential(entry.provider)
    ):
        raise ValueError(f"Router model {entry.id!r} is missing base_url.")
    if entry.context_window is None:
        raise ValueError(f"Router model {entry.id!r} is missing context_window.")
    if entry.average_output_tokens is None:
        raise ValueError(f"Router model {entry.id!r} is missing average_output_tokens.")
    if entry.default_thinking_level is None:
        raise ValueError(
            f"Router model {entry.id!r} is missing default_thinking_level."
        )


def execution_config_from_entry(
    entry: RouterModelCatalogEntry,
) -> RouterModelExecutionConfig:
    if not entry.native_model_id:
        raise ValueError(f"Router model {entry.id!r} is missing native_model_id.")
    return RouterModelExecutionConfig(
        provider=entry.provider,
        native_model_id=entry.native_model_id,
        api=entry.api or default_api(entry.provider),
        base_url=entry.base_url or default_base_url(entry.provider),
        context_window=entry.context_window,
        standard_context_limit=entry.standard_context_limit,
        max_output_tokens=entry.max_output_tokens,
        cost=entry.cost,
        supported_thinking_levels=entry.supported_thinking_levels,
        average_output_tokens=entry.average_output_tokens,
        default_thinking_level=entry.default_thinking_level,
        thinking_level_aliases=entry.thinking_level_aliases,
        supports_managed_key=entry.supports_managed_key,
        credential_id=entry.credential_id,
        supports_fast_mode=entry.supports_fast_mode,
        fast_mode_cost=entry.fast_mode_cost,
    )

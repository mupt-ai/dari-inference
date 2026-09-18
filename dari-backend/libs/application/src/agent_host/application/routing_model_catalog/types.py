"""Domain types for router model catalog entries and execution."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping

from agent_host.contracts import REASONING_EFFORT_VALUES


@dataclass(frozen=True, slots=True)
class RouterModelCostTier:
    input_tokens_above: int
    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None


@dataclass(frozen=True, slots=True)
class RouterModelCost:
    input: float
    output: float
    # None means the provider publishes no cached prompt rate: cached tokens
    # bill at the input rate, never for free.
    cached_input: float | None = None
    cache_write: float | None = None
    cached_input_set: bool = True
    cache_write_set: bool = True
    tiers: tuple[RouterModelCostTier, ...] = ()


@dataclass(frozen=True, slots=True)
class RouterModelCatalogEntry:
    id: str
    provider: str
    display_name: str
    cost: RouterModelCost
    default_provider: str | None = None
    deprecated: bool = False
    provider_label: str | None = None
    native_model_id: str | None = None
    base_url: str | None = None
    credential_id: str | None = None
    api: str | None = None
    context_window: int | None = None
    standard_context_limit: int | None = None
    max_output_tokens: int | None = None
    supported_thinking_levels: tuple[str, ...] | None = None
    default_thinking_level: str | None = None
    thinking_level_aliases: dict[str, str] | None = None
    average_output_tokens: dict[str, int] | None = None
    supports_managed_key: bool = True
    supports_fast_mode: bool = False
    fast_mode_cost: RouterModelCost | None = None
    organization_id: str | None = None

    @property
    def custom(self) -> bool:
        return self.organization_id is not None


@dataclass(frozen=True, slots=True)
class RouterModelCatalogGroup:
    provider: str
    provider_label: str
    models: tuple[RouterModelCatalogEntry, ...]
    supports_managed_key: bool = True
    custom: bool = False


@dataclass(frozen=True, slots=True)
class RouterModelExecutionConfig:
    provider: str
    native_model_id: str
    api: str
    base_url: str | None
    context_window: int | None
    cost: RouterModelCost
    supported_thinking_levels: tuple[str, ...] | None
    supports_managed_key: bool
    standard_context_limit: int | None = None
    max_output_tokens: int | None = None
    average_output_tokens: dict[str, int] | None = None
    default_thinking_level: str | None = None
    thinking_level_aliases: dict[str, str] | None = None
    credential_id: str | None = None
    fast_mode: bool = False
    supports_fast_mode: bool = False
    fast_mode_cost: RouterModelCost | None = None


@dataclass(frozen=True, slots=True)
class InitialRouterConfiguration:
    """Deploy-versioned configuration for each organization's default router."""

    alias: str
    name: str
    eval_ids: tuple[str, ...]
    enabled_models: tuple[str, ...]
    model_providers: Mapping[str, str]
    model_thinking_levels: Mapping[str, tuple[str, ...]]
    speculative_routing: bool
    primary_retries: int
    model_fallback_enabled: bool
    fallback_requires_different_provider: bool
    personal_oauth_enabled: bool
    personal_oauth_fallback_enabled: bool
    eval_score_imputation: bool


def normalize_router_model_thinking_level(
    level: str | None,
    *,
    model_id: str | None,
    model_configs: Mapping[str, RouterModelExecutionConfig],
) -> str | None:
    if level is None or model_id is None:
        return level
    config = model_configs.get(model_id)
    aliases = config.thinking_level_aliases if config is not None else None
    return aliases.get(level, level) if aliases is not None else level


def router_model_thinking_level_alias_rank(
    level: str | None,
    *,
    normalized_level: str | None,
) -> tuple[int, int]:
    if level is None or normalized_level is None or level == normalized_level:
        return (0, 0)
    effort_positions = {
        effort: index for index, effort in enumerate(REASONING_EFFORT_VALUES)
    }
    return (
        1,
        abs(effort_positions[level] - effort_positions[normalized_level]),
    )

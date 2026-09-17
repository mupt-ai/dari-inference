"""Pydantic schema models for the deploy-versioned catalog JSON files."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, StrictInt


class _CatalogCost(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None


class _CatalogCanonicalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    display_name: str
    default_provider: str
    deprecated: bool = False
    average_output_tokens: dict[str, StrictInt] | None = None


class _CatalogProviderModelMapping(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model_id: str
    provider: str
    provider_label: str | None = None
    native_model_id: str
    base_url: str | None = None
    api: str | None = None
    context_window: int | None = None
    standard_context_limit: int | None = None
    max_output_tokens: int | None = None
    supported_thinking_levels: tuple[str, ...] | None = None
    default_thinking_level: str | None = None
    thinking_level_aliases: dict[str, str] | None = None
    supports_managed_key: bool = True
    supports_fast_mode: bool = False
    cost: _CatalogCost
    fast_mode_cost: _CatalogCost | None = None


class InitialRouterConfigFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    alias: str
    name: str
    eval_ids: tuple[str, ...]
    enabled_models: tuple[str, ...]
    model_providers: dict[str, str]
    model_thinking_levels: dict[str, tuple[str, ...]]
    speculative_routing: bool = False
    primary_retries: StrictInt = 1
    model_fallback_enabled: bool = False
    fallback_requires_different_provider: bool = True
    personal_oauth_enabled: bool = True
    personal_oauth_fallback_enabled: bool = True
    eval_score_imputation: bool = True


class CatalogFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    models: tuple[_CatalogCanonicalModel, ...]


class RouterModelSuggestionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    label: str
    description: str
    # Ordered model id -> recommended thinking levels for the CLI pickers.
    models: dict[str, tuple[str, ...]]


class RouterModelSuggestionsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    suggestions: tuple[RouterModelSuggestionConfig, ...]


class ProviderModelMappingsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_model_mappings: tuple[_CatalogProviderModelMapping, ...]

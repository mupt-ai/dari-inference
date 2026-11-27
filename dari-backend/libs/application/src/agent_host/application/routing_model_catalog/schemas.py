"""Pydantic schema models for the deploy-versioned catalog JSON files."""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, StrictInt, model_validator


class _CatalogCostTier(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input_tokens_above: StrictInt
    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None


class CatalogCost(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None
    tiers: tuple[_CatalogCostTier, ...] = ()


class CatalogCanonicalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    display_name: str
    default_provider: str
    deprecated: bool = False
    average_output_tokens: dict[str, StrictInt] | None = None


class CatalogModelMapping(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    model_id: str
    native_model_id: str
    context_window: int | None = None
    standard_context_limit: int | None = None
    max_output_tokens: int | None = None
    supported_thinking_levels: tuple[str, ...] | None = None
    default_thinking_level: str | None = None
    thinking_level_aliases: dict[str, str] | None = None
    cost: CatalogCost


class _CatalogProviderModelMapping(CatalogModelMapping):
    provider: str
    provider_label: str | None = None
    base_url: str | None = None
    api: str | None = None
    supports_managed_key: bool = True
    supports_fast_mode: bool = False
    fast_mode_cost: CatalogCost | None = None


class _CatalogGatewayModelMapping(CatalogModelMapping):
    # Gateways own their label, endpoint, and API, and never serve managed
    # keys or fast mode, so their mappings carry only model metadata.
    gateway: str


class InitialRouterSettingsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    alias: str
    name: str
    speculative_routing: bool = False
    primary_retries: StrictInt = 1
    eval_score_imputation: bool = True


class InitialRouterConfigFile(InitialRouterSettingsFile):
    enabled_models: tuple[str, ...]
    model_providers: dict[str, str]
    model_thinking_levels: dict[str, tuple[str, ...]]


class CatalogFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Who makes the models, by model id namespace: what model pickers
    # group them under.
    makers: dict[str, str]
    models: tuple[CatalogCanonicalModel, ...]


# One preset per coding-agent setup, plus the default router's.
RouterModelSuggestionId = Literal["default", "codex", "claude", "muse"]


class RouterModelSuggestionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: RouterModelSuggestionId
    label: str
    description: str
    # Ordered model id -> recommended thinking levels for the CLI pickers.
    models: dict[str, tuple[str, ...]]


class RouterModelSuggestionsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    suggestions: tuple[RouterModelSuggestionConfig, ...]

    @model_validator(mode="after")
    def require_every_preset_once(self) -> RouterModelSuggestionsFile:
        ids = [suggestion.id for suggestion in self.suggestions]
        expected = get_args(RouterModelSuggestionId)
        if len(ids) != len(expected) or set(ids) != set(expected):
            raise ValueError(
                "Router presets must contain each of "
                + ", ".join(expected)
                + " exactly once."
            )
        if any(not suggestion.models for suggestion in self.suggestions):
            raise ValueError("Router presets must contain at least one model.")
        return self


class ProviderModelMappingsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_model_mappings: tuple[_CatalogProviderModelMapping, ...]


class GatewayModelMappingsFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    gateway_model_mappings: tuple[_CatalogGatewayModelMapping, ...]

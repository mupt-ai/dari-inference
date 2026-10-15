"""Loading and assembly of the deploy-versioned router model catalog."""

from __future__ import annotations

from functools import lru_cache
from types import MappingProxyType
from pathlib import Path

from agent_host.contracts import (
    DEFAULT_ROUTER_ALIAS,
    ROUTER_EVAL_IMPORTS_MAX_COUNT,
)

from .execution import validate_platform_execution_metadata
from .gateways import GATEWAYS
from .providers import normalize_provider_name, validate_provider_name
from .schemas import (
    CatalogFile,
    CatalogModelMapping,
    GatewayModelMappingsFile,
    InitialRouterConfigFile,
    InitialRouterSettingsFile,
    ProviderModelMappingsFile,
    RouterModelSuggestionsFile,
    CatalogCanonicalModel,
    CatalogCost,
)
from .types import (
    InitialRouterConfiguration,
    RouterModelCatalogEntry,
    RouterModelCost,
    RouterModelCostTier,
)
from .validation import normalize_catalog_entries


def _find_config_directory() -> Path:
    for parent in Path(__file__).resolve().parents:
        config_directory = parent / "config"
        if (config_directory / "router-model-catalog.json").is_file():
            return config_directory
    raise RuntimeError("Could not locate the router model configuration directory.")


_CONFIG_DIRECTORY = _find_config_directory()
ROUTER_MODEL_CATALOG_PATH = _CONFIG_DIRECTORY / "router-model-catalog.json"
ROUTER_PROVIDER_MODEL_MAPPINGS_PATH = _CONFIG_DIRECTORY / "provider-model-mappings.json"
ROUTER_GATEWAY_MODEL_MAPPINGS_PATH = _CONFIG_DIRECTORY / "gateway-model-mappings.json"
INITIAL_ROUTER_PATH = _CONFIG_DIRECTORY / "initial-router.json"
ROUTER_MODEL_SUGGESTIONS_PATH = _CONFIG_DIRECTORY / "router-model-suggestions.json"


@lru_cache(maxsize=1)
def catalog_document() -> CatalogFile:
    try:
        return CatalogFile.model_validate_json(
            ROUTER_MODEL_CATALOG_PATH.read_text(encoding="utf-8")
        )
    except Exception as exc:
        raise RuntimeError(
            f"Invalid router model catalog at {ROUTER_MODEL_CATALOG_PATH}: {exc}"
        ) from exc


@lru_cache(maxsize=1)
def provider_model_mappings_document() -> ProviderModelMappingsFile:
    try:
        return ProviderModelMappingsFile.model_validate_json(
            ROUTER_PROVIDER_MODEL_MAPPINGS_PATH.read_text(encoding="utf-8")
        )
    except Exception as exc:
        raise RuntimeError(
            "Invalid router provider model mappings at "
            f"{ROUTER_PROVIDER_MODEL_MAPPINGS_PATH}: {exc}"
        ) from exc


@lru_cache(maxsize=1)
def gateway_model_mappings_document() -> GatewayModelMappingsFile:
    try:
        return GatewayModelMappingsFile.model_validate_json(
            ROUTER_GATEWAY_MODEL_MAPPINGS_PATH.read_text(encoding="utf-8")
        )
    except Exception as exc:
        raise RuntimeError(
            "Invalid router gateway model mappings at "
            f"{ROUTER_GATEWAY_MODEL_MAPPINGS_PATH}: {exc}"
        ) from exc


@lru_cache(maxsize=1)
def initial_router_config() -> InitialRouterConfigFile:
    try:
        settings = InitialRouterSettingsFile.model_validate_json(
            INITIAL_ROUTER_PATH.read_text(encoding="utf-8")
        )
        preset = next(
            item
            for item in router_model_suggestions_document().suggestions
            if item.id == "default"
        )
        providers = {
            model.id: model.default_provider for model in catalog_document().models
        }
        return InitialRouterConfigFile(
            **settings.model_dump(),
            enabled_models=tuple(preset.models),
            model_thinking_levels=preset.models,
            model_providers={
                model_id: providers[model_id] for model_id in preset.models
            },
        )
    except Exception as exc:
        raise RuntimeError(
            f"Invalid initial router configuration at {INITIAL_ROUTER_PATH}: {exc}"
        ) from exc


@lru_cache(maxsize=1)
def router_model_suggestions_document() -> RouterModelSuggestionsFile:
    try:
        return RouterModelSuggestionsFile.model_validate_json(
            ROUTER_MODEL_SUGGESTIONS_PATH.read_text(encoding="utf-8")
        )
    except Exception as exc:
        raise RuntimeError(
            f"Invalid router model suggestions at {ROUTER_MODEL_SUGGESTIONS_PATH}: {exc}"
        ) from exc


@lru_cache(maxsize=1)
def built_in_router_model_offerings() -> tuple[RouterModelCatalogEntry, ...]:
    """Load and validate every deploy-versioned built-in model offering."""
    catalog = catalog_document()
    models = {model.id: model for model in catalog.models}
    if len(models) != len(catalog.models):
        raise ValueError("Canonical router model ids must be unique.")
    entries_list: list[RouterModelCatalogEntry] = []
    for mapping in provider_model_mappings_document().provider_model_mappings:
        provider = normalize_provider_name(mapping.provider)
        if provider in GATEWAYS:
            raise ValueError(
                f"Gateway {provider!r} offerings belong in the gateway model mappings."
            )
        entries_list.append(
            _offering(
                models,
                mapping,
                source="Provider",
                provider=provider,
                provider_label=mapping.provider_label,
                base_url=mapping.base_url,
                api=mapping.api,
                supports_managed_key=mapping.supports_managed_key,
                supports_fast_mode=mapping.supports_fast_mode,
                fast_mode_cost=(
                    _cost(mapping.fast_mode_cost)
                    if mapping.fast_mode_cost is not None
                    else None
                ),
            )
        )
    for mapping in gateway_model_mappings_document().gateway_model_mappings:
        gateway = GATEWAYS.get(normalize_provider_name(mapping.gateway))
        if gateway is None:
            raise ValueError(
                f"Gateway mapping references unknown gateway {mapping.gateway!r}."
            )
        entries_list.append(
            _offering(
                models,
                mapping,
                source="Gateway",
                provider=gateway.slug,
                provider_label=gateway.label,
                supports_managed_key=False,
            )
        )
    seen_mappings: set[tuple[str, str]] = set()
    for entry in entries_list:
        mapping_key = (entry.id, entry.provider)
        if mapping_key in seen_mappings:
            raise ValueError(f"Duplicate router provider mapping {mapping_key!r}.")
        seen_mappings.add(mapping_key)
    for model in catalog.models:
        if (model.id, model.default_provider) not in seen_mappings:
            raise ValueError(
                f"Router model {model.id!r} has no mapping for default provider "
                f"{model.default_provider!r}."
            )
    entries = tuple(entries_list)
    normalized = normalize_catalog_entries(entries, organization_id=None)
    for entry in normalized:
        validate_platform_execution_metadata(entry)
    return normalized


def _offering(
    models: dict[str, CatalogCanonicalModel],
    mapping: CatalogModelMapping,
    *,
    source: str,
    provider: str,
    provider_label: str | None,
    supports_managed_key: bool,
    base_url: str | None = None,
    api: str | None = None,
    supports_fast_mode: bool = False,
    fast_mode_cost: RouterModelCost | None = None,
) -> RouterModelCatalogEntry:
    model = models.get(mapping.model_id)
    if model is None:
        raise ValueError(
            f"{source} mapping references unknown router model {mapping.model_id!r}."
        )
    return RouterModelCatalogEntry(
        id=model.id,
        provider=provider,
        provider_label=provider_label,
        display_name=model.display_name,
        default_provider=model.default_provider,
        deprecated=model.deprecated,
        native_model_id=mapping.native_model_id,
        base_url=base_url,
        api=api,
        context_window=mapping.context_window,
        standard_context_limit=mapping.standard_context_limit,
        max_output_tokens=mapping.max_output_tokens,
        supported_thinking_levels=mapping.supported_thinking_levels,
        default_thinking_level=mapping.default_thinking_level,
        thinking_level_aliases=mapping.thinking_level_aliases,
        average_output_tokens=model.average_output_tokens,
        supports_managed_key=supports_managed_key,
        supports_fast_mode=supports_fast_mode,
        cost=_cost(mapping.cost),
        fast_mode_cost=fast_mode_cost,
    )


def _cost(cost: CatalogCost) -> RouterModelCost:
    return RouterModelCost(
        input=cost.input,
        output=cost.output,
        cached_input=cost.cached_input,
        cache_write=cost.cache_write,
        tiers=tuple(RouterModelCostTier(**tier.model_dump()) for tier in cost.tiers),
    )


@lru_cache(maxsize=1)
def built_in_router_model_catalog_entries() -> tuple[RouterModelCatalogEntry, ...]:
    """Return each canonical model's default provider offering."""
    defaults = {model.id: model.default_provider for model in catalog_document().models}
    return tuple(
        entry
        for entry in built_in_router_model_offerings()
        if defaults.get(entry.id) == entry.provider
    )


@lru_cache(maxsize=1)
def initial_router_configuration() -> InitialRouterConfiguration:
    """Load the deploy-versioned template for a new org's first router."""
    catalog = catalog_document()
    config = initial_router_config()
    offerings = {
        (entry.id, entry.provider): entry for entry in built_in_router_model_offerings()
    }
    if config.alias != DEFAULT_ROUTER_ALIAS:
        raise RuntimeError(
            f"Default router alias must be {DEFAULT_ROUTER_ALIAS!r}; it is a stable API contract."
        )
    if not config.name.strip():
        raise RuntimeError("Default router name must not be empty.")
    if not config.eval_ids:
        raise RuntimeError("Default router must import at least one eval.")
    if len(config.eval_ids) > ROUTER_EVAL_IMPORTS_MAX_COUNT:
        raise RuntimeError(
            "Default router cannot import more than "
            f"{ROUTER_EVAL_IMPORTS_MAX_COUNT} evals."
        )
    if len(set(config.eval_ids)) != len(config.eval_ids):
        raise RuntimeError("Default router eval IDs must be unique.")
    if not config.enabled_models:
        raise RuntimeError("Default router must enable at least one model.")
    if len(set(config.enabled_models)) != len(config.enabled_models):
        raise RuntimeError("Default router model IDs must be unique.")
    canonical_model_ids = {model.id for model in catalog.models}
    for model_id in config.enabled_models:
        if model_id not in canonical_model_ids:
            raise RuntimeError(
                f"Default router model {model_id!r} is not in the catalog."
            )
    if set(config.model_providers) != set(config.enabled_models):
        raise RuntimeError(
            "Default router providers must cover exactly the enabled models."
        )
    if set(config.model_thinking_levels) != set(config.enabled_models):
        raise RuntimeError(
            "Default router thinking levels must cover exactly the enabled models."
        )
    for model_id in config.enabled_models:
        entry = offerings.get((model_id, config.model_providers[model_id]))
        if entry is None:
            raise RuntimeError(
                f"Default router model {model_id!r} is not in the catalog."
            )
        if not entry.supports_managed_key:
            raise RuntimeError(
                f"Default router model {model_id!r} does not support managed credentials."
            )
        configured_levels = config.model_thinking_levels[model_id]
        supported_levels = set(entry.supported_thinking_levels or ())
        if not configured_levels or any(
            level not in supported_levels for level in configured_levels
        ):
            raise RuntimeError(
                f"Default router thinking levels for {model_id!r} are invalid."
            )
    if config.primary_retries < 0:
        raise RuntimeError("Default router primary retries must be non-negative.")
    return InitialRouterConfiguration(
        alias=config.alias,
        name=config.name,
        eval_ids=config.eval_ids,
        enabled_models=config.enabled_models,
        model_providers=MappingProxyType(dict(config.model_providers)),
        model_thinking_levels=MappingProxyType(dict(config.model_thinking_levels)),
        speculative_routing=config.speculative_routing,
        primary_retries=config.primary_retries,
        model_fallback_enabled=config.model_fallback_enabled,
        fallback_requires_different_provider=(
            config.fallback_requires_different_provider
        ),
        personal_oauth_enabled=config.personal_oauth_enabled,
        personal_oauth_fallback_enabled=config.personal_oauth_fallback_enabled,
        eval_score_imputation=config.eval_score_imputation,
    )


def provider_for_model(model: str) -> str:
    normalized = model.strip()
    for candidate in catalog_document().models:
        if candidate.id == normalized:
            return normalize_provider_name(candidate.default_provider)
    slash = normalized.find("/")
    if slash <= 0:
        raise ValueError(f"Unsupported routing model {model!r}.")
    provider = normalized[:slash].lower()
    validate_provider_name(provider, label="model provider")
    return provider

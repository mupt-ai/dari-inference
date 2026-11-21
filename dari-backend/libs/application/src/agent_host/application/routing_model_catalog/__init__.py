"""Router model catalog domain, configuration, persistence, and pricing API."""

from .loader import (
    built_in_router_model_catalog_entries,
    catalog_document,
    initial_router_configuration,
    provider_for_model,
    router_model_suggestions_document,
)
from .persistence import delete_custom_router_model, upsert_custom_router_model
from .pricing import (
    benchmark_replay_cost_expression,
    cached_rate,
    fresh_rate,
    provider_min_cache_tokens,
)
from .providers import normalize_provider_name, provider_label
from .queries import (
    list_router_model_catalog,
    model_offering_execution_configs,
    normalize_model_provider_bindings,
    router_model_execution_configs,
    router_model_ids,
)
from .types import (
    InitialRouterConfiguration,
    RouterModelCatalogEntry,
    RouterModelCatalogGroup,
    RouterModelCost,
    RouterModelExecutionConfig,
    normalize_router_model_thinking_level,
    router_model_thinking_level_alias_rank,
)

__all__ = [
    "InitialRouterConfiguration",
    "RouterModelCatalogEntry",
    "RouterModelCatalogGroup",
    "RouterModelCost",
    "RouterModelExecutionConfig",
    "benchmark_replay_cost_expression",
    "built_in_router_model_catalog_entries",
    "cached_rate",
    "catalog_document",
    "delete_custom_router_model",
    "fresh_rate",
    "initial_router_configuration",
    "list_router_model_catalog",
    "normalize_model_provider_bindings",
    "normalize_provider_name",
    "normalize_router_model_thinking_level",
    "provider_for_model",
    "provider_label",
    "provider_min_cache_tokens",
    "model_offering_execution_configs",
    "router_model_execution_configs",
    "router_model_suggestions_document",
    "router_model_ids",
    "router_model_thinking_level_alias_rank",
    "upsert_custom_router_model",
]

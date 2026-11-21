"""Read-side queries and provider binding resolution for router models."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from .execution import execution_config_from_entry
from .gateway_prices import (
    configs_with_live_gateway_prices,
    entries_with_live_gateway_prices,
)
from .groups import groups_from_entries
from .loader import (
    built_in_router_model_catalog_entries,
    built_in_router_model_offerings,
    catalog_document,
    provider_for_model,
)
from .persistence import (
    catalog_ids_select,
    catalog_records_for_model_ids,
    catalog_select,
    entry_from_record,
)
from .providers import normalize_provider_name, provider_label
from .types import RouterModelCatalogGroup, RouterModelExecutionConfig


async def list_router_model_catalog(
    session: AsyncSession,
    *,
    organization_id: str | None = None,
) -> tuple[RouterModelCatalogGroup, ...]:
    entries = list(built_in_router_model_offerings())
    if organization_id is not None:
        records = list(await session.scalars(catalog_select(organization_id)))
        entries.extend(entry_from_record(record) for record in records)
    return groups_from_entries(await entries_with_live_gateway_prices(tuple(entries)))


async def router_model_ids(
    session: AsyncSession,
    *,
    organization_id: str | None = None,
) -> frozenset[str]:
    model_ids = {entry.id for entry in built_in_router_model_catalog_entries()}
    if organization_id is not None:
        result = await session.scalars(catalog_ids_select(organization_id))
        model_ids.update(result)
    return frozenset(model_ids)


async def router_model_execution_configs(
    session: AsyncSession,
    models: Sequence[str],
    *,
    organization_id: str | None = None,
    model_providers: Mapping[str, str] | None = None,
) -> dict[str, RouterModelExecutionConfig]:
    normalized = tuple(
        dict.fromkeys(model.strip() for model in models if model.strip())
    )
    if not normalized:
        return {}
    requested = set(normalized)
    selected_providers = await normalize_model_provider_bindings(
        session,
        normalized,
        organization_id=organization_id,
        model_providers=model_providers,
        ignore_unavailable_bindings=True,
    )
    configs = {
        entry.id: execution_config_from_entry(entry)
        for entry in built_in_router_model_offerings()
        if entry.id in requested and selected_providers.get(entry.id) == entry.provider
    }
    built_in_model_ids = {model.id for model in catalog_document().models}
    legacy_records = await catalog_records_for_model_ids(
        session,
        tuple(
            model_id
            for model_id in normalized
            if model_id not in configs and model_id not in built_in_model_ids
        ),
        organization_id=None,
    )
    configs.update(
        (record.id, execution_config_from_entry(entry_from_record(record)))
        for record in legacy_records.values()
    )
    if organization_id is not None:
        records = await catalog_records_for_model_ids(
            session,
            normalized,
            organization_id=organization_id,
        )
        configs.update(
            (record.id, execution_config_from_entry(entry_from_record(record)))
            for record in records.values()
        )
    return await configs_with_live_gateway_prices(configs)


def model_offering_execution_configs(
    models: Sequence[str], providers: Sequence[str]
) -> dict[str, dict[str, RouterModelExecutionConfig]]:
    """Model -> each of ``providers`` with a built-in offering of it -> that
    offering's execution config, in ``providers`` order."""
    requested = set(models)
    offerings = {
        (entry.id, entry.provider): entry
        for entry in built_in_router_model_offerings()
        if entry.id in requested
    }
    configs: dict[str, dict[str, RouterModelExecutionConfig]] = {}
    for model in dict.fromkeys(models):
        for provider in providers:
            entry = offerings.get((model, provider))
            if entry is not None:
                configs.setdefault(model, {})[provider] = execution_config_from_entry(
                    entry
                )
    return configs


async def normalize_model_provider_bindings(
    session: AsyncSession,
    models: Sequence[str],
    *,
    organization_id: str | None,
    model_providers: Mapping[str, str] | None,
    ignore_unavailable_bindings: bool = False,
) -> dict[str, str]:
    normalized_models = tuple(dict.fromkeys(model.strip() for model in models))
    configured = model_providers or {}
    if model_providers is not None and set(configured) != set(normalized_models):
        raise ValueError(
            "Model providers must contain exactly the router's enabled models."
        )
    built_in_defaults = {
        model.id: normalize_provider_name(model.default_provider)
        for model in catalog_document().models
    }
    custom_records = (
        await catalog_records_for_model_ids(
            session,
            tuple(
                model_id
                for model_id in normalized_models
                if model_id not in built_in_defaults
            ),
            organization_id=organization_id,
        )
        if organization_id is not None
        else {}
    )
    bindings: dict[str, str] = {}
    available = {
        (entry.id, entry.provider) for entry in built_in_router_model_offerings()
    }
    for model_id in normalized_models:
        custom_record = custom_records.get(model_id)
        default_provider = (
            normalize_provider_name(custom_record.provider)
            if custom_record is not None
            else built_in_defaults.get(model_id, provider_for_model(model_id))
        )
        provider = normalize_provider_name(configured.get(model_id) or default_provider)
        if custom_record is not None:
            if provider != default_provider:
                raise ValueError(
                    f"Custom router model {model_id!r} is only available through "
                    f"{provider_label(default_provider)}."
                )
        elif model_id in built_in_defaults and (model_id, provider) not in available:
            # Resolve passes ignore_unavailable_bindings=True so drifted bindings
            # are excluded from routable_models instead of failing the request.
            # Create/update paths pass False to validate user-supplied bindings.
            if ignore_unavailable_bindings:
                continue
            raise ValueError(
                f"Router model {model_id!r} is not available through "
                f"{provider_label(provider)}."
            )
        bindings[model_id] = provider
    return bindings

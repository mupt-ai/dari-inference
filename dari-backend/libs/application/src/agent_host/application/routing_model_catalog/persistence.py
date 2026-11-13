"""Database persistence for router model catalog entries."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
import dataclasses

from sqlalchemy import delete, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import ModelRouter, ModelRouterEnabledModel, OrganizationCredential
from agent_host.db import RoutingModelCatalogEntry as RoutingModelCatalogRecord

from ..custom_router_config import CustomRouterConfig, RouterRoleModels
from .groups import groups_from_entries
from .loader import built_in_router_model_catalog_entries
from .providers import is_builtin_provider, provider_label
from .types import RouterModelCatalogEntry, RouterModelCatalogGroup, RouterModelCost
from .validation import (
    normalize_catalog_entries,
    normalize_supported_thinking_levels,
)


async def upsert_custom_router_model(
    session: AsyncSession,
    organization_id: str,
    model: RouterModelCatalogEntry,
) -> RouterModelCatalogGroup:
    entry = normalize_catalog_entries(
        (model,), organization_id=organization_id, require_base_url=True
    )[0]
    if is_builtin_provider(entry.provider):
        raise ValueError(
            f"Custom router provider {entry.provider!r} conflicts with a built-in provider."
        )
    await lock_catalog_model_ids(session, (entry.id,))
    await lock_catalog_provider(session, organization_id, entry.provider)
    if entry.id in {model.id for model in built_in_router_model_catalog_entries()}:
        raise ValueError(f"Router model {entry.id!r} is already defined.")
    existing = await session.scalar(
        select(RoutingModelCatalogRecord).where(
            RoutingModelCatalogRecord.organization_id == organization_id,
            RoutingModelCatalogRecord.id == entry.id,
        )
    )
    await require_active_credential(
        session,
        organization_id=organization_id,
        credential_id=entry.credential_id,
        allow_legacy_binding=(
            existing is not None
            and existing.provider == entry.provider
            and existing.credential_id == entry.credential_id
        ),
    )
    now = datetime.now(tz=UTC)
    await sync_provider_credential(
        session,
        organization_id=organization_id,
        entry=entry,
        existing=existing,
        now=now,
    )
    effective_entry = entry
    if existing is None:
        session.add(record_from_entry(entry, now=now))
    else:
        effective_entry = entry_with_existing_metadata(entry, existing)
        update_record(existing, effective_entry, now=now)
    await session.commit()
    return groups_from_entries((effective_entry,))[0]


async def delete_custom_router_model(
    session: AsyncSession,
    organization_id: str,
    model_id: str,
) -> bool:
    normalized = model_id.strip()
    if not normalized:
        raise ValueError("Custom router model id is required.")
    await lock_catalog_model_ids(session, (normalized,))
    record = await session.scalar(
        select(RoutingModelCatalogRecord).where(
            RoutingModelCatalogRecord.organization_id == organization_id,
            RoutingModelCatalogRecord.id == normalized,
        )
    )
    if record is None:
        return False
    org_router_ids = select(ModelRouter.id).where(
        ModelRouter.organization_id == organization_id
    )
    await session.execute(
        delete(ModelRouterEnabledModel).where(
            ModelRouterEnabledModel.model_id == normalized,
            ModelRouterEnabledModel.router_id.in_(org_router_ids),
        )
    )
    await _remove_deleted_custom_model_from_router_configs(
        session,
        organization_id=organization_id,
        model_id=normalized,
        updated_at=datetime.now(tz=UTC),
    )
    await session.delete(record)
    await session.commit()
    return True


async def _remove_deleted_custom_model_from_router_configs(
    session: AsyncSession,
    *,
    organization_id: str,
    model_id: str,
    updated_at: datetime,
) -> None:
    result = await session.scalars(
        select(ModelRouter).where(
            ModelRouter.organization_id == organization_id,
            or_(
                ModelRouter.custom_config_json.is_not(None),
                ModelRouter.role_models.is_not(None),
            ),
        )
    )
    for router in result:
        config = CustomRouterConfig.from_storage(router.custom_config_json)
        next_config = config.without_model(model_id) if config is not None else None
        role_models = RouterRoleModels.from_storage(router.role_models)
        next_role_models = (
            role_models.without_model(model_id) if role_models is not None else None
        )
        if next_config == config and next_role_models == role_models:
            continue
        router.updated_at = updated_at
        router.custom_config_json = (
            next_config.to_json() if next_config is not None else None
        )
        if next_config is None and router.routing_strategy == "custom":
            router.routing_strategy = "dari"
        router.role_models = (
            next_role_models.to_storage() if next_role_models is not None else None
        )


async def lock_catalog_model_ids(
    session: AsyncSession,
    model_ids: Iterable[str],
) -> None:
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for model_id in sorted(set(model_ids)):
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:model_id))"),
            {"model_id": model_id},
        )


async def lock_catalog_provider(
    session: AsyncSession,
    organization_id: str,
    provider: str,
) -> None:
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:provider_key))"),
        {"provider_key": f"router-model-provider:{organization_id}:{provider}"},
    )


async def require_active_credential(
    session: AsyncSession,
    *,
    organization_id: str,
    credential_id: str | None,
    allow_legacy_binding: bool,
) -> None:
    if credential_id is None:
        raise ValueError("Custom router models require a credential_id.")
    credential = await session.scalar(
        select(OrganizationCredential).where(
            OrganizationCredential.organization_id == organization_id,
            OrganizationCredential.id == credential_id,
            OrganizationCredential.deleted_at.is_(None),
        )
    )
    if credential is None:
        raise ValueError(f"Unknown credential {credential_id!r}.")
    if credential.provider is None and not allow_legacy_binding:
        raise ValueError(f"Credential {credential_id!r} is not a provider credential.")


async def sync_provider_credential(
    session: AsyncSession,
    *,
    organization_id: str,
    entry: RouterModelCatalogEntry,
    existing: RoutingModelCatalogRecord | None,
    now: datetime,
) -> None:
    mismatched = list(
        await session.scalars(
            select(RoutingModelCatalogRecord).where(
                RoutingModelCatalogRecord.organization_id == organization_id,
                RoutingModelCatalogRecord.provider == entry.provider,
                RoutingModelCatalogRecord.id != entry.id,
                RoutingModelCatalogRecord.credential_id.is_distinct_from(
                    entry.credential_id
                ),
            )
        )
    )
    if not mismatched:
        return
    if existing is None or existing.credential_id == entry.credential_id:
        raise ValueError(
            f"Custom provider {entry.provider!r} already uses credential {mismatched[0].credential_id!r}."
        )
    for record in mismatched:
        record.credential_id = entry.credential_id
        record.updated_at = now


def catalog_select(organization_id: str):
    return (
        select(RoutingModelCatalogRecord)
        .where(RoutingModelCatalogRecord.organization_id == organization_id)
        .order_by(
            RoutingModelCatalogRecord.provider.asc(),
            RoutingModelCatalogRecord.id.asc(),
        )
    )


def catalog_ids_select(organization_id: str):
    return select(RoutingModelCatalogRecord.id).where(
        RoutingModelCatalogRecord.organization_id == organization_id
    )


async def catalog_records_for_model_ids(
    session: AsyncSession,
    model_ids: Sequence[str],
    *,
    organization_id: str | None,
) -> dict[str, RoutingModelCatalogRecord]:
    stmt = select(RoutingModelCatalogRecord).where(
        RoutingModelCatalogRecord.id.in_(model_ids),
        RoutingModelCatalogRecord.organization_id == organization_id,
    )
    records = list(await session.scalars(stmt))
    return {record.id: record for record in records}


def record_from_entry(
    entry: RouterModelCatalogEntry, *, now: datetime
) -> RoutingModelCatalogRecord:
    return RoutingModelCatalogRecord(
        catalog_entry_id=catalog_entry_id(entry),
        id=entry.id,
        organization_id=entry.organization_id,
        provider=entry.provider,
        provider_label=entry.provider_label,
        display_name=entry.display_name,
        native_model_id=entry.native_model_id,
        base_url=entry.base_url,
        credential_id=entry.credential_id,
        api=entry.api,
        context_window=entry.context_window,
        supported_thinking_levels=(
            list(entry.supported_thinking_levels)
            if entry.supported_thinking_levels is not None
            else None
        ),
        supports_managed_key=entry.supports_managed_key,
        input_cost_per_mtok=entry.cost.input,
        output_cost_per_mtok=entry.cost.output,
        cached_input_cost_per_mtok=entry.cost.cached_input,
        cache_write_cost_per_mtok=entry.cost.cache_write,
        created_at=now,
        updated_at=now,
    )


def catalog_entry_id(entry: RouterModelCatalogEntry) -> str:
    if entry.organization_id is None:
        return entry.id
    return f"{entry.organization_id}:{entry.id}"


def entry_with_existing_metadata(
    entry: RouterModelCatalogEntry, record: RoutingModelCatalogRecord
) -> RouterModelCatalogEntry:
    return dataclasses.replace(
        entry,
        provider_label=_preserved_provider_label(entry, record),
        native_model_id=entry.native_model_id or record.native_model_id,
        base_url=entry.base_url or record.base_url,
        credential_id=entry.credential_id or record.credential_id,
        api=entry.api or record.api,
        context_window=entry.context_window or record.context_window,
        supported_thinking_levels=entry.supported_thinking_levels,
        supports_managed_key=_preserved_supports_managed_key(entry, record),
        cost=RouterModelCost(
            input=entry.cost.input,
            output=entry.cost.output,
            cached_input=(
                entry.cost.cached_input
                if entry.cost.cached_input_set
                else record.cached_input_cost_per_mtok
            ),
            cache_write=(
                entry.cost.cache_write
                if entry.cost.cache_write_set
                else record.cache_write_cost_per_mtok
            ),
        ),
    )


def _preserved_provider_label(
    entry: RouterModelCatalogEntry, record: RoutingModelCatalogRecord
) -> str | None:
    if record.provider_label and entry.provider_label == provider_label(entry.provider):
        return record.provider_label
    return entry.provider_label


def _preserved_supports_managed_key(
    entry: RouterModelCatalogEntry, record: RoutingModelCatalogRecord
) -> bool:
    if record.supports_managed_key is False and entry.supports_managed_key is True:
        return False
    return entry.supports_managed_key


def update_record(
    record: RoutingModelCatalogRecord,
    entry: RouterModelCatalogEntry,
    *,
    now: datetime,
) -> None:
    record.organization_id = entry.organization_id
    record.provider = entry.provider
    record.provider_label = entry.provider_label
    record.display_name = entry.display_name
    record.native_model_id = entry.native_model_id
    record.base_url = entry.base_url
    record.credential_id = entry.credential_id
    record.api = entry.api
    record.context_window = entry.context_window
    record.supported_thinking_levels = (
        list(entry.supported_thinking_levels)
        if entry.supported_thinking_levels is not None
        else None
    )
    record.supports_managed_key = entry.supports_managed_key
    record.input_cost_per_mtok = entry.cost.input
    record.output_cost_per_mtok = entry.cost.output
    record.cached_input_cost_per_mtok = entry.cost.cached_input
    record.cache_write_cost_per_mtok = entry.cost.cache_write
    record.updated_at = now


def entry_from_record(record: RoutingModelCatalogRecord) -> RouterModelCatalogEntry:
    return RouterModelCatalogEntry(
        id=record.id,
        provider=record.provider,
        provider_label=record.provider_label,
        display_name=record.display_name,
        native_model_id=record.native_model_id,
        base_url=record.base_url,
        credential_id=record.credential_id,
        api=record.api,
        context_window=record.context_window,
        supported_thinking_levels=normalize_supported_thinking_levels(
            record.supported_thinking_levels,
            label=f"router model {record.id!r} supported_thinking_levels",
        ),
        supports_managed_key=record.supports_managed_key,
        organization_id=record.organization_id,
        cost=RouterModelCost(
            input=record.input_cost_per_mtok,
            output=record.output_cost_per_mtok,
            cached_input=record.cached_input_cost_per_mtok,
            cache_write=record.cache_write_cost_per_mtok,
        ),
    )

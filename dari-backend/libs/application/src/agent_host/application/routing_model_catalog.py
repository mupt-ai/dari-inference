"""Persistent router model catalog helpers."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime
import re
from urllib.parse import urlparse

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts.helpers.numbers import (
    normalize_nonnegative_float,
    normalize_optional_nonnegative_float,
    normalize_optional_positive_int,
)
from agent_host.db import ModelRouter, ModelRouterEnabledModel, OrganizationCredential
from agent_host.db import RoutingModelCatalogEntry as RoutingModelCatalogRecord

from .custom_router_config import CustomRouterConfig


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


@dataclass(frozen=True, slots=True)
class RouterModelCatalogEntry:
    id: str
    provider: str
    display_name: str
    cost: RouterModelCost
    provider_label: str | None = None
    native_model_id: str | None = None
    base_url: str | None = None
    credential_id: str | None = None
    api: str | None = None
    context_window: int | None = None
    supports_managed_key: bool = True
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
    supports_managed_key: bool
    credential_id: str | None = None


KNOWN_PROVIDER_LABELS: dict[str, str] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "fireworks": "Fireworks",
}

OPENAI_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_BASE_URL = "https://api.anthropic.com"
FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1"
_PROVIDER_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,119}$")


def provider_label(provider: str) -> str:
    normalized = provider.strip().lower()
    if normalized in KNOWN_PROVIDER_LABELS:
        return KNOWN_PROVIDER_LABELS[normalized]
    return (
        " ".join(part.capitalize() for part in re.split(r"[-_.]+", normalized) if part)
        or normalized
    )


def _short_model_name(model_id: str) -> str:
    slash = model_id.find("/")
    return model_id if slash == -1 else model_id[slash + 1 :]


def _model(
    provider: str,
    model_id: str,
    input_cost: float,
    output_cost: float,
    *,
    cached_input_cost: float | None = None,
    cache_write_cost: float | None = None,
    display_name: str | None = None,
    native_model_id: str | None = None,
    base_url: str | None = None,
    api: str | None = None,
    context_window: int | None = None,
    supports_managed_key: bool = True,
) -> RouterModelCatalogEntry:
    return RouterModelCatalogEntry(
        id=model_id,
        provider=provider,
        provider_label=provider_label(provider),
        display_name=display_name or _short_model_name(model_id),
        native_model_id=native_model_id,
        base_url=base_url,
        api=api,
        context_window=context_window,
        supports_managed_key=supports_managed_key,
        cost=RouterModelCost(
            input=input_cost,
            output=output_cost,
            cached_input=cached_input_cost,
            cache_write=cache_write_cost,
        ),
    )


# Seed data for new deployments. Runtime reads the persisted catalog table; this
# constant only gives migrations and sqlite test/dev bootstrap the pre-existing
# model list.
DEFAULT_ROUTER_MODEL_CATALOG_GROUPS: tuple[RouterModelCatalogGroup, ...] = (
    # Cached rates verified against provider price lists and the pi-ai
    # registry. gpt-5.5-pro has no prompt caching, so its cached rate stays
    # None (bills at input rate).
    RouterModelCatalogGroup(
        provider="openai",
        provider_label="OpenAI",
        models=(
            _model("openai", "openai/gpt-5.5-pro", 30, 180),
            _model(
                "openai",
                "openai/gpt-5.5",
                5,
                30,
                cached_input_cost=0.5,
                cache_write_cost=0,
            ),
            _model(
                "openai",
                "openai/gpt-4.1-mini",
                0.4,
                1.6,
                cached_input_cost=0.1,
                cache_write_cost=0,
            ),
            _model(
                "openai", "openai/o3", 2, 8, cached_input_cost=0.5, cache_write_cost=0
            ),
            _model(
                "openai",
                "openai/o4-mini",
                1.1,
                4.4,
                cached_input_cost=0.275,
                cache_write_cost=0,
            ),
            _model(
                "openai",
                "openai/gpt-5.4-mini",
                0.75,
                4.5,
                cached_input_cost=0.075,
                cache_write_cost=0,
            ),
            _model(
                "openai",
                "openai/gpt-5.4-nano",
                0.2,
                1.25,
                cached_input_cost=0.02,
                cache_write_cost=0,
            ),
        ),
    ),
    # Anthropic cache writes seed the 5-minute-TTL premium (1.25x input);
    # 1-hour writes are knowingly under-billed until pi-ai exposes TTLs.
    RouterModelCatalogGroup(
        provider="anthropic",
        provider_label="Anthropic",
        models=(
            _model(
                "anthropic",
                "anthropic/claude-fable-5",
                10,
                50,
                cached_input_cost=1,
                cache_write_cost=12.5,
                context_window=1_000_000,
            ),
            _model(
                "anthropic",
                "anthropic/claude-opus-4-8",
                5,
                25,
                cached_input_cost=0.5,
                cache_write_cost=6.25,
            ),
            _model(
                "anthropic",
                "anthropic/claude-sonnet-4-6",
                3,
                15,
                cached_input_cost=0.3,
                cache_write_cost=3.75,
            ),
            _model(
                "anthropic",
                "anthropic/claude-haiku-4-5",
                1,
                5,
                cached_input_cost=0.1,
                cache_write_cost=1.25,
            ),
        ),
    ),
    RouterModelCatalogGroup(
        provider="fireworks",
        provider_label="Fireworks",
        models=(
            _model(
                "fireworks",
                "fireworks/deepseek-ai/DeepSeek-V4-Pro",
                1.74,
                3.48,
                cached_input_cost=0.145,
                cache_write_cost=0,
                display_name="DeepSeek V4 Pro",
                native_model_id="accounts/fireworks/models/deepseek-v4-pro",
                base_url=FIREWORKS_BASE_URL,
                api="openai-completions",
                context_window=131_000,
            ),
            _model(
                "fireworks",
                "fireworks/deepseek-ai/DeepSeek-V4-Flash",
                0.14,
                0.28,
                cached_input_cost=0.03,
                cache_write_cost=0,
                display_name="DeepSeek V4 Flash",
                native_model_id="accounts/fireworks/models/deepseek-v4-flash",
                base_url=FIREWORKS_BASE_URL,
                api="openai-completions",
                context_window=131_000,
            ),
            _model(
                "fireworks",
                "fireworks/zai-org/GLM-5.2",
                1.4,
                4.4,
                cached_input_cost=0.14,
                cache_write_cost=0,
                display_name="GLM 5.2",
                native_model_id="accounts/fireworks/models/glm-5p2",
                base_url=FIREWORKS_BASE_URL,
                api="openai-completions",
                context_window=131_000,
            ),
            _model(
                "fireworks",
                "fireworks/nvidia/Nemotron-120B-A12B",
                0.3,
                0.75,
                # Not on the Fireworks price page; their documented default is
                # a 50% cached-input discount for all text models.
                cached_input_cost=0.15,
                cache_write_cost=0,
                display_name="Nemotron Super",
                native_model_id="accounts/fireworks/models/nemotron-120b-a12b",
                base_url=FIREWORKS_BASE_URL,
                api="openai-completions",
                context_window=202_000,
            ),
        ),
    ),
)


def default_router_model_catalog_entries() -> tuple[RouterModelCatalogEntry, ...]:
    return tuple(
        model for group in DEFAULT_ROUTER_MODEL_CATALOG_GROUPS for model in group.models
    )


def provider_for_model(model: str) -> str:
    normalized = model.strip()
    slash = normalized.find("/")
    if slash <= 0:
        raise ValueError(f"Unsupported routing model {model!r}.")
    provider = normalized[:slash].lower()
    _validate_provider_name(provider, label="model provider")
    return provider


def normalize_provider_name(provider: str) -> str:
    name = provider.strip().lower()
    _validate_provider_name(name, label="Routing provider")
    return name


async def bootstrap_default_router_model_catalog(session: AsyncSession) -> bool:
    """Seed the persisted catalog when a DB has no global model rows."""
    count = await session.scalar(
        select(func.count())
        .select_from(RoutingModelCatalogRecord)
        .where(RoutingModelCatalogRecord.organization_id.is_(None))
    )
    if count:
        return False
    now = datetime.now(tz=UTC)
    session.add_all(
        _record_from_entry(model, now=now)
        for model in default_router_model_catalog_entries()
    )
    await session.flush()
    return True


async def list_router_model_catalog(
    session: AsyncSession,
    *,
    organization_id: str | None = None,
) -> tuple[RouterModelCatalogGroup, ...]:
    records = list(await session.scalars(_catalog_select(organization_id)))
    return _groups_from_records(records)


async def router_model_ids(
    session: AsyncSession,
    *,
    organization_id: str | None = None,
) -> frozenset[str]:
    result = await session.scalars(_catalog_ids_select(organization_id))
    return frozenset(result)


async def router_model_execution_configs(
    session: AsyncSession,
    models: Sequence[str],
    *,
    organization_id: str | None = None,
) -> dict[str, RouterModelExecutionConfig]:
    normalized = tuple(
        dict.fromkeys(model.strip() for model in models if model.strip())
    )
    if not normalized:
        return {}
    records = await _catalog_records_for_model_ids(
        session,
        normalized,
        organization_id=organization_id,
    )
    return {
        record.id: RouterModelExecutionConfig(
            provider=record.provider,
            native_model_id=_execution_native_model_id(record),
            api=record.api or _default_api(record.provider),
            base_url=record.base_url or _default_base_url(record.provider),
            context_window=record.context_window,
            cost=RouterModelCost(
                input=record.input_cost_per_mtok,
                output=record.output_cost_per_mtok,
                cached_input=record.cached_input_cost_per_mtok,
                cache_write=record.cache_write_cost_per_mtok,
            ),
            supports_managed_key=record.supports_managed_key,
            credential_id=record.credential_id,
        )
        for record in records.values()
    }


async def replace_router_model_catalog(
    session: AsyncSession,
    models: Iterable[RouterModelCatalogEntry],
) -> tuple[RouterModelCatalogGroup, ...]:
    entries = _normalize_catalog_entries(models, organization_id=None)
    entries_by_id = {entry.id: entry for entry in entries}
    await _lock_catalog_model_ids(session, entries_by_id)
    scoped_collisions = await session.scalars(
        select(RoutingModelCatalogRecord).where(
            RoutingModelCatalogRecord.id.in_(tuple(entries_by_id)),
            RoutingModelCatalogRecord.organization_id.is_not(None),
        )
    )
    colliding_record = next(iter(scoped_collisions), None)
    if colliding_record is not None:
        raise ValueError(f"Router model {colliding_record.id!r} is already defined.")

    existing_result = await session.scalars(_catalog_select(None, global_only=True))
    existing_records = {record.id: record for record in existing_result}
    removed_ids = frozenset(existing_records) - frozenset(entries_by_id)

    if removed_ids:
        await session.execute(
            delete(ModelRouterEnabledModel).where(
                ModelRouterEnabledModel.model_id.in_(removed_ids)
            )
        )
        await session.execute(
            delete(RoutingModelCatalogRecord).where(
                RoutingModelCatalogRecord.organization_id.is_(None),
                RoutingModelCatalogRecord.id.in_(removed_ids),
            )
        )

    now = datetime.now(tz=UTC)
    for entry in entries:
        record = existing_records.get(entry.id)
        effective_entry = (
            entry if record is None else _entry_with_existing_metadata(entry, record)
        )
        _validate_platform_execution_metadata(effective_entry)
        if record is None:
            session.add(_record_from_entry(effective_entry, now=now))
            continue
        _update_record(record, effective_entry, now=now)

    await session.commit()
    return await list_router_model_catalog(session)


async def upsert_custom_router_model(
    session: AsyncSession,
    organization_id: str,
    model: RouterModelCatalogEntry,
) -> RouterModelCatalogGroup:
    entry = _normalize_catalog_entries(
        (model,), organization_id=organization_id, require_base_url=True
    )[0]
    if entry.provider in KNOWN_PROVIDER_LABELS:
        raise ValueError(
            f"Custom router provider {entry.provider!r} conflicts with a built-in provider."
        )
    await _lock_catalog_model_ids(session, (entry.id,))
    await _lock_catalog_provider(session, organization_id, entry.provider)
    global_record = await session.scalar(
        select(RoutingModelCatalogRecord).where(
            RoutingModelCatalogRecord.organization_id.is_(None),
            RoutingModelCatalogRecord.id == entry.id,
        )
    )
    if global_record is not None:
        raise ValueError(f"Router model {entry.id!r} is already defined.")
    await _require_active_credential(
        session, organization_id=organization_id, credential_id=entry.credential_id
    )
    existing = await session.scalar(
        select(RoutingModelCatalogRecord).where(
            RoutingModelCatalogRecord.organization_id == organization_id,
            RoutingModelCatalogRecord.id == entry.id,
        )
    )
    now = datetime.now(tz=UTC)
    await _sync_provider_credential(
        session,
        organization_id=organization_id,
        entry=entry,
        existing=existing,
        now=now,
    )
    effective_entry = entry
    if existing is None:
        session.add(_record_from_entry(entry, now=now))
    else:
        effective_entry = _entry_with_existing_metadata(entry, existing)
        _update_record(existing, effective_entry, now=now)
    await session.commit()
    return _groups_from_entries((effective_entry,))[0]


async def delete_custom_router_model(
    session: AsyncSession,
    organization_id: str,
    model_id: str,
) -> bool:
    normalized = model_id.strip()
    if not normalized:
        raise ValueError("Custom router model id is required.")
    await _lock_catalog_model_ids(session, (normalized,))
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
            ModelRouter.custom_config_json.is_not(None),
        )
    )
    for router in result:
        config = CustomRouterConfig.from_storage(router.custom_config_json)
        if config is None:
            continue
        next_config = config.without_model(model_id)
        if next_config == config:
            continue
        router.updated_at = updated_at
        router.custom_config_json = (
            next_config.to_json() if next_config is not None else None
        )
        if next_config is None and router.routing_strategy == "custom":
            router.routing_strategy = "slm"


async def _lock_catalog_model_ids(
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


async def _lock_catalog_provider(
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


async def _require_active_credential(
    session: AsyncSession,
    *,
    organization_id: str,
    credential_id: str | None,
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


async def _sync_provider_credential(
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


def _catalog_select(
    organization_id: str | None,
    *,
    global_only: bool = False,
):
    stmt = select(RoutingModelCatalogRecord)
    if global_only:
        stmt = stmt.where(RoutingModelCatalogRecord.organization_id.is_(None))
    elif organization_id is not None:
        stmt = stmt.where(
            or_(
                RoutingModelCatalogRecord.organization_id.is_(None),
                RoutingModelCatalogRecord.organization_id == organization_id,
            )
        )
    else:
        stmt = stmt.where(RoutingModelCatalogRecord.organization_id.is_(None))
    return stmt.order_by(
        RoutingModelCatalogRecord.provider.asc(),
        RoutingModelCatalogRecord.organization_id.asc().nullsfirst(),
        RoutingModelCatalogRecord.id.asc(),
    )


def _catalog_ids_select(organization_id: str | None):
    stmt = select(RoutingModelCatalogRecord.id)
    if organization_id is not None:
        return stmt.where(
            or_(
                RoutingModelCatalogRecord.organization_id.is_(None),
                RoutingModelCatalogRecord.organization_id == organization_id,
            )
        )
    return stmt.where(RoutingModelCatalogRecord.organization_id.is_(None))


async def _catalog_records_for_model_ids(
    session: AsyncSession,
    model_ids: Sequence[str],
    *,
    organization_id: str | None,
) -> dict[str, RoutingModelCatalogRecord]:
    stmt = select(RoutingModelCatalogRecord).where(
        RoutingModelCatalogRecord.id.in_(model_ids)
    )
    if organization_id is not None:
        stmt = stmt.where(
            or_(
                RoutingModelCatalogRecord.organization_id.is_(None),
                RoutingModelCatalogRecord.organization_id == organization_id,
            )
        )
    else:
        stmt = stmt.where(RoutingModelCatalogRecord.organization_id.is_(None))
    records = list(await session.scalars(stmt))
    records_by_id: dict[str, RoutingModelCatalogRecord] = {}
    for record in sorted(
        records,
        key=lambda item: item.organization_id is not None,
    ):
        records_by_id[record.id] = record
    return records_by_id


def _record_from_entry(
    entry: RouterModelCatalogEntry, *, now: datetime
) -> RoutingModelCatalogRecord:
    return RoutingModelCatalogRecord(
        catalog_entry_id=_catalog_entry_id(entry),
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
        supports_managed_key=entry.supports_managed_key,
        input_cost_per_mtok=entry.cost.input,
        output_cost_per_mtok=entry.cost.output,
        cached_input_cost_per_mtok=entry.cost.cached_input,
        cache_write_cost_per_mtok=entry.cost.cache_write,
        created_at=now,
        updated_at=now,
    )


def _catalog_entry_id(entry: RouterModelCatalogEntry) -> str:
    if entry.organization_id is None:
        return entry.id
    return f"{entry.organization_id}:{entry.id}"


def _entry_with_existing_metadata(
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


def _update_record(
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
    record.supports_managed_key = entry.supports_managed_key
    record.input_cost_per_mtok = entry.cost.input
    record.output_cost_per_mtok = entry.cost.output
    record.cached_input_cost_per_mtok = entry.cost.cached_input
    record.cache_write_cost_per_mtok = entry.cost.cache_write
    record.updated_at = now


def _entry_from_record(record: RoutingModelCatalogRecord) -> RouterModelCatalogEntry:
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
        supports_managed_key=record.supports_managed_key,
        organization_id=record.organization_id,
        cost=RouterModelCost(
            input=record.input_cost_per_mtok,
            output=record.output_cost_per_mtok,
            cached_input=record.cached_input_cost_per_mtok,
            cache_write=record.cache_write_cost_per_mtok,
        ),
    )


def _groups_from_records(
    records: Sequence[RoutingModelCatalogRecord],
) -> tuple[RouterModelCatalogGroup, ...]:
    return _groups_from_entries(
        _entry_from_record(record)
        for record in sorted(records, key=lambda item: (item.provider, item.id))
    )


def _groups_from_entries(
    entries: Iterable[RouterModelCatalogEntry],
) -> tuple[RouterModelCatalogGroup, ...]:
    grouped: dict[str, list[RouterModelCatalogEntry]] = {}
    for entry in entries:
        grouped.setdefault(entry.provider, []).append(entry)
    return tuple(
        RouterModelCatalogGroup(
            provider=provider,
            provider_label=_provider_label_for_entries(provider, models),
            models=tuple(models),
            supports_managed_key=any(model.supports_managed_key for model in models),
            custom=all(model.custom for model in models),
        )
        for provider, models in grouped.items()
    )


def _provider_label_for_entries(
    provider: str, models: Sequence[RouterModelCatalogEntry]
) -> str:
    for model in models:
        if model.provider_label:
            return model.provider_label
    return provider_label(provider)


def _normalize_catalog_entries(
    models: Iterable[RouterModelCatalogEntry],
    *,
    organization_id: str | None,
    require_base_url: bool = False,
) -> tuple[RouterModelCatalogEntry, ...]:
    normalized: list[RouterModelCatalogEntry] = []
    seen: set[str] = set()
    for index, item in enumerate(models):
        model_id = _required_string(item.id, f"models[{index}].id")
        provider = _required_string(item.provider, f"models[{index}].provider").lower()
        _validate_provider_name(provider, label=f"models[{index}].provider")
        model_provider = provider_for_model(model_id)
        if model_provider != provider:
            raise ValueError(
                f"models[{index}].id must start with provider prefix {provider}/."
            )
        if model_id in seen:
            raise ValueError(f"Duplicate router model {model_id!r}.")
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
            "anthropic-messages",
        }:
            raise ValueError(
                f"models[{index}].api must be 'openai-completions', 'openai-responses', or 'anthropic-messages'."
            )
        if organization_id is not None and api is None:
            api = "openai-completions"
        seen.add(model_id)
        normalized.append(
            RouterModelCatalogEntry(
                id=model_id,
                provider=provider,
                provider_label=_optional_string(
                    item.provider_label, f"models[{index}].provider_label"
                )
                or provider_label(provider),
                display_name=display_name,
                native_model_id=native_model_id,
                base_url=base_url,
                credential_id=credential_id,
                api=api,
                context_window=normalize_optional_positive_int(
                    item.context_window, label=f"models[{index}].context_window"
                ),
                supports_managed_key=(
                    item.supports_managed_key if organization_id is None else False
                ),
                organization_id=organization_id,
                cost=RouterModelCost(
                    input=normalize_nonnegative_float(
                        item.cost.input, label=f"models[{index}].cost.input"
                    ),
                    output=normalize_nonnegative_float(
                        item.cost.output, label=f"models[{index}].cost.output"
                    ),
                    cached_input=normalize_optional_nonnegative_float(
                        item.cost.cached_input,
                        label=f"models[{index}].cost.cached_input",
                    ),
                    cache_write=normalize_optional_nonnegative_float(
                        item.cost.cache_write, label=f"models[{index}].cost.cache_write"
                    ),
                    cached_input_set=item.cost.cached_input_set,
                    cache_write_set=item.cost.cache_write_set,
                ),
            )
        )
    if not normalized:
        raise ValueError("At least one router model is required.")
    return tuple(normalized)


def _validate_platform_execution_metadata(entry: RouterModelCatalogEntry) -> None:
    if entry.provider == "fireworks" and entry.native_model_id is None:
        raise ValueError(f"Router model {entry.id!r} is missing native_model_id.")
    if _default_base_url(entry.provider) is None and entry.base_url is None:
        raise ValueError(f"Router model {entry.id!r} is missing base_url.")


def _execution_native_model_id(record: RoutingModelCatalogRecord) -> str:
    if record.native_model_id:
        return record.native_model_id
    if record.provider == "fireworks":
        raise ValueError(
            f"Fireworks router model {record.id!r} is missing native_model_id."
        )
    return _short_model_name(record.id)


def _default_api(provider: str) -> str:
    if provider == "openai":
        return "openai-responses"
    if provider == "anthropic":
        return "anthropic-messages"
    return "openai-completions"


def _default_base_url(provider: str) -> str | None:
    if provider == "openai":
        return OPENAI_BASE_URL
    if provider == "anthropic":
        return ANTHROPIC_BASE_URL
    if provider == "fireworks":
        return FIREWORKS_BASE_URL
    return None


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


def _validate_provider_name(value: str, *, label: str) -> None:
    if not _PROVIDER_PATTERN.fullmatch(value):
        raise ValueError(
            f"{label} must start with a lowercase letter and contain only lowercase letters, numbers, '.', '_', or '-'."
        )

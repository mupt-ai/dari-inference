"""Persistent router model catalog helpers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
import re
from types import MappingProxyType
from decimal import Decimal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, StrictInt
from sqlalchemy import case, delete, select, text
from sqlalchemy.sql import ColumnElement
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    DEFAULT_ROUTER_ALIAS,
    REASONING_EFFORT_VALUES,
    ROUTER_EVAL_IMPORTS_MAX_COUNT,
)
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
    deprecated: bool = False
    provider_label: str | None = None
    native_model_id: str | None = None
    base_url: str | None = None
    credential_id: str | None = None
    api: str | None = None
    context_window: int | None = None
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


KNOWN_PROVIDER_LABELS: dict[str, str] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "fireworks": "Fireworks",
    "meta": "Meta",
}
OPENAI_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_BASE_URL = "https://api.anthropic.com"
FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1"
_PROVIDER_PATTERN = re.compile(r"^[a-z][a-z0-9_.-]{0,119}$")
ROUTER_MODEL_CATALOG_PATH = (
    Path(__file__).resolve().parents[5] / "config" / "router-model-catalog.json"
)


class _CatalogCost(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None


class _CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    provider: str
    display_name: str
    deprecated: bool = False
    provider_label: str | None = None
    native_model_id: str | None = None
    base_url: str | None = None
    api: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    supported_thinking_levels: tuple[str, ...] | None = None
    default_thinking_level: str | None = None
    thinking_level_aliases: dict[str, str] | None = None
    average_output_tokens: dict[str, StrictInt] | None = None
    supports_managed_key: bool = True
    supports_fast_mode: bool = False
    cost: _CatalogCost
    fast_mode_cost: _CatalogCost | None = None


class _CatalogInitialRouter(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    alias: str
    name: str
    eval_ids: tuple[str, ...]
    enabled_models: tuple[str, ...]
    model_thinking_levels: dict[str, tuple[str, ...]]
    speculative_routing: bool = False
    primary_retries: StrictInt = 1
    model_fallback_enabled: bool = False
    fallback_requires_different_provider: bool = True
    personal_oauth_enabled: bool = True
    personal_oauth_fallback_enabled: bool = True
    eval_score_imputation: bool = False


class _CatalogFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    models: tuple[_CatalogModel, ...]
    initial_router: _CatalogInitialRouter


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


@lru_cache(maxsize=1)
def built_in_router_model_catalog_entries() -> tuple[RouterModelCatalogEntry, ...]:
    """Load and validate the deploy-versioned built-in model catalog."""
    document = _catalog_document()

    entries = tuple(
        RouterModelCatalogEntry(
            id=model.id,
            provider=model.provider,
            provider_label=model.provider_label,
            display_name=model.display_name,
            deprecated=model.deprecated,
            native_model_id=model.native_model_id,
            base_url=model.base_url,
            api=model.api,
            context_window=model.context_window,
            max_output_tokens=model.max_output_tokens,
            supported_thinking_levels=model.supported_thinking_levels,
            default_thinking_level=model.default_thinking_level,
            thinking_level_aliases=model.thinking_level_aliases,
            average_output_tokens=model.average_output_tokens,
            supports_managed_key=model.supports_managed_key,
            supports_fast_mode=model.supports_fast_mode,
            cost=RouterModelCost(
                input=model.cost.input,
                output=model.cost.output,
                cached_input=model.cost.cached_input,
                cache_write=model.cost.cache_write,
            ),
            fast_mode_cost=(
                RouterModelCost(
                    input=model.fast_mode_cost.input,
                    output=model.fast_mode_cost.output,
                    cached_input=model.fast_mode_cost.cached_input,
                    cache_write=model.fast_mode_cost.cache_write,
                )
                if model.fast_mode_cost is not None
                else None
            ),
        )
        for model in document.models
    )
    normalized = _normalize_catalog_entries(entries, organization_id=None)
    for entry in normalized:
        _validate_platform_execution_metadata(entry)
    return normalized


@lru_cache(maxsize=1)
def initial_router_configuration() -> InitialRouterConfiguration:
    """Load the deploy-versioned template for a new org's first router."""
    config = _catalog_document().initial_router
    catalog = {entry.id: entry for entry in built_in_router_model_catalog_entries()}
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
    if set(config.model_thinking_levels) != set(config.enabled_models):
        raise RuntimeError(
            "Default router thinking levels must cover exactly the enabled models."
        )
    for model_id in config.enabled_models:
        entry = catalog.get(model_id)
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


@lru_cache(maxsize=1)
def _catalog_document() -> _CatalogFile:
    try:
        return _CatalogFile.model_validate_json(
            ROUTER_MODEL_CATALOG_PATH.read_text(encoding="utf-8")
        )
    except Exception as exc:
        raise RuntimeError(
            f"Invalid router model catalog at {ROUTER_MODEL_CATALOG_PATH}: {exc}"
        ) from exc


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


async def list_router_model_catalog(
    session: AsyncSession,
    *,
    organization_id: str | None = None,
) -> tuple[RouterModelCatalogGroup, ...]:
    entries = list(built_in_router_model_catalog_entries())
    if organization_id is not None:
        records = list(await session.scalars(_catalog_select(organization_id)))
        entries.extend(_entry_from_record(record) for record in records)
    return _groups_from_entries(entries)


async def router_model_ids(
    session: AsyncSession,
    *,
    organization_id: str | None = None,
) -> frozenset[str]:
    model_ids = {entry.id for entry in built_in_router_model_catalog_entries()}
    if organization_id is not None:
        result = await session.scalars(_catalog_ids_select(organization_id))
        model_ids.update(result)
    return frozenset(model_ids)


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
    requested = set(normalized)
    configs = {
        entry.id: _execution_config_from_entry(entry)
        for entry in built_in_router_model_catalog_entries()
        if entry.id in requested
    }
    legacy_records = await _catalog_records_for_model_ids(
        session,
        tuple(model_id for model_id in normalized if model_id not in configs),
        organization_id=None,
    )
    configs.update(
        (record.id, _execution_config_from_entry(_entry_from_record(record)))
        for record in legacy_records.values()
    )
    if organization_id is not None:
        records = await _catalog_records_for_model_ids(
            session,
            normalized,
            organization_id=organization_id,
        )
        configs.update(
            (record.id, _execution_config_from_entry(_entry_from_record(record)))
            for record in records.values()
        )
    return configs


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
    if entry.id in {model.id for model in built_in_router_model_catalog_entries()}:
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


def _catalog_select(organization_id: str):
    return (
        select(RoutingModelCatalogRecord)
        .where(RoutingModelCatalogRecord.organization_id == organization_id)
        .order_by(
            RoutingModelCatalogRecord.provider.asc(),
            RoutingModelCatalogRecord.id.asc(),
        )
    )


def _catalog_ids_select(organization_id: str):
    return select(RoutingModelCatalogRecord.id).where(
        RoutingModelCatalogRecord.organization_id == organization_id
    )


async def _catalog_records_for_model_ids(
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
        supported_thinking_levels=_normalize_supported_thinking_levels(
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
        supported_levels = _normalize_supported_thinking_levels(
            item.supported_thinking_levels,
            label=f"models[{index}].supported_thinking_levels",
        )
        thinking_level_aliases = _normalize_thinking_level_aliases(
            item.thinking_level_aliases,
            supported_levels=supported_levels,
            label=f"models[{index}].thinking_level_aliases",
        )
        default_thinking_level = _normalize_default_thinking_level(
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
            _normalize_cost(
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
                deprecated=item.deprecated if organization_id is None else False,
                native_model_id=native_model_id,
                base_url=base_url,
                credential_id=credential_id,
                api=api,
                context_window=context_window,
                max_output_tokens=max_output_tokens,
                supported_thinking_levels=supported_levels,
                default_thinking_level=default_thinking_level,
                thinking_level_aliases=thinking_level_aliases,
                average_output_tokens=_normalize_average_output_tokens(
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
                cost=_normalize_cost(
                    item.cost,
                    label=f"models[{index}].cost",
                ),
            )
        )
    if not normalized:
        raise ValueError("At least one router model is required.")
    return tuple(normalized)


def _normalize_cost(cost: RouterModelCost, *, label: str) -> RouterModelCost:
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
    )


def _normalize_supported_thinking_levels(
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


def _normalize_average_output_tokens(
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


def _normalize_thinking_level_aliases(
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


def _normalize_default_thinking_level(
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


_MTOK = Decimal("1000000")
_OPENAI_MIN_CACHE_TOKENS = 1024


def cached_rate(cost: RouterModelCost) -> Decimal:
    """Per-token cost for cached input tokens (cached_input or fallback)."""
    value = cost.cached_input if cost.cached_input is not None else cost.input
    return Decimal(str(value))


def _cache_write_rate(cost: RouterModelCost) -> Decimal | None:
    value = cost.cache_write if cost.cache_write is not None else 0
    return Decimal(str(value)) if value > 0 else None


def provider_min_cache_tokens(model_id: str) -> int:
    """Provider minimum prompt tokens before cache-write pricing applies.

    Mirrors ``@mupt-ai/dari-router``\'s ``providerMinCacheTokens`` so pricing
    logic in both the runtime and the Python backfill stays in sync.
    """
    provider = model_id.partition("/")[0].lower()
    if provider in ("fireworks", "meta"):
        return 0
    if provider != "anthropic":
        return _OPENAI_MIN_CACHE_TOKENS
    native = model_id.partition("/")[2].lower()
    native = re.sub(r"(?<=\d)\.(?=\d)", "-", native)
    if any(kw in native for kw in ("opus-4-6", "opus-4-5", "haiku-4-5")):
        return 4096
    if "fable-5" in native:
        return 512
    return _OPENAI_MIN_CACHE_TOKENS


def fresh_rate(cost: RouterModelCost, *, model_id: str, prompt_tokens: int) -> Decimal:
    """Per-token cost for fresh (non-cached) prompt tokens.

    Uses the cache-write rate only when the provider minimum is met.
    """
    write = _cache_write_rate(cost)
    if write is not None and prompt_tokens >= provider_min_cache_tokens(model_id):
        return write
    return Decimal(str(cost.input))


def benchmark_replay_cost_expression(
    cost: RouterModelCost,
    model_id: str,
    warm_tokens_expr: ColumnElement[int],
    prompt_tokens_expr: ColumnElement[int],
    output_tokens_expr: ColumnElement[int],
) -> ColumnElement[Decimal]:
    """SQLAlchemy expression for the hypothetical benchmark cost of one turn.

    Composes the per-token rate helpers so SQL CTEs don't duplicate the
    pricing logic. The warm/cold classification (``warm_tokens_expr``) is
    provided by the caller since it depends on conversation replay state.
    """
    write_rate = _cache_write_rate(cost)
    if write_rate is not None:
        fresh_input_rate = case(
            (
                prompt_tokens_expr >= provider_min_cache_tokens(model_id),
                write_rate,
            ),
            else_=Decimal(str(cost.input)),
        )
    else:
        fresh_input_rate = Decimal(str(cost.input))
    return (
        warm_tokens_expr * cached_rate(cost)
        + (prompt_tokens_expr - warm_tokens_expr) * fresh_input_rate
        + output_tokens_expr * Decimal(str(cost.output))
    ) / _MTOK


def _validate_platform_execution_metadata(entry: RouterModelCatalogEntry) -> None:
    if entry.provider == "fireworks" and entry.native_model_id is None:
        raise ValueError(f"Router model {entry.id!r} is missing native_model_id.")
    if _default_base_url(entry.provider) is None and entry.base_url is None:
        raise ValueError(f"Router model {entry.id!r} is missing base_url.")
    if entry.context_window is None:
        raise ValueError(f"Router model {entry.id!r} is missing context_window.")
    if entry.average_output_tokens is None:
        raise ValueError(f"Router model {entry.id!r} is missing average_output_tokens.")
    if entry.default_thinking_level is None:
        raise ValueError(
            f"Router model {entry.id!r} is missing default_thinking_level."
        )


def _execution_config_from_entry(
    entry: RouterModelCatalogEntry,
) -> RouterModelExecutionConfig:
    return RouterModelExecutionConfig(
        provider=entry.provider,
        native_model_id=_execution_native_model_id(entry),
        api=entry.api or _default_api(entry.provider),
        base_url=entry.base_url or _default_base_url(entry.provider),
        context_window=entry.context_window,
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


def _execution_native_model_id(entry: RouterModelCatalogEntry) -> str:
    if entry.native_model_id:
        return entry.native_model_id
    if entry.provider == "fireworks":
        raise ValueError(
            f"Fireworks router model {entry.id!r} is missing native_model_id."
        )
    return _short_model_name(entry.id)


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

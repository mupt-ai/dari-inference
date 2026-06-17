"""Persistent router model catalog helpers."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import math

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.db import ModelRouterEnabledModel
from agent_host.db import RoutingModelCatalogEntry as RoutingModelCatalogRecord


@dataclass(frozen=True, slots=True)
class RouterModelCost:
    input: float
    output: float


@dataclass(frozen=True, slots=True)
class RouterModelCatalogEntry:
    id: str
    provider: str
    display_name: str
    cost: RouterModelCost


@dataclass(frozen=True, slots=True)
class RouterModelCatalogGroup:
    provider: str
    provider_label: str
    models: tuple[RouterModelCatalogEntry, ...]


KNOWN_PROVIDER_LABELS: dict[str, str] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "baseten": "Baseten",
}


def _short_model_name(model_id: str) -> str:
    slash = model_id.find("/")
    return model_id if slash == -1 else model_id[slash + 1 :]


def _model(
    provider: str, model_id: str, input_cost: float, output_cost: float
) -> RouterModelCatalogEntry:
    return RouterModelCatalogEntry(
        id=model_id,
        provider=provider,
        display_name=_short_model_name(model_id),
        cost=RouterModelCost(input=input_cost, output=output_cost),
    )


# Seed data for new deployments. Runtime reads the persisted catalog table; this
# constant only gives migrations and sqlite test/dev bootstrap the pre-existing
# model list.
DEFAULT_ROUTER_MODEL_CATALOG_GROUPS: tuple[RouterModelCatalogGroup, ...] = (
    RouterModelCatalogGroup(
        provider="openai",
        provider_label="OpenAI",
        models=(
            _model("openai", "openai/gpt-5.5-pro", 30, 180),
            _model("openai", "openai/gpt-5.5", 5, 30),
            _model("openai", "openai/gpt-4.1-mini", 0.4, 1.6),
            _model("openai", "openai/o3", 2, 8),
            _model("openai", "openai/o4-mini", 1.1, 4.4),
            _model("openai", "openai/gpt-5.4-mini", 0.75, 4.5),
            _model("openai", "openai/gpt-5.4-nano", 0.2, 1.25),
        ),
    ),
    RouterModelCatalogGroup(
        provider="anthropic",
        provider_label="Anthropic",
        models=(
            _model("anthropic", "anthropic/claude-opus-4-8", 5, 25),
            _model("anthropic", "anthropic/claude-sonnet-4-6", 3, 15),
            _model("anthropic", "anthropic/claude-haiku-4-5", 1, 5),
        ),
    ),
    RouterModelCatalogGroup(
        provider="baseten",
        provider_label="Baseten",
        models=(
            _model("baseten", "baseten/deepseek-ai/DeepSeek-V4-Pro", 1.74, 3.48),
            _model("baseten", "baseten/zai-org/GLM-5.2", 1.5, 4.5),
            _model("baseten", "baseten/zai-org/GLM-5.1", 1.3, 4.3),
            _model("baseten", "baseten/moonshotai/Kimi-K2.7-Code", 0.95, 4),
            _model("baseten", "baseten/moonshotai/Kimi-K2.6", 0.95, 4),
            _model(
                "baseten", "baseten/nvidia/NVIDIA-Nemotron-3-Ultra-550B-A55B", 0.6, 2.4
            ),
            _model("baseten", "baseten/nvidia/Nemotron-120B-A12B", 0.3, 0.75),
            _model("baseten", "baseten/openai/gpt-oss-120b", 0.1, 0.5),
        ),
    ),
)


def default_router_model_catalog_entries() -> tuple[RouterModelCatalogEntry, ...]:
    return tuple(
        model for group in DEFAULT_ROUTER_MODEL_CATALOG_GROUPS for model in group.models
    )


def provider_for_model(model: str) -> str:
    normalized = model.strip()
    if normalized.startswith("openai/"):
        return "openai"
    if normalized.startswith("anthropic/"):
        return "anthropic"
    if normalized.startswith("baseten/"):
        return "baseten"
    raise ValueError(f"Unsupported routing model {model!r}.")


def provider_label(provider: str) -> str:
    return KNOWN_PROVIDER_LABELS.get(provider, provider)


async def bootstrap_default_router_model_catalog(session: AsyncSession) -> bool:
    """Seed the persisted catalog when a freshly-created DB has no rows."""
    count = await session.scalar(
        select(func.count()).select_from(RoutingModelCatalogRecord)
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
) -> tuple[RouterModelCatalogGroup, ...]:
    records = list(await session.scalars(_catalog_select()))
    return _groups_from_records(records)


async def router_model_ids(session: AsyncSession) -> frozenset[str]:
    result = await session.scalars(select(RoutingModelCatalogRecord.id))
    return frozenset(result)


async def router_model_costs(
    session: AsyncSession, models: Sequence[str]
) -> dict[str, RouterModelCost]:
    normalized = tuple(
        dict.fromkeys(model.strip() for model in models if model.strip())
    )
    if not normalized:
        return {}
    result = await session.execute(
        select(
            RoutingModelCatalogRecord.id,
            RoutingModelCatalogRecord.input_cost_per_mtok,
            RoutingModelCatalogRecord.output_cost_per_mtok,
        ).where(RoutingModelCatalogRecord.id.in_(normalized))
    )
    return {
        model_id: RouterModelCost(input=input_cost, output=output_cost)
        for model_id, input_cost, output_cost in result.all()
    }


async def replace_router_model_catalog(
    session: AsyncSession,
    models: Iterable[RouterModelCatalogEntry],
) -> tuple[RouterModelCatalogGroup, ...]:
    entries = _normalize_catalog_entries(models)
    entries_by_id = {entry.id: entry for entry in entries}
    existing_result = await session.scalars(_catalog_select())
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
                RoutingModelCatalogRecord.id.in_(removed_ids)
            )
        )

    now = datetime.now(tz=UTC)
    for entry in entries:
        record = existing_records.get(entry.id)
        if record is None:
            session.add(_record_from_entry(entry, now=now))
            continue
        record.provider = entry.provider
        record.display_name = entry.display_name
        record.input_cost_per_mtok = entry.cost.input
        record.output_cost_per_mtok = entry.cost.output
        record.updated_at = now

    await session.commit()
    return await list_router_model_catalog(session)


def _catalog_select():
    return select(RoutingModelCatalogRecord).order_by(
        RoutingModelCatalogRecord.provider.asc(),
        RoutingModelCatalogRecord.id.asc(),
    )


def _record_from_entry(
    entry: RouterModelCatalogEntry, *, now: datetime
) -> RoutingModelCatalogRecord:
    return RoutingModelCatalogRecord(
        id=entry.id,
        provider=entry.provider,
        display_name=entry.display_name,
        input_cost_per_mtok=entry.cost.input,
        output_cost_per_mtok=entry.cost.output,
        created_at=now,
        updated_at=now,
    )


def _entry_from_record(record: RoutingModelCatalogRecord) -> RouterModelCatalogEntry:
    return RouterModelCatalogEntry(
        id=record.id,
        provider=record.provider,
        display_name=record.display_name,
        cost=RouterModelCost(
            input=record.input_cost_per_mtok,
            output=record.output_cost_per_mtok,
        ),
    )


def _groups_from_records(
    records: Sequence[RoutingModelCatalogRecord],
) -> tuple[RouterModelCatalogGroup, ...]:
    grouped: dict[str, list[RouterModelCatalogEntry]] = {}
    for record in sorted(records, key=lambda item: (item.provider, item.id)):
        grouped.setdefault(record.provider, []).append(_entry_from_record(record))
    return tuple(
        RouterModelCatalogGroup(
            provider=provider,
            provider_label=provider_label(provider),
            models=tuple(models),
        )
        for provider, models in grouped.items()
    )


def _normalize_catalog_entries(
    models: Iterable[RouterModelCatalogEntry],
) -> tuple[RouterModelCatalogEntry, ...]:
    normalized: list[RouterModelCatalogEntry] = []
    seen: set[str] = set()
    for index, item in enumerate(models):
        model_id = _required_string(item.id, f"models[{index}].id")
        provider = _required_string(item.provider, f"models[{index}].provider").lower()
        try:
            provider_for_model(model_id)
        except ValueError as exc:
            raise ValueError(
                f"models[{index}].id must start with one of: openai/, anthropic/, baseten/."
            ) from exc
        if model_id in seen:
            raise ValueError(f"Duplicate router model {model_id!r}.")
        display_name = _required_string(
            item.display_name, f"models[{index}].display_name"
        )
        seen.add(model_id)
        normalized.append(
            RouterModelCatalogEntry(
                id=model_id,
                provider=provider,
                display_name=display_name,
                cost=RouterModelCost(
                    input=_nonnegative_float(
                        item.cost.input, f"models[{index}].cost.input"
                    ),
                    output=_nonnegative_float(
                        item.cost.output, f"models[{index}].cost.output"
                    ),
                ),
            )
        )
    if not normalized:
        raise ValueError("At least one router model is required.")
    return tuple(normalized)


def _required_string(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value.strip()


def _nonnegative_float(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a non-negative number.")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{label} must be a non-negative number.")
    return number

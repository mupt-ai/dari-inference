"""Admin-managed public benchmark model alias mappings."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.application.errors import ExpectedUserError, UserInputError
from agent_host.application.routing_model_catalog import router_model_ids
from agent_host.contracts import REASONING_EFFORT_VALUES
from agent_host.db import PublicBenchmarkModelAlias
from agent_host.domain import generate_prefixed_id

from .label_matching import normalize_upstream_label
from .types import AliasMapping, PublicBenchmarkAlias

PUBLIC_BENCHMARK_SOURCE_IDS = frozenset({"artificial_analysis", "scale_ai", "vals_ai"})


class PublicBenchmarkAliasNotFoundError(LookupError, ExpectedUserError):
    """Raised when a public benchmark alias does not exist."""


class PublicBenchmarkAliasConflictError(RuntimeError, ExpectedUserError):
    """Raised when an alias would duplicate an existing upstream label mapping."""


@dataclass(frozen=True, slots=True)
class PublicBenchmarkAliasIndex:
    """All alias rows grouped for per-benchmark resolution."""

    source_wide: dict[str, dict[str, dict[str, str]]]
    eval_scoped: dict[tuple[str, str], dict[str, dict[str, str]]]


async def load_alias_index(session: AsyncSession) -> PublicBenchmarkAliasIndex:
    records = await session.scalars(select(PublicBenchmarkModelAlias))
    source_wide: dict[str, dict[str, dict[str, str]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    eval_scoped: dict[tuple[str, str], dict[str, dict[str, str]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    for record in records:
        if record.eval_id is None:
            source_wide[record.source_id][record.dari_model_slug][
                record.thinking_level
            ] = record.upstream_label
        else:
            eval_scoped[(record.source_id, record.eval_id)][record.dari_model_slug][
                record.thinking_level
            ] = record.upstream_label
    return PublicBenchmarkAliasIndex(
        source_wide={key: dict(value) for key, value in source_wide.items()},
        eval_scoped={key: dict(value) for key, value in eval_scoped.items()},
    )


def resolve_alias_mapping(
    index: PublicBenchmarkAliasIndex, *, source_id: str, eval_id: str
) -> AliasMapping:
    """Merge source-wide aliases with per-level eval-scoped overrides."""
    merged: dict[str, tuple[PublicBenchmarkAlias, ...]] = {}
    scoped = index.eval_scoped.get((source_id, eval_id), {})
    wide = index.source_wide.get(source_id, {})
    for slug in sorted(scoped.keys() | wide.keys()):
        aliases_by_level = dict(wide.get(slug, {}))
        aliases_by_level.update(scoped.get(slug, {}))
        merged[slug] = tuple(
            PublicBenchmarkAlias(label, thinking_level)
            for thinking_level, label in sorted(aliases_by_level.items())
        )
    return merged


async def list_public_benchmark_aliases(
    session: AsyncSession, *, source_id: str | None = None
) -> tuple[PublicBenchmarkModelAlias, ...]:
    query = select(PublicBenchmarkModelAlias).order_by(
        PublicBenchmarkModelAlias.source_id,
        PublicBenchmarkModelAlias.eval_id,
        PublicBenchmarkModelAlias.dari_model_slug,
        PublicBenchmarkModelAlias.thinking_level,
        PublicBenchmarkModelAlias.upstream_label,
    )
    if source_id is not None:
        query = query.where(PublicBenchmarkModelAlias.source_id == source_id)
    return tuple(await session.scalars(query))


async def create_public_benchmark_alias(
    session: AsyncSession,
    *,
    source_id: str,
    eval_id: str | None,
    upstream_label: str,
    dari_model_slug: str,
    notes: str | None,
    admin_user_id: str,
    thinking_level: str = "medium",
) -> PublicBenchmarkModelAlias:
    upstream_label = upstream_label.strip()
    await _validate_alias_fields(
        session,
        source_id=source_id,
        eval_id=eval_id,
        upstream_label=upstream_label,
        dari_model_slug=dari_model_slug,
        thinking_level=thinking_level,
    )
    await _ensure_no_label_overlap(
        session,
        source_id=source_id,
        eval_id=eval_id,
        upstream_label=upstream_label,
        exclude_id=None,
    )
    await _ensure_no_target_overlap(
        session,
        source_id=source_id,
        eval_id=eval_id,
        dari_model_slug=dari_model_slug,
        thinking_level=thinking_level,
        exclude_id=None,
    )
    now = datetime.now(tz=UTC)
    record = PublicBenchmarkModelAlias(
        id=generate_prefixed_id("pba"),
        source_id=source_id,
        eval_id=eval_id,
        upstream_label=upstream_label,
        dari_model_slug=dari_model_slug,
        thinking_level=thinking_level,
        notes=notes,
        created_by_user_id=admin_user_id,
        updated_by_user_id=admin_user_id,
        created_at=now,
        updated_at=now,
    )
    session.add(record)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise PublicBenchmarkAliasConflictError(
            "Public benchmark alias conflicts with an existing mapping."
        ) from exc
    await session.refresh(record)
    return record


async def update_public_benchmark_alias(
    session: AsyncSession,
    alias_id: str,
    *,
    dari_model_slug: str,
    notes: str | None,
    admin_user_id: str,
    thinking_level: str = "medium",
) -> PublicBenchmarkModelAlias:
    record = await session.get(PublicBenchmarkModelAlias, alias_id)
    if record is None:
        raise PublicBenchmarkAliasNotFoundError("Public benchmark alias not found.")
    await _validate_alias_fields(
        session,
        source_id=record.source_id,
        eval_id=record.eval_id,
        upstream_label=record.upstream_label,
        dari_model_slug=dari_model_slug,
        thinking_level=thinking_level,
    )
    await _ensure_no_target_overlap(
        session,
        source_id=record.source_id,
        eval_id=record.eval_id,
        dari_model_slug=dari_model_slug,
        thinking_level=thinking_level,
        exclude_id=record.id,
    )
    record.dari_model_slug = dari_model_slug
    record.thinking_level = thinking_level
    record.notes = notes
    record.updated_by_user_id = admin_user_id
    record.updated_at = datetime.now(tz=UTC)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise PublicBenchmarkAliasConflictError(
            "Public benchmark alias conflicts with an existing mapping."
        ) from exc
    await session.refresh(record)
    return record


async def delete_public_benchmark_alias(session: AsyncSession, alias_id: str) -> None:
    record = await session.get(PublicBenchmarkModelAlias, alias_id)
    if record is None:
        raise PublicBenchmarkAliasNotFoundError("Public benchmark alias not found.")
    await session.delete(record)
    await session.commit()


async def _validate_alias_fields(
    session: AsyncSession,
    *,
    source_id: str,
    eval_id: str | None,
    upstream_label: str,
    dari_model_slug: str,
    thinking_level: str,
) -> None:
    # Imported here: the registry imports extractors, which sit beside this module.
    from .benchmarks.registry import PUBLIC_BENCHMARK_EVALS

    if source_id not in PUBLIC_BENCHMARK_SOURCE_IDS:
        raise UserInputError(f"Unknown public benchmark source {source_id!r}.")
    if not upstream_label:
        raise UserInputError("Upstream label must be non-empty.")
    if thinking_level not in REASONING_EFFORT_VALUES:
        raise UserInputError(f"Unsupported reasoning level {thinking_level!r}.")
    if source_id == "scale_ai" and eval_id is None:
        raise UserInputError("Scale AI aliases must be scoped to one benchmark eval.")
    if eval_id is not None:
        config = PUBLIC_BENCHMARK_EVALS.get(eval_id)
        if config is None:
            raise UserInputError(f"Unknown public benchmark eval {eval_id!r}.")
        if config.source_id != source_id:
            raise UserInputError(
                f"Eval {eval_id!r} does not belong to source {source_id!r}."
            )
    known_model_ids = await router_model_ids(session)
    if dari_model_slug not in known_model_ids:
        raise UserInputError(
            f"Model slug {dari_model_slug!r} is not in the router model catalog."
        )


async def _ensure_no_label_overlap(
    session: AsyncSession,
    *,
    source_id: str,
    eval_id: str | None,
    upstream_label: str,
    exclude_id: str | None,
) -> None:
    """Reject a label already claimed with an overlapping scope.

    A source-wide row overlaps every benchmark of the source, so the same label
    may not exist both source-wide and eval-scoped.
    """
    normalized_label = normalize_upstream_label(source_id, upstream_label)
    query = select(PublicBenchmarkModelAlias).where(
        PublicBenchmarkModelAlias.source_id == source_id,
    )
    for existing in await session.scalars(query):
        if exclude_id is not None and existing.id == exclude_id:
            continue
        if (
            normalize_upstream_label(source_id, existing.upstream_label)
            != normalized_label
        ):
            continue
        overlaps = (
            eval_id is None or existing.eval_id is None or existing.eval_id == eval_id
        )
        if overlaps:
            raise PublicBenchmarkAliasConflictError(
                f"Upstream label {upstream_label!r} is already mapped to "
                f"{existing.dari_model_slug!r} for source {source_id!r}."
            )


async def _ensure_no_target_overlap(
    session: AsyncSession,
    *,
    source_id: str,
    eval_id: str | None,
    dari_model_slug: str,
    thinking_level: str,
    exclude_id: str | None,
) -> None:
    """Reject two labels for the same model and level in one mapping scope."""
    query = select(PublicBenchmarkModelAlias).where(
        PublicBenchmarkModelAlias.source_id == source_id,
        PublicBenchmarkModelAlias.dari_model_slug == dari_model_slug,
        PublicBenchmarkModelAlias.thinking_level == thinking_level,
    )
    if eval_id is None:
        query = query.where(PublicBenchmarkModelAlias.eval_id.is_(None))
    else:
        query = query.where(PublicBenchmarkModelAlias.eval_id == eval_id)
    for existing in await session.scalars(query):
        if exclude_id is not None and existing.id == exclude_id:
            continue
        raise PublicBenchmarkAliasConflictError(
            f"{dari_model_slug!r} already has a {thinking_level!r} mapping "
            f"for this benchmark scope."
        )

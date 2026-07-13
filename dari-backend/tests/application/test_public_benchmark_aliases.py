from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import agent_host.application.public_benchmark_evals.aliases as aliases_module
from agent_host.application.errors import UserInputError
from agent_host.application.public_benchmark_evals import (
    HIL_EVAL_ID,
    PUBLIC_BENCHMARK_EVALS,
    PublicBenchmarkAlias,
    PublicBenchmarkEvalService,
    SWE_BENCH_PRO_PUBLIC_EVAL_ID,
    VALS_GPQA_EVAL_ID,
    VALS_MMLU_PRO_EVAL_ID,
)
from agent_host.application.public_benchmark_evals.aliases import (
    PublicBenchmarkAliasConflictError,
    PublicBenchmarkAliasNotFoundError,
    PublicBenchmarkAliasIndex,
    create_public_benchmark_alias,
    delete_public_benchmark_alias,
    list_public_benchmark_aliases,
    load_alias_index,
    resolve_alias_mapping,
    update_public_benchmark_alias,
)
from agent_host.db import (
    EvalScore,
    PublicBenchmarkModelAlias,
    RoutingModelCatalogEntry,
    metadata,
)

ADMIN_USER_ID = "usr_admin"
CATALOG_SLUGS = (
    "anthropic/claude-haiku-4-5",
    "openai/gpt-5.5",
)


async def _build_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        session.add_all(
            RoutingModelCatalogEntry(
                id=slug,
                provider=slug.split("/", 1)[0],
                display_name=slug,
                input_cost_per_mtok=1.0,
                output_cost_per_mtok=2.0,
            )
            for slug in CATALOG_SLUGS
        )
        await session.commit()
    return engine, session_factory


def test_resolve_alias_mapping_merges_eval_scoped_before_source_wide() -> None:
    index = PublicBenchmarkAliasIndex(
        source_wide={
            "vals_ai": {
                "openai/gpt-5.5": {
                    "high": "gpt-5.5-wide-high",
                    "medium": "gpt-5.5-wide-medium",
                },
                "anthropic/claude-haiku-4-5": {"low": "haiku-wide"},
            }
        },
        eval_scoped={
            ("vals_ai", VALS_GPQA_EVAL_ID): {
                "openai/gpt-5.5": {
                    "high": "gpt-5.5-scoped-high",
                    "xhigh": "gpt-5.5-scoped-xhigh",
                },
            }
        },
    )

    mapping = resolve_alias_mapping(
        index, source_id="vals_ai", eval_id=VALS_GPQA_EVAL_ID
    )

    assert mapping["openai/gpt-5.5"] == (
        PublicBenchmarkAlias("gpt-5.5-scoped-high", "high"),
        PublicBenchmarkAlias("gpt-5.5-wide-medium", "medium"),
        PublicBenchmarkAlias("gpt-5.5-scoped-xhigh", "xhigh"),
    )
    assert mapping["anthropic/claude-haiku-4-5"] == (
        PublicBenchmarkAlias("haiku-wide", "low"),
    )

    other = resolve_alias_mapping(
        index, source_id="vals_ai", eval_id=VALS_MMLU_PRO_EVAL_ID
    )
    assert other["openai/gpt-5.5"] == (
        PublicBenchmarkAlias("gpt-5.5-wide-high", "high"),
        PublicBenchmarkAlias("gpt-5.5-wide-medium", "medium"),
    )


@pytest.mark.asyncio
async def test_alias_crud_round_trip_and_listing() -> None:
    engine, session_factory = await _build_engine_and_factory()
    try:
        async with session_factory() as session:
            created = await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=HIL_EVAL_ID,
                upstream_label="GPT-5.5",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="high",
                notes="reviewed",
                admin_user_id=ADMIN_USER_ID,
            )
            assert created.id.startswith("pba_")
            assert created.created_by_user_id == ADMIN_USER_ID
            assert created.thinking_level == "high"

            updated = await update_public_benchmark_alias(
                session,
                created.id,
                dari_model_slug="anthropic/claude-haiku-4-5",
                thinking_level="low",
                notes=None,
                admin_user_id="usr_other",
            )
            assert updated.dari_model_slug == "anthropic/claude-haiku-4-5"
            assert updated.thinking_level == "low"
            assert updated.updated_by_user_id == "usr_other"
            assert updated.created_by_user_id == ADMIN_USER_ID

            listed = await list_public_benchmark_aliases(session, source_id="scale_ai")
            assert [alias.id for alias in listed] == [created.id]
            assert (
                await list_public_benchmark_aliases(session, source_id="vals_ai") == ()
            )

            await delete_public_benchmark_alias(session, created.id)
            assert await list_public_benchmark_aliases(session) == ()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_alias_create_validation_rejects_bad_input() -> None:
    engine, session_factory = await _build_engine_and_factory()
    try:
        async with session_factory() as session:
            base = dict(
                source_id="scale_ai",
                eval_id=HIL_EVAL_ID,
                upstream_label="GPT-5.5",
                dari_model_slug="openai/gpt-5.5",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            with pytest.raises(UserInputError, match="Unknown public benchmark source"):
                await create_public_benchmark_alias(
                    session, **{**base, "source_id": "other_source"}
                )
            with pytest.raises(UserInputError, match="Unknown public benchmark eval"):
                await create_public_benchmark_alias(
                    session, **{**base, "eval_id": "evl_public_nope"}
                )
            with pytest.raises(UserInputError, match="does not belong to source"):
                await create_public_benchmark_alias(
                    session, **{**base, "source_id": "vals_ai", "eval_id": HIL_EVAL_ID}
                )
            with pytest.raises(UserInputError, match="Scale AI aliases must be scoped"):
                await create_public_benchmark_alias(
                    session, **{**base, "eval_id": None}
                )
            with pytest.raises(UserInputError, match="not in the router model catalog"):
                await create_public_benchmark_alias(
                    session, **{**base, "dari_model_slug": "openai/gpt-99"}
                )
            with pytest.raises(UserInputError, match="non-empty"):
                await create_public_benchmark_alias(
                    session, **{**base, "upstream_label": "  "}
                )
            with pytest.raises(UserInputError, match="Unsupported reasoning level"):
                await create_public_benchmark_alias(
                    session, **{**base, "thinking_level": "extreme"}
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_alias_create_rejects_overlapping_labels() -> None:
    engine, session_factory = await _build_engine_and_factory()
    try:
        async with session_factory() as session:
            await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=HIL_EVAL_ID,
                upstream_label="GPT-5.5",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="high",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            # Same label, same benchmark.
            with pytest.raises(PublicBenchmarkAliasConflictError):
                await create_public_benchmark_alias(
                    session,
                    source_id="scale_ai",
                    eval_id=HIL_EVAL_ID,
                    upstream_label="GPT-5.5",
                    dari_model_slug="anthropic/claude-haiku-4-5",
                    notes=None,
                    admin_user_id=ADMIN_USER_ID,
                )
            # Same normalized source label, same benchmark.
            with pytest.raises(PublicBenchmarkAliasConflictError):
                await create_public_benchmark_alias(
                    session,
                    source_id="scale_ai",
                    eval_id=HIL_EVAL_ID,
                    upstream_label="gpt_5.5",
                    dari_model_slug="anthropic/claude-haiku-4-5",
                    notes=None,
                    admin_user_id=ADMIN_USER_ID,
                )
            # Same label on a different source is fine; source-wide labels still
            # overlap eval-scoped labels within sources that allow source-wide aliases.
            await create_public_benchmark_alias(
                session,
                source_id="vals_ai",
                eval_id=None,
                upstream_label="GPT-5.5",
                dari_model_slug="openai/gpt-5.5",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            with pytest.raises(PublicBenchmarkAliasConflictError):
                await create_public_benchmark_alias(
                    session,
                    source_id="vals_ai",
                    eval_id=VALS_GPQA_EVAL_ID,
                    upstream_label="GPT-5.5",
                    dari_model_slug="anthropic/claude-haiku-4-5",
                    notes=None,
                    admin_user_id=ADMIN_USER_ID,
                )
            # Same label on a different benchmark of the source is fine.
            await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
                upstream_label="GPT-5.5",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="high",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_alias_target_is_unique_per_scope_model_and_reasoning_level() -> None:
    engine, session_factory = await _build_engine_and_factory()
    try:
        async with session_factory() as session:
            await create_public_benchmark_alias(
                session,
                source_id="vals_ai",
                eval_id=None,
                upstream_label="openai/gpt-5.5-high",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="high",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            with pytest.raises(
                PublicBenchmarkAliasConflictError,
                match="already has a 'high' mapping",
            ):
                await create_public_benchmark_alias(
                    session,
                    source_id="vals_ai",
                    eval_id=None,
                    upstream_label="openai/gpt-5.5-high-duplicate",
                    dari_model_slug="openai/gpt-5.5",
                    thinking_level="high",
                    notes=None,
                    admin_user_id=ADMIN_USER_ID,
                )

            await create_public_benchmark_alias(
                session,
                source_id="vals_ai",
                eval_id=None,
                upstream_label="openai/gpt-5.5-medium",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="medium",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            scoped = await create_public_benchmark_alias(
                session,
                source_id="vals_ai",
                eval_id=VALS_GPQA_EVAL_ID,
                upstream_label="openai/gpt-5.5-high-gpqa",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="high",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            assert scoped.eval_id == VALS_GPQA_EVAL_ID
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_alias_create_translates_unique_race_to_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine, session_factory = await _build_engine_and_factory()
    try:
        async with session_factory() as session:
            await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=HIL_EVAL_ID,
                upstream_label="GPT-5.5",
                dari_model_slug="openai/gpt-5.5",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )

            async def allow_overlap(*args: object, **kwargs: object) -> None:
                return None

            monkeypatch.setattr(
                aliases_module,
                "_ensure_no_label_overlap",
                allow_overlap,
            )
            with pytest.raises(
                PublicBenchmarkAliasConflictError,
                match="conflicts with an existing mapping",
            ):
                await create_public_benchmark_alias(
                    session,
                    source_id="scale_ai",
                    eval_id=HIL_EVAL_ID,
                    upstream_label="GPT-5.5",
                    dari_model_slug="anthropic/claude-haiku-4-5",
                    notes=None,
                    admin_user_id=ADMIN_USER_ID,
                )

            assert len(await list_public_benchmark_aliases(session)) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_alias_update_and_delete_missing_rows_raise() -> None:
    engine, session_factory = await _build_engine_and_factory()
    try:
        async with session_factory() as session:
            with pytest.raises(PublicBenchmarkAliasNotFoundError):
                await update_public_benchmark_alias(
                    session,
                    "pba_missing",
                    dari_model_slug="openai/gpt-5.5",
                    notes=None,
                    admin_user_id=ADMIN_USER_ID,
                )
            with pytest.raises(PublicBenchmarkAliasNotFoundError):
                await delete_public_benchmark_alias(session, "pba_missing")
    finally:
        await engine.dispose()


class _FakeFetchClient:
    def __init__(self, source_text: str) -> None:
        self.source_text = source_text

    async def fetch_text(
        self, url: str, *, max_bytes: int, timeout_seconds: float
    ) -> str:
        return self.source_text


def _scale_source_text(entries: list[dict[str, object]]) -> str:
    return (
        'self.__next_f.push([1,"\\"entries\\":'
        + json.dumps(entries).replace('"', '\\"')
        + ',\\"colorConfig\\":[]"])'
    )


SWE_BENCH_ENTRIES = [
    {
        "model": "GPT-5.5 High",
        "score": 43.6,
        "createdAt": "2025-09-19T22:01:07.000Z",
    },
    {
        "model": "GPT-5.5 Medium",
        "score": 40.1,
        "createdAt": "2025-09-19T22:01:08.000Z",
    },
    {
        "model": "claude-4-5-haiku",
        "score": 39.45,
        "createdAt": "2025-09-19T22:01:10.000Z",
    },
]
PUBLIC_ONLY_CONFIGS = {
    SWE_BENCH_PRO_PUBLIC_EVAL_ID: PUBLIC_BENCHMARK_EVALS[SWE_BENCH_PRO_PUBLIC_EVAL_ID]
}


@pytest.mark.asyncio
async def test_sync_uses_db_aliases_and_deleting_one_marks_scores_inactive() -> None:
    engine, session_factory = await _build_engine_and_factory()
    service = PublicBenchmarkEvalService(
        _FakeFetchClient(_scale_source_text(SWE_BENCH_ENTRIES)),
        configs=PUBLIC_ONLY_CONFIGS,
    )
    try:
        async with session_factory() as session:
            gpt_high = await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
                upstream_label="GPT-5.5 High",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="high",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
                upstream_label="GPT-5.5 Medium",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="medium",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
                upstream_label="claude-4-5-haiku",
                dari_model_slug="anthropic/claude-haiku-4-5",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )

            results = await service.sync_all(session, strict=True)
            assert results[0].score_count == 3
            assert results[0].unmapped_labels == ()

            active_scores = list(
                (
                    await session.execute(
                        select(EvalScore).where(
                            EvalScore.eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
                        )
                    )
                ).scalars()
            )
            assert {
                (score.model_id, score.metadata_json["thinking_level"])
                for score in active_scores
            } == {
                ("anthropic/claude-haiku-4-5", "medium"),
                ("openai/gpt-5.5", "high"),
                ("openai/gpt-5.5", "medium"),
            }

            await delete_public_benchmark_alias(session, gpt_high.id)
            results = await service.sync_all(session, strict=True)
            assert results[0].score_count == 2
            assert results[0].inactive_score_count == 1
            assert results[0].unmapped_labels == ("GPT-5.5 High",)

            scores = list(
                (
                    await session.execute(
                        select(EvalScore).where(
                            EvalScore.eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
                        )
                    )
                ).scalars()
            )
    finally:
        await engine.dispose()

    by_key = {
        (score.model_id, score.metadata_json["thinking_level"]): score
        for score in scores
    }
    assert (
        by_key[("anthropic/claude-haiku-4-5", "medium")].metadata_json["sync_status"]
        == "active"
    )
    assert by_key[("openai/gpt-5.5", "medium")].metadata_json["sync_status"] == (
        "active"
    )
    assert by_key[("openai/gpt-5.5", "high")].metadata_json["sync_status"] == (
        "inactive"
    )


@pytest.mark.asyncio
async def test_sync_keeps_legacy_unleveled_scores_distinct_from_medium() -> None:
    engine, session_factory = await _build_engine_and_factory()
    service = PublicBenchmarkEvalService(
        _FakeFetchClient(_scale_source_text(SWE_BENCH_ENTRIES)),
        configs=PUBLIC_ONLY_CONFIGS,
    )
    try:
        async with session_factory() as session:
            await create_public_benchmark_alias(
                session,
                source_id="scale_ai",
                eval_id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
                upstream_label="GPT-5.5 Medium",
                dari_model_slug="openai/gpt-5.5",
                thinking_level="medium",
                notes=None,
                admin_user_id=ADMIN_USER_ID,
            )
            await service.sync_all(session, strict=True)
            explicit_medium = (
                await session.scalars(
                    select(EvalScore).where(
                        EvalScore.eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
                    )
                )
            ).one()
            session.add(
                EvalScore(
                    id="evr_legacy_unleveled",
                    eval_id=SWE_BENCH_PRO_PUBLIC_EVAL_ID,
                    row_index=99,
                    model_id="openai/gpt-5.5",
                    score=1.0,
                    notes="legacy priority-era score",
                    metadata_json={
                        "public_benchmark": True,
                        "sync_status": "active",
                    },
                    created_at=datetime.now(tz=UTC),
                )
            )
            await session.commit()

            results = await service.sync_all(session, strict=True)
            scores = list(
                await session.scalars(
                    select(EvalScore).where(
                        EvalScore.eval_id == SWE_BENCH_PRO_PUBLIC_EVAL_ID
                    )
                )
            )
    finally:
        await engine.dispose()

    by_id = {score.id: score for score in scores}
    assert results[0].score_count == 1
    assert results[0].inactive_score_count == 1
    assert by_id[explicit_medium.id].metadata_json["thinking_level"] == "medium"
    assert by_id[explicit_medium.id].metadata_json["sync_status"] == "active"
    assert "thinking_level" not in by_id["evr_legacy_unleveled"].metadata_json
    assert by_id["evr_legacy_unleveled"].metadata_json["sync_status"] == "inactive"


@pytest.mark.asyncio
async def test_load_alias_index_groups_rows_by_scope() -> None:
    engine, session_factory = await _build_engine_and_factory()
    try:
        async with session_factory() as session:
            session.add_all(
                [
                    PublicBenchmarkModelAlias(
                        id="pba_wide",
                        source_id="vals_ai",
                        eval_id=None,
                        upstream_label="openai/gpt-5.5",
                        dari_model_slug="openai/gpt-5.5",
                    ),
                    PublicBenchmarkModelAlias(
                        id="pba_scoped",
                        source_id="scale_ai",
                        eval_id=HIL_EVAL_ID,
                        upstream_label="GPT-5.5",
                        dari_model_slug="openai/gpt-5.5",
                    ),
                ]
            )
            await session.commit()
            index = await load_alias_index(session)
    finally:
        await engine.dispose()

    assert index.source_wide["vals_ai"]["openai/gpt-5.5"] == {
        "medium": "openai/gpt-5.5"
    }
    assert index.eval_scoped[("scale_ai", HIL_EVAL_ID)]["openai/gpt-5.5"] == {
        "medium": "GPT-5.5"
    }

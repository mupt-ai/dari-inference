from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
import pytest

import agent_host.application.evals as evals_module
from agent_host.application import (
    EvalModelFilter,
    EvalModelSummary,
    EvalNotFoundError,
    EvalPick,
    EvalService,
    OrganizationService,
)
from agent_host.application.eval_scores import visible_eval_scores_by_eval
from agent_host.application.public_benchmark_evals import HIL_EVAL_ID
from agent_host.application.public_benchmark_evals.benchmarks.registry import (
    HIL_SOURCE_URL,
    PUBLIC_BENCHMARK_EVALS,
)
from agent_host.application.routing_model_catalog import (
    RouterModelCost,
    RouterModelExecutionConfig,
    router_model_execution_configs,
)
from agent_host.contracts import BootstrapUserRequest
from agent_host.db import Eval, EvalScore, metadata

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _execution_config(*, aliases: dict[str, str]) -> RouterModelExecutionConfig:
    return RouterModelExecutionConfig(
        provider="test",
        native_model_id="test/model",
        api="openai",
        base_url=None,
        context_window=None,
        cost=RouterModelCost(input=1, output=1),
        supported_thinking_levels=("high",),
        supports_managed_key=False,
        thinking_level_aliases=aliases,
    )


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _services() -> tuple[OrganizationService, EvalService]:
    return (
        OrganizationService(
            invitation_email_sender=_UnexpectedInvitationEmailSender(),
        ),
        EvalService(),
    )


@pytest.mark.asyncio
async def test_visible_eval_scores_skip_query_for_empty_model_filter() -> None:
    class _UnexpectedSession:
        async def execute(self, _statement: object) -> object:
            raise AssertionError("empty model filters should not query scores")

    scores = await visible_eval_scores_by_eval(
        _UnexpectedSession(),  # type: ignore[arg-type]
        ["evl_first", "evl_first", "evl_second"],
        model_ids=(),
    )

    assert scores == {"evl_first": [], "evl_second": []}


@pytest.mark.asyncio
async def test_eval_service_lifecycle_and_score_imports() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_service",
                    email="eval-service@example.test",
                    display_name="Eval Service",
                ),
            )
            other_bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_service_other",
                    email="eval-service-other@example.test",
                    display_name="Other Eval Service",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            created = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name=" SWE-bench Verified ",
                description=" public benchmark scores ",
                scores=[
                    {
                        "model_id": " openai/gpt-5.5 ",
                        "score": 87,
                        "notes": " best public run ",
                    },
                    {
                        "model_id": "anthropic/claude-sonnet-4-6",
                        "score": 81.5,
                    },
                ],
            )
            listed = await eval_service.list_evals(
                session, organization_id, user_id=bootstrapped.user_id
            )
            found = await eval_service.get_eval(
                session, organization_id, created.id, user_id=bootstrapped.user_id
            )
            appended = await eval_service.append_scores(
                session,
                organization_id,
                created.id,
                user_id=bootstrapped.user_id,
                scores=[{"model_id": "openai/o3", "score": 74}],
            )
            replaced = await eval_service.replace_scores(
                session,
                organization_id,
                created.id,
                user_id=bootstrapped.user_id,
                scores=[{"model_id": "openai/gpt-5.5", "score": 88}],
            )
            updated = await eval_service.update_eval(
                session,
                organization_id,
                created.id,
                user_id=bootstrapped.user_id,
                name="SWE-bench Verified 2026",
                description=None,
                min_score=0,
                max_score=200,
            )
            with pytest.raises(EvalNotFoundError):
                await eval_service.get_eval(
                    session,
                    other_bootstrapped.organizations[0].id,
                    created.id,
                    user_id=other_bootstrapped.user_id,
                )
            deleted = await eval_service.delete_eval(
                session, organization_id, created.id, user_id=bootstrapped.user_id
            )
            listed_after_delete = await eval_service.list_evals(
                session, organization_id, user_id=bootstrapped.user_id
            )
    finally:
        await engine.dispose()

    assert created.name == "SWE-bench Verified"
    assert created.description == "public benchmark scores"
    assert created.min_score == 0
    assert created.max_score == 100
    assert created.organization_id == organization_id
    assert created.source_name is None
    assert created.source_url is None
    assert created.row_count == 2
    assert [(row.row_index, row.model_id, row.score) for row in created.scores] == [
        (0, "openai/gpt-5.5", 87.0),
        (1, "anthropic/claude-sonnet-4-6", 81.5),
    ]
    assert created.scores[0].notes == "best public run"
    assert listed[0].id == created.id
    assert listed[0].row_count == 2
    assert found.scores[1].model_id == "anthropic/claude-sonnet-4-6"
    assert [row.row_index for row in appended.scores] == [0, 1, 2]
    assert appended.row_count == 3
    assert [(row.row_index, row.model_id) for row in replaced.scores] == [
        (0, "openai/gpt-5.5")
    ]
    assert replaced.row_count == 1
    assert updated.name == "SWE-bench Verified 2026"
    assert updated.min_score == 0
    assert updated.max_score == 200
    assert updated.row_count == 1
    assert deleted.deleted_at is not None
    assert listed_after_delete == []


@pytest.mark.asyncio
async def test_eval_service_batches_score_counts_when_listing() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_batched_counts",
                    email="eval-batched-counts@example.test",
                    display_name="Eval Batched Counts",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            first = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="First Eval",
                description=None,
                scores=[
                    {"model_id": "openai/gpt-5.5", "score": 87},
                    {
                        "model_id": "openai/o3",
                        "score": 74,
                        "metadata_json": {
                            "public_benchmark": True,
                            "sync_status": "inactive",
                        },
                    },
                ],
            )
            second = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Second Eval",
                description=None,
                scores=[{"model_id": "anthropic/claude-sonnet-4-6", "score": 81.5}],
            )
            statements: list[str] = []

            def capture_statements(
                _connection: object,
                _cursor: object,
                statement: str,
                _parameters: object,
                _context: object,
                _executemany: bool,
            ) -> None:
                statements.append(statement)

            event.listen(
                engine.sync_engine, "before_cursor_execute", capture_statements
            )
            try:
                listed = await eval_service.list_evals(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                )
            finally:
                event.remove(
                    engine.sync_engine, "before_cursor_execute", capture_statements
                )
    finally:
        await engine.dispose()

    assert {item.id: item.row_count for item in listed} == {
        first.id: 1,
        second.id: 1,
    }
    score_selects = [
        statement
        for statement in statements
        if statement.lstrip().upper().startswith("SELECT")
        and "eval_scores" in statement
    ]
    assert len(score_selects) == 1
    # Listing reads every score of every visible eval, so it selects only what
    # the summary needs, not full rows of large org-owned scorecards.
    selected_columns = score_selects[0].split(" FROM ")[0]
    assert "eval_scores.model_id" in selected_columns
    assert "eval_scores.notes" not in selected_columns
    assert "eval_scores.created_at" not in selected_columns


@pytest.mark.asyncio
async def test_eval_service_lists_cheapest_and_best_score_picks() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_picks",
                    email="eval-picks@example.test",
                    display_name="Eval Picks",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            mixed = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Mixed",
                description=None,
                scores=[
                    {
                        "model_id": "openai/gpt-5.5",
                        "score": 90,
                        "thinking_level": "high",
                        "metadata_json": {"cost_per_task_usd": 1.0},
                    },
                    {
                        "model_id": "openai/gpt-4.1-mini",
                        "score": 80,
                        "metadata_json": {"cost_per_task_usd": 0.1},
                    },
                    {"model_id": "openai/o3", "score": 70},
                    # Deprecated models are never picked, however they score.
                    {
                        "model_id": "openai/gpt-6-sol",
                        "score": 99,
                        "metadata_json": {"cost_per_task_usd": 0.01},
                    },
                ],
            )
            single = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Single",
                description=None,
                scores=[
                    {
                        "model_id": "openai/o3",
                        "score": 60,
                        "metadata_json": {"cost_per_task_usd": 0.5},
                    }
                ],
            )
            listed = {
                item.id: item.picks
                for item in await eval_service.list_evals(
                    session, organization_id, user_id=bootstrapped.user_id
                )
            }
            detail = await eval_service.get_eval(
                session, organization_id, mixed.id, user_id=bootstrapped.user_id
            )
    finally:
        await engine.dispose()

    assert listed[mixed.id] == (
        EvalPick(
            model_id="openai/gpt-4.1-mini",
            thinking_level=None,
            score=80,
            cost_per_task_usd=0.1,
            roles=("lowest_cost",),
        ),
        EvalPick(
            model_id="openai/gpt-5.5",
            thinking_level="high",
            score=90,
            cost_per_task_usd=1.0,
            roles=("best_score",),
        ),
    )
    assert detail.picks == listed[mixed.id]
    assert "openai/gpt-6-sol" not in {model.model_id for model in detail.models}
    assert detail.row_count == 4
    assert listed[single.id] == (
        EvalPick(
            model_id="openai/o3",
            thinking_level=None,
            score=60,
            cost_per_task_usd=0.5,
            roles=("lowest_cost", "best_score"),
        ),
    )


@pytest.mark.asyncio
async def test_eval_service_lists_models_and_filters_by_model_and_level() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    opus = "anthropic/claude-opus-5-5"
    sol = "openai/gpt-6.1-sol"
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_model_filter",
                    email="eval-model-filter@example.test",
                    display_name="Eval Model Filter",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            opus_medium = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Opus Medium",
                description=None,
                scores=[
                    {"model_id": opus, "score": 70, "thinking_level": "xhigh"},
                    {"model_id": opus, "score": 60, "thinking_level": "medium"},
                    {"model_id": sol, "score": 50},
                ],
            )
            opus_unleveled = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Opus Unleveled",
                description=None,
                scores=[{"model_id": opus, "score": 65}],
            )

            async def listed_ids(*model_filters: EvalModelFilter) -> set[str]:
                listed = await eval_service.list_evals(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    model_filters=model_filters,
                )
                return {item.id for item in listed}

            unfiltered = await eval_service.list_evals(
                session, organization_id, user_id=bootstrapped.user_id
            )
            any_level = await listed_ids(EvalModelFilter(opus))
            either_level = await listed_ids(EvalModelFilter(opus, ("medium", "high")))
            missing_level = await listed_ids(EvalModelFilter(opus, ("high",)))
            both_models = await listed_ids(EvalModelFilter(opus), EvalModelFilter(sol))
            unknown_model = await listed_ids(EvalModelFilter("openai/unknown"))
    finally:
        await engine.dispose()

    models_by_eval = {item.id: item.models for item in unfiltered}
    assert models_by_eval[opus_medium.id] == (
        EvalModelSummary(model_id=opus, thinking_levels=("medium", "xhigh")),
        EvalModelSummary(model_id=sol, thinking_levels=()),
    )
    assert opus_medium.models == models_by_eval[opus_medium.id]
    assert any_level == {opus_medium.id, opus_unleveled.id}
    assert either_level == {opus_medium.id}
    assert missing_level == set()
    assert both_models == {opus_medium.id}
    assert unknown_model == set()


@pytest.mark.asyncio
async def test_eval_service_lists_global_scorecards_for_orgs() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_global",
                    email="eval-global@example.test",
                    display_name="Eval Global",
                ),
            )
            global_eval = Eval(
                id=HIL_EVAL_ID,
                organization_id=None,
                name="Aider Polyglot",
                description="Dari curated public benchmark.",
                min_score=0,
                max_score=100,
                created_by_user_id=None,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            session.add(global_eval)
            session.add(
                EvalScore(
                    id="evr_global_1",
                    eval_id=global_eval.id,
                    row_index=0,
                    model_id="openai/gpt-5.5",
                    score=72.0,
                    notes=None,
                    metadata_json={},
                    created_at=NOW,
                )
            )
            await session.commit()
            listed = await eval_service.list_evals(
                session,
                bootstrapped.organizations[0].id,
                user_id=bootstrapped.user_id,
            )
            found = await eval_service.get_eval(
                session,
                bootstrapped.organizations[0].id,
                HIL_EVAL_ID,
                user_id=bootstrapped.user_id,
            )
            with pytest.raises(EvalNotFoundError):
                await eval_service.replace_scores(
                    session,
                    bootstrapped.organizations[0].id,
                    global_eval.id,
                    user_id=bootstrapped.user_id,
                    scores=[],
                )
    finally:
        await engine.dispose()

    assert [item.id for item in listed] == [HIL_EVAL_ID]
    assert listed[0].organization_id is None
    assert listed[0].source_name == "Scale AI"
    assert listed[0].source_url == HIL_SOURCE_URL
    assert listed[0].row_count == 1
    assert found.source_name == "Scale AI"
    assert found.source_url == HIL_SOURCE_URL
    assert found.scores[0].score == 72.0


@pytest.mark.asyncio
async def test_eval_preview_includes_active_predecessor_scores() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_predecessor",
                    email="eval-predecessor@example.test",
                    display_name="Eval Predecessor",
                ),
            )
            session.add(
                Eval(
                    id=HIL_EVAL_ID,
                    organization_id=None,
                    name="Aider Polyglot",
                    description="Dari curated public benchmark.",
                    min_score=0,
                    max_score=100,
                    created_by_user_id=None,
                    created_at=NOW,
                    updated_at=NOW,
                    deleted_at=None,
                )
            )
            session.add_all(
                [
                    EvalScore(
                        id="evr_predecessor_active",
                        eval_id=HIL_EVAL_ID,
                        row_index=0,
                        model_id="anthropic/claude-opus-5",
                        score=71,
                        notes=None,
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_predecessor_inactive",
                        eval_id=HIL_EVAL_ID,
                        row_index=1,
                        model_id="anthropic/claude-opus-5",
                        score=35,
                        notes=None,
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "inactive",
                        },
                        created_at=NOW,
                    ),
                ]
            )
            await session.commit()
            configs = await router_model_execution_configs(
                session,
                ("anthropic/claude-opus-5-5",),
                organization_id=bootstrapped.organizations[0].id,
            )
            details = await eval_service.list_eval_details(
                session,
                bootstrapped.organizations[0].id,
                user_id=bootstrapped.user_id,
                model_configs=configs,
            )
    finally:
        await engine.dispose()

    card = next(item for item in details if item.id == HIL_EVAL_ID)
    assert [(score.model_id, score.score) for score in card.scores] == [
        ("anthropic/claude-opus-5", 71),
    ]


def test_preview_scorecards_normalize_and_deduplicate_thinking_aliases() -> None:
    model_id = "test/model"
    scores = [
        EvalScore(
            id="evr_alias",
            eval_id="evl_test",
            row_index=0,
            model_id=model_id,
            score=70,
            notes=None,
            metadata_json={"thinking_level": "xhigh"},
            created_at=NOW,
        ),
        EvalScore(
            id="evr_canonical",
            eval_id="evl_test",
            row_index=1,
            model_id=model_id,
            score=80,
            notes=None,
            metadata_json={"thinking_level": "high"},
            created_at=NOW,
        ),
    ]

    resolved = evals_module._resolved_eval_score_summaries(
        scores,
        model_configs={model_id: _execution_config(aliases={"xhigh": "high"})},
    )

    assert [(score.thinking_level, score.score) for score in resolved] == [
        ("high", 80),
    ]


@pytest.mark.asyncio
async def test_eval_service_resolves_all_active_public_calibration_scores() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    _, eval_service = _services()
    try:
        async with session_factory() as session:
            config = PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID]
            session.add(
                Eval(
                    id=config.id,
                    organization_id=None,
                    name=config.name,
                    description=config.description,
                    min_score=config.min_score,
                    max_score=config.max_score,
                    created_by_user_id=None,
                    created_at=NOW,
                    updated_at=NOW,
                    deleted_at=None,
                )
            )
            session.add_all(
                [
                    EvalScore(
                        id="evr_catalog_visible",
                        eval_id=config.id,
                        row_index=0,
                        model_id="deepseek-ai/DeepSeek-V4-Pro-0813",
                        score=72.0,
                        notes="DeepSeek V4 Pro, 2026-07-01",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                            "thinking_level": "low",
                            "source_row_name": "DeepSeek V4 Pro",
                            "source_date": "2026-07-01",
                            "last_synced_at": "2026-07-14T00:00:00+00:00",
                            "sample_count": 500,
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_catalog_medium_alias",
                        eval_id=config.id,
                        row_index=1,
                        model_id="deepseek-ai/DeepSeek-V4-Pro-0813",
                        score=74.0,
                        notes="DeepSeek V4 Pro Medium",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                            "thinking_level": "medium",
                            "source_row_name": "DeepSeek V4 Pro Medium",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_catalog_canonical_high",
                        eval_id=config.id,
                        row_index=2,
                        model_id="deepseek-ai/DeepSeek-V4-Pro-0813",
                        score=76.0,
                        notes="DeepSeek V4 Pro High",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                            "thinking_level": "high",
                            "source_row_name": "DeepSeek V4 Pro High",
                            "source_date": "2026-07-02",
                            "last_synced_at": "2026-07-15T00:00:00+00:00",
                            "sample_count": 600,
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_catalog_calibrator_max",
                        eval_id=config.id,
                        row_index=3,
                        model_id="anthropic/claude-fable-5",
                        score=75.0,
                        notes="Fable max",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                            "thinking_level": "max",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_catalog_calibrator_xhigh",
                        eval_id=config.id,
                        row_index=4,
                        model_id="anthropic/claude-fable-5",
                        score=73.0,
                        notes="Fable xhigh",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                            "thinking_level": "xhigh",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_catalog_inactive",
                        eval_id=config.id,
                        row_index=5,
                        model_id="openai/gpt-5.5",
                        score=70.0,
                        notes="stale",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "inactive",
                            "thinking_level": "off",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_catalog_legacy",
                        eval_id=config.id,
                        row_index=6,
                        model_id="openai/gpt-5.5",
                        score=71.0,
                        notes="legacy user-managed row",
                        metadata_json={},
                        created_at=NOW,
                    ),
                ]
            )
            await session.commit()
            model_configs = await router_model_execution_configs(
                session,
                ("deepseek-ai/DeepSeek-V4-Pro-0813",),
            )
            catalog = await eval_service.resolve_public_catalog(
                session,
                model_configs=model_configs,
            )
    finally:
        await engine.dispose()

    enabled_count = sum(config.enabled for config in PUBLIC_BENCHMARK_EVALS.values())
    assert len(catalog) == enabled_count
    card = next(card for card in catalog if card.id == HIL_EVAL_ID)
    assert card.description == PUBLIC_BENCHMARK_EVALS[HIL_EVAL_ID].description
    assert card.source_url == HIL_SOURCE_URL
    assert card.updated_at == NOW.replace(tzinfo=None)
    assert len(card.scores) == 3
    candidate_score = next(
        score
        for score in card.scores
        if score.model_id == "deepseek-ai/DeepSeek-V4-Pro-0813"
    )
    assert candidate_score.score == 76.0
    assert candidate_score.thinking_level == "high"
    assert candidate_score.source_row_name == "DeepSeek V4 Pro High"
    assert candidate_score.source_date == "2026-07-02"
    assert candidate_score.sample_count == 600
    assert {
        score.thinking_level
        for score in card.scores
        if score.model_id == "anthropic/claude-fable-5"
    } == {"max", "xhigh"}
    unsynced = next(card for card in catalog if card.id != HIL_EVAL_ID)
    assert unsynced.updated_at is None
    assert unsynced.scores == ()


@pytest.mark.asyncio
async def test_eval_service_append_enforces_total_row_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(evals_module, "EVAL_SCORE_ROWS_MAX_COUNT", 2)
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_row_limit",
                    email="eval-row-limit@example.test",
                    display_name="Eval Row Limit",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            created = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Limited Scorecard",
                description=None,
                scores=[
                    {"model_id": "openai/gpt-5.5", "score": 87},
                    {"model_id": "openai/o3", "score": 74},
                ],
            )
            with pytest.raises(ValueError, match="at most 2 score rows"):
                await eval_service.append_scores(
                    session,
                    organization_id,
                    created.id,
                    user_id=bootstrapped.user_id,
                    scores=[{"model_id": "anthropic/claude", "score": 81}],
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_eval_service_validation_edges() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, eval_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_eval_validation",
                    email="eval-validation@example.test",
                    display_name="Eval Validation",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            with pytest.raises(ValueError, match="Eval name"):
                await eval_service.create_eval(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name=" ",
                    description=None,
                    scores=[],
                )
            with pytest.raises(ValueError, match="finite number"):
                await eval_service.create_eval(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Bad Score",
                    description=None,
                    scores=[{"model_id": "openai/gpt-5.5", "score": float("nan")}],
                )
            with pytest.raises(ValueError, match="finite number"):
                await eval_service.create_eval(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Boolean Score",
                    description=None,
                    scores=[{"model_id": "openai/gpt-5.5", "score": True}],
                )
            with pytest.raises(ValueError, match="min_score"):
                await eval_service.create_eval(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Bad Range",
                    description=None,
                    min_score=100,
                    max_score=0,
                    scores=[],
                )
            with pytest.raises(ValueError, match="between 0.0 and 100.0"):
                await eval_service.create_eval(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Out of Range",
                    description=None,
                    scores=[{"model_id": "openai/gpt-5.5", "score": 101}],
                )
            with pytest.raises(ValueError, match="metadata_json"):
                await eval_service.create_eval(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Bad Metadata",
                    description=None,
                    scores=[
                        {
                            "model_id": "openai/gpt-5.5",
                            "score": 87,
                            "metadata_json": "",
                        }
                    ],
                )
            with pytest.raises(ValueError, match="Duplicate score row"):
                await eval_service.create_eval(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Duplicate Scores",
                    description=None,
                    scores=[
                        {"model_id": "openai/gpt-5.5", "score": 87},
                        {"model_id": " openai/gpt-5.5 ", "score": 88},
                    ],
                )
            created = await eval_service.create_eval(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="One Score",
                description=None,
                scores=[{"model_id": "openai/gpt-5.5", "score": 87}],
            )
            with pytest.raises(ValueError, match="already contains"):
                await eval_service.append_scores(
                    session,
                    organization_id,
                    created.id,
                    user_id=bootstrapped.user_id,
                    scores=[{"model_id": " openai/gpt-5.5 ", "score": 88}],
                )
    finally:
        await engine.dispose()

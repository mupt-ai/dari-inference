"""Unit tests for the `cost_events` repository + `CostTracker` facade."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.contracts import RuntimeLlmCost
from agent_host.db import (
    Agent,
    CostEvent as CostEventRow,
    Organization,
    Session as SessionModel,
    User,
    Version,
    metadata,
)
from agent_host.domain import SessionStatus
from agent_host.contracts.helpers.decimals import as_decimal
from agent_host.execution.cost_tracking import repository as repository_module
from agent_host.execution.cost_tracking import (
    CostAttribution,
    CostEvent,
    CostEventKind,
    CostEventProvider,
    CostEventRepository,
    DatabaseCostTracker,
)
from agent_host.execution.sandboxes.e2b import E2BPricing
from agent_host.execution.sandboxes.modal import ModalPricing


@pytest.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
        engine,
        expire_on_commit=False,
    )
    yield factory
    await engine.dispose()


async def _seed_minimal_fixtures(
    factory: async_sessionmaker[AsyncSession],
) -> tuple[str, str, str, str]:
    async with factory() as session:
        user = User(
            id="user_1",
            supabase_user_id="sub_1",
            email="user@example.com",
        )
        organization = Organization(
            id="org_1",
            name="Example",
            slug="example",
            created_by_user_id=user.id,
        )
        agent = Agent(id="agt_1", name="Agent 1", organization_id=organization.id)
        version = Version(
            id="ver_1",
            agent=agent,
            manifest_json={},
            source_bundle_key="bundle-key",
        )
        session_record = SessionModel(
            id="ses_1",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            status=SessionStatus.IDLE.value,
        )
        session.add_all([user, organization, agent, version, session_record])
        await session.commit()
    return (organization.id, agent.id, version.id, session_record.id)


@pytest.mark.anyio
async def test_repository_persists_all_granular_columns(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id, agent_id, version_id, session_id = await _seed_minimal_fixtures(
        session_factory
    )
    repository = CostEventRepository(session_factory)
    event = CostEvent(
        attribution=CostAttribution(
            organization_id=organization_id,
            agent_id=agent_id,
            version_id=version_id,
            session_id=session_id,
        ),
        kind=CostEventKind.LLM_CALL,
        provider=CostEventProvider.OPENROUTER,
        managed=True,
        provider_request_id="gen-123",
        model="anthropic/claude-sonnet-4.6",
        input_tokens=100,
        cached_input_tokens=20,
        reasoning_tokens=5,
        output_tokens=40,
        input_cost_usd=Decimal("0.001"),
        cached_input_cost_usd=Decimal("0.0001"),
        reasoning_cost_usd=Decimal("0.0"),
        output_cost_usd=Decimal("0.0005"),
        total_cost_usd=Decimal("0.0016"),
    )
    event_id = await repository.record(event)
    assert event_id.startswith("cost_")

    async with session_factory() as session:
        result = await session.execute(select(CostEventRow))
        rows = result.scalars().all()
    assert len(rows) == 1
    row = rows[0]
    assert row.organization_id == organization_id
    assert row.agent_id == agent_id
    assert row.version_id == version_id
    assert row.session_id == session_id
    assert row.provider == "openrouter"
    assert row.event_kind == "llm_call"
    assert row.provider_request_id == "gen-123"
    assert row.model == "anthropic/claude-sonnet-4.6"
    assert row.input_tokens == 100
    assert row.cached_input_tokens == 20
    assert row.reasoning_tokens == 5
    assert row.output_tokens == 40
    assert as_decimal(row.total_cost_usd) == Decimal("0.0016")


@pytest.mark.anyio
async def test_tracker_deduplicates_provider_request_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id, agent_id, version_id, session_id = await _seed_minimal_fixtures(
        session_factory
    )
    tracker = DatabaseCostTracker(
        CostEventRepository(session_factory),
        e2b_pricing=E2BPricing(),
        modal_pricing=ModalPricing(),
    )
    attribution = CostAttribution(
        organization_id=organization_id,
        agent_id=agent_id,
        version_id=version_id,
        session_id=session_id,
    )
    cost = RuntimeLlmCost(
        provider="openrouter",
        provider_request_id="gen-duplicate",
        model="anthropic/claude-sonnet-4.6",
        input_tokens=100,
        cached_input_tokens=0,
        reasoning_tokens=0,
        output_tokens=10,
        total_cost_usd="0.0042",
        started_at="2026-04-29T00:00:00.000Z",
        ended_at="2026-04-29T00:00:01.000Z",
        managed=True,
    )

    first_id = await tracker.record_llm_call(attribution=attribution, cost=cost)
    second_id = await tracker.record_llm_call(attribution=attribution, cost=cost)

    assert second_id == first_id
    async with session_factory() as session:
        rows = (await session.execute(select(CostEventRow))).scalars().all()
    assert len(rows) == 1
    assert rows[0].provider_request_id == "gen-duplicate"


@pytest.mark.anyio
async def test_tracker_records_managed_native_llm_provider(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id, agent_id, version_id, session_id = await _seed_minimal_fixtures(
        session_factory
    )
    tracker = DatabaseCostTracker(
        CostEventRepository(session_factory),
        e2b_pricing=E2BPricing(),
        modal_pricing=ModalPricing(),
    )

    event_id = await tracker.record_llm_call(
        attribution=CostAttribution(
            organization_id=organization_id,
            agent_id=agent_id,
            version_id=version_id,
            session_id=session_id,
        ),
        cost=RuntimeLlmCost(
            provider="openai",
            provider_request_id="resp_openai_1",
            model="openai/gpt-5.5",
            input_tokens=10,
            cached_input_tokens=2,
            reasoning_tokens=0,
            output_tokens=5,
            input_cost_usd="0.0001",
            cached_input_cost_usd="0.00001",
            reasoning_cost_usd="0",
            output_cost_usd="0.0002",
            total_cost_usd="0.00031",
            started_at="2026-04-29T00:00:00.000Z",
            ended_at="2026-04-29T00:00:01.000Z",
            managed=True,
        ),
    )

    assert event_id is not None
    async with session_factory() as session:
        row = (await session.execute(select(CostEventRow))).scalar_one()
    assert row.provider == "openai"
    assert row.event_kind == "llm_call"
    assert row.provider_request_id == "resp_openai_1"
    assert row.model == "openai/gpt-5.5"
    assert as_decimal(row.total_cost_usd) == Decimal("0.00031")


@pytest.mark.anyio
async def test_tracker_records_e2b_sandbox_runtime(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id, _, version_id, session_id = await _seed_minimal_fixtures(
        session_factory
    )
    tracker = DatabaseCostTracker(
        CostEventRepository(session_factory),
        e2b_pricing=E2BPricing(),
        modal_pricing=ModalPricing(),
    )
    started_at = datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC)
    ended_at = started_at + timedelta(seconds=90)

    event_id = await tracker.record_e2b_sandbox_runtime(
        attribution=CostAttribution(
            organization_id=organization_id,
            version_id=version_id,
            session_id=session_id,
        ),
        sandbox_id="sbx-42",
        cpu_count=2,
        memory_mb=512,
        started_at=started_at,
        ended_at=ended_at,
        managed=True,
    )
    assert event_id is not None
    async with session_factory() as session:
        result = await session.execute(select(CostEventRow))
        row = result.scalars().one()
    assert row.event_kind == "e2b_sandbox_runtime"
    assert row.provider == "e2b"
    assert row.provider_request_id == "sbx-42"
    assert row.cpu_count == 2
    assert row.memory_mb == 512
    assert row.duration_ms == 90_000
    assert as_decimal(row.total_cost_usd) > Decimal("0")
    assert row.started_at is not None
    assert row.ended_at is not None


@pytest.mark.anyio
async def test_tracker_records_modal_sandbox_runtime(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id, _, version_id, session_id = await _seed_minimal_fixtures(
        session_factory
    )
    tracker = DatabaseCostTracker(
        CostEventRepository(session_factory),
        e2b_pricing=E2BPricing(),
        modal_pricing=ModalPricing(),
    )
    started_at = datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC)
    ended_at = started_at + timedelta(seconds=90)

    event_id = await tracker.record_modal_sandbox_runtime(
        attribution=CostAttribution(
            organization_id=organization_id,
            version_id=version_id,
            session_id=session_id,
        ),
        sandbox_id="sb-modal-42",
        cpu_count=2,
        memory_mb=1024,
        started_at=started_at,
        ended_at=ended_at,
        managed=True,
    )
    assert event_id is not None
    async with session_factory() as session:
        result = await session.execute(select(CostEventRow))
        row = result.scalars().one()
    assert row.event_kind == "modal_sandbox_runtime"
    assert row.provider == "modal"
    assert row.provider_request_id == "sb-modal-42"
    assert row.cpu_count == 2
    assert row.memory_mb == 1024
    assert row.duration_ms == 90_000
    assert as_decimal(row.total_cost_usd) > Decimal("0")
    assert row.started_at is not None
    assert row.ended_at is not None


@pytest.mark.anyio
async def test_tracker_swallows_repository_failures() -> None:
    class FailingRepository:
        async def record_once_by_provider_request_id(self, event: object) -> str:
            raise RuntimeError("db down")

        async def record(self, event: object) -> str:
            raise RuntimeError("db down")

    tracker = DatabaseCostTracker(
        FailingRepository(),  # type: ignore[arg-type]
        e2b_pricing=E2BPricing(),
        modal_pricing=ModalPricing(),
    )
    attribution = CostAttribution(
        organization_id="org_1",
        agent_id="agt_1",
        version_id="ver_1",
        session_id="ses_1",
    )

    assert (
        await tracker.record_llm_call(
            attribution=attribution,
            cost=RuntimeLlmCost(
                provider="openrouter",
                provider_request_id="gen-fail",
                model="openai/gpt-5.5",
                input_tokens=10,
                cached_input_tokens=0,
                reasoning_tokens=0,
                output_tokens=5,
                total_cost_usd="0.01",
                started_at="2026-04-29T00:00:00Z",
                ended_at="2026-04-29T00:00:01Z",
                managed=True,
            ),
        )
        is None
    )
    assert (
        await tracker.record_e2b_sandbox_runtime(
            attribution=attribution,
            sandbox_id="sbx-fail",
            cpu_count=2,
            memory_mb=512,
            started_at=datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC),
            ended_at=datetime(2026, 4, 23, 12, 1, 0, tzinfo=UTC),
            managed=True,
        )
        is None
    )


@pytest.mark.anyio
async def test_dedupe_is_scoped_per_organization(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id, agent_id, version_id, session_id = await _seed_minimal_fixtures(
        session_factory
    )
    async with session_factory() as session:
        other_user = User(
            id="user_2",
            supabase_user_id="sub_2",
            email="user2@example.com",
        )
        other_organization = Organization(
            id="org_2",
            name="Other",
            slug="other",
            created_by_user_id=other_user.id,
        )
        session.add_all([other_user, other_organization])
        await session.commit()

    repository = CostEventRepository(session_factory)

    def event_for(org_id: str) -> CostEvent:
        return CostEvent(
            attribution=CostAttribution(organization_id=org_id),
            kind=CostEventKind.LLM_CALL,
            provider=CostEventProvider.OPENAI,
            managed=True,
            provider_request_id="resp_shared",
            total_cost_usd=Decimal("0.001"),
        )

    first_id = await repository.record_once_by_provider_request_id(
        event_for(organization_id)
    )
    other_org_id = await repository.record_once_by_provider_request_id(
        event_for("org_2")
    )
    duplicate_id = await repository.record_once_by_provider_request_id(
        event_for(organization_id)
    )

    assert other_org_id != first_id
    assert duplicate_id == first_id
    async with session_factory() as session:
        rows = (await session.execute(select(CostEventRow))).scalars().all()
    assert len(rows) == 2


@pytest.mark.anyio
async def test_unique_index_blocks_concurrent_duplicate_inserts(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The DB-level guard behind the read-then-insert idempotency check."""
    organization_id, _, _, _ = await _seed_minimal_fixtures(session_factory)

    def row(event_id: str) -> CostEventRow:
        return CostEventRow(
            id=event_id,
            organization_id=organization_id,
            event_kind="llm_call",
            provider="openai",
            managed=True,
            provider_request_id="resp_race",
            total_cost_usd=Decimal("0.001"),
        )

    async with session_factory() as session:
        session.add(row("cost_race_1"))
        await session.commit()

    with pytest.raises(IntegrityError):
        async with session_factory() as session:
            session.add(row("cost_race_2"))
            await session.commit()


def _race_event(organization_id: str, provider_request_id: str | None) -> CostEvent:
    return CostEvent(
        attribution=CostAttribution(organization_id=organization_id),
        kind=CostEventKind.LLM_CALL,
        provider=CostEventProvider.OPENAI,
        managed=True,
        provider_request_id=provider_request_id,
        total_cost_usd=Decimal("0.001"),
    )


@pytest.mark.anyio
async def test_record_once_without_provider_request_id_always_inserts(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id, _, _, _ = await _seed_minimal_fixtures(session_factory)
    repository = CostEventRepository(session_factory)

    first_id = await repository.record_once_by_provider_request_id(
        _race_event(organization_id, None)
    )
    second_id = await repository.record_once_by_provider_request_id(
        _race_event(organization_id, None)
    )

    assert first_id != second_id


@pytest.mark.anyio
async def test_record_once_resolves_lost_insert_race_to_winning_row(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id, _, _, _ = await _seed_minimal_fixtures(session_factory)
    repository = CostEventRepository(session_factory)
    event = _race_event(organization_id, "resp_lost_race")
    winner_id = await repository.record_once_by_provider_request_id(event)

    real_lookup = repository_module._existing_event_id
    lookups = {"count": 0}

    async def racing_lookup(session: AsyncSession, raced: CostEvent) -> str | None:
        lookups["count"] += 1
        if lookups["count"] == 1:
            # Simulate the winning row landing between the read and the insert.
            return None
        return await real_lookup(session, raced)

    monkeypatch.setattr(repository_module, "_existing_event_id", racing_lookup)

    duplicate_id = await repository.record_once_by_provider_request_id(event)

    assert duplicate_id == winner_id
    assert lookups["count"] == 2
    async with session_factory() as session:
        rows = (await session.execute(select(CostEventRow))).scalars().all()
    assert len(rows) == 1


@pytest.mark.anyio
async def test_record_once_reraises_non_duplicate_integrity_errors(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    organization_id, _, _, _ = await _seed_minimal_fixtures(session_factory)
    repository = CostEventRepository(session_factory)
    event = _race_event(organization_id, "resp_reraise")

    async def missing_lookup(session: AsyncSession, raced: CostEvent) -> str | None:
        return None

    monkeypatch.setattr(repository_module, "_existing_event_id", missing_lookup)

    assert await repository.record_once_by_provider_request_id(event) is not None
    with pytest.raises(IntegrityError):
        await repository.record_once_by_provider_request_id(event)

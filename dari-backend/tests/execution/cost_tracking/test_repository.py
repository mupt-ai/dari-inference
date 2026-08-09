"""Unit tests for the `cost_events` repository."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.contracts.helpers.decimals import as_decimal
from agent_host.db import (
    CostEvent as CostEventRow,
    Organization,
    User,
    metadata,
)
from agent_host.execution import (
    CostAttribution,
    CostEvent,
    CostEventKind,
    CostEventProvider,
    CostEventRepository,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
        engine, expire_on_commit=False
    )
    return factory


async def _seed_organization(
    factory: async_sessionmaker[AsyncSession],
) -> str:
    now = datetime.now(tz=UTC)
    async with factory() as session:
        user = User(
            id="usr_1",
            supabase_user_id="sup_1",
            email="owner@example.test",
            created_at=now,
        )
        organization = Organization(
            id="org_1",
            name="Org 1",
            slug="org-1",
            created_by_user_id=user.id,
            created_at=now,
        )
        session.add_all([user, organization])
        await session.commit()
    return organization.id


@pytest.mark.anyio
async def test_repository_persists_all_granular_columns(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id = await _seed_organization(session_factory)
    repository = CostEventRepository(session_factory)
    event = CostEvent(
        attribution=CostAttribution(organization_id=organization_id),
        kind=CostEventKind.LLM_CALL,
        provider=CostEventProvider.FIREWORKS,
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
    assert row.provider == "fireworks"
    assert row.event_kind == "llm_call"
    assert row.provider_request_id == "gen-123"
    assert row.model == "anthropic/claude-sonnet-4.6"
    assert row.input_tokens == 100
    assert row.cached_input_tokens == 20
    assert row.reasoning_tokens == 5
    assert row.output_tokens == 40
    assert as_decimal(row.total_cost_usd) == Decimal("0.0016")


@pytest.mark.anyio
async def test_repository_deduplicates_provider_request_id(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    organization_id = await _seed_organization(session_factory)
    repository = CostEventRepository(session_factory)
    event = CostEvent(
        attribution=CostAttribution(organization_id=organization_id),
        kind=CostEventKind.LLM_CALL,
        provider=CostEventProvider.OPENAI,
        managed=True,
        provider_request_id="req-1",
        total_cost_usd=Decimal("0.01"),
    )
    first_id = await repository.record_once_by_provider_request_id(event)
    second_id = await repository.record_once_by_provider_request_id(event)
    assert first_id == second_id

    no_request_id = CostEvent(
        attribution=CostAttribution(organization_id=organization_id),
        kind=CostEventKind.LLM_CALL,
        provider=CostEventProvider.OPENAI,
        managed=True,
        total_cost_usd=Decimal("0.01"),
    )
    third_id = await repository.record_once_by_provider_request_id(no_request_id)
    fourth_id = await repository.record_once_by_provider_request_id(no_request_id)
    assert third_id != fourth_id

    async with session_factory() as session:
        result = await session.execute(select(CostEventRow.id))
        assert len(result.scalars().all()) == 3

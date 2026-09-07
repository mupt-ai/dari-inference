from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import func, select

from agent_host.application import RoutingBillingService
from agent_host.contracts import RoutingBillingFinalizationPayload
from agent_host.db import OrganizationBillingState, RoutingBillingEvent

from billing_repository_postgres_test_support import (
    TEST_TIMEOUT_SECONDS,
    SessionFactory,
    cleanup,
    postgres_sessions as postgres_sessions,
    seed_orgs,
)


@pytest.mark.asyncio
async def test_postgres_application_finalization_is_exactly_once_under_contention(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        balance=Decimal("20"),
        billing_active=True,
    )
    organization_id = identities[0][0]
    request_id = f"application-finalization-{uuid.uuid4().hex}"
    admitted_at = datetime.now(tz=UTC)
    payload = RoutingBillingFinalizationPayload(
        request_id=request_id,
        organization_id=organization_id,
        billing_policy_version="savings_v1",
        event_schema_version=1,
        provider_attempts=[
            {
                "provider": "openai",
                "model": "openai/gpt-5.6-sol",
                "provider_key_source": "managed",
                "role": "primary",
                "attempt": 1,
                "outcome": "completed",
                "provider_request_id": f"provider-{request_id}",
                "provider_input_tokens": 10,
                "provider_cache_read_tokens": 2,
                "provider_cache_write_tokens": 1,
                "provider_output_tokens": 4,
                "provider_input_cost_usd": "0.1000000000",
                "provider_cache_read_cost_usd": "0.0200000000",
                "provider_cache_write_cost_usd": "0.0300000000",
                "provider_output_cost_usd": "0.2500000000",
                "provider_cost_usd": "0.4000000000",
                "provider_pricing_known": True,
            }
        ],
        benchmark_replay_cost_usd="1.0000000000",
        benchmark_pricing_known=True,
        terminal_outcome="completed",
        admitted_at=admitted_at,
        finalized_at=admitted_at + timedelta(seconds=5),
    )
    service = RoutingBillingService(deployment_policy="savings_v1")

    async def finalize_once():
        async with session_factory() as session:
            return await service.finalize(session, payload)

    try:
        results = await asyncio.wait_for(
            asyncio.gather(*(finalize_once() for _ in range(16))),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert sum(result.created for result in results) == 1
        assert len({result.event.id for result in results if result.event}) == 1

        async with session_factory() as session:
            event_count = await session.scalar(
                select(func.count())
                .select_from(RoutingBillingEvent)
                .where(RoutingBillingEvent.request_id == request_id)
            )
            state = await session.get(OrganizationBillingState, organization_id)
            assert event_count == 1
            assert state is not None
            assert state.projected_spendable_balance_usd == Decimal("19.5400000000")
    finally:
        await cleanup(session_factory, identities)

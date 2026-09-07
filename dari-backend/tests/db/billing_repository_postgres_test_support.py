from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import delete, inspect
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from agent_host.db import (
    BillingEventFinalizationResult,
    BillingFundingReceipt,
    MetronomeWebhookReceipt,
    Organization,
    OrganizationBillingState,
    RoutingBillingEvent,
    RoutingLeaseAcquireResult,
    RoutingRequest,
    RoutingRequestLease,
    User,
    acquire_routing_request_lease,
    finalize_routing_billing_event,
    metadata,
)
from agent_host.db.billing_repository_support import database_wall_clock_now
from postgres_test_support import postgres_test_url


TEST_TIMEOUT_SECONDS = 20
SessionFactory = async_sessionmaker[AsyncSession]


async def prepare_schema(engine: AsyncEngine) -> bool:
    async with engine.begin() as connection:
        has_users = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).has_table("users")
        )
        has_billing = await connection.run_sync(
            lambda sync_connection: inspect(sync_connection).has_table(
                "organization_billing_state"
            )
        )
        if not has_users:
            await connection.run_sync(metadata.create_all)
            return True
        if not has_billing:
            pytest.skip("PostgreSQL additive billing schema is not installed")
    return False


@pytest.fixture
async def postgres_sessions() -> AsyncIterator[SessionFactory]:
    database_url = postgres_test_url()
    if database_url is None:
        pytest.skip("PostgreSQL is required for billing concurrency coverage")
    engine = create_async_engine(database_url)
    created_schema = False
    try:
        created_schema = await prepare_schema(engine)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        if created_schema:
            async with engine.begin() as connection:
                await connection.run_sync(metadata.drop_all)
        await engine.dispose()


@pytest.fixture
async def isolated_postgres_sessions() -> AsyncIterator[SessionFactory]:
    """Build current SQLAlchemy metadata in an isolated PostgreSQL schema."""
    database_url = postgres_test_url()
    if database_url is None:
        pytest.skip("PostgreSQL is required for billing concurrency coverage")
    schema_name = f"billing_metadata_{uuid.uuid4().hex}"
    admin_engine = create_async_engine(database_url)
    isolated_engine = create_async_engine(
        database_url,
        connect_args={"server_settings": {"search_path": schema_name}},
    )
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        async with isolated_engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
        yield async_sessionmaker(isolated_engine, expire_on_commit=False)
    finally:
        await isolated_engine.dispose()
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE')
            )
        await admin_engine.dispose()


async def seed_orgs(
    session_factory: SessionFactory,
    *,
    count: int,
    balance: Decimal = Decimal("0"),
    admission_ready: bool = False,
    with_stripe_customer: bool = False,
    billing_active: bool = False,
) -> list[tuple[str, str]]:
    suffix = uuid.uuid4().hex
    identities: list[tuple[str, str]] = []
    async with session_factory() as session:
        for index in range(count):
            user_id = f"usr_billing_race_{index}_{suffix}"
            org_id = f"org_billing_race_{index}_{suffix}"
            session.add(
                User(
                    id=user_id,
                    supabase_user_id=f"sup_billing_race_{index}_{suffix}",
                    email=f"billing-race-{index}-{suffix}@example.test",
                    display_name="Billing Race",
                )
            )
            await session.flush()
            session.add(
                Organization(
                    id=org_id,
                    name="Billing Race",
                    slug=f"billing-race-{index}-{suffix}",
                    created_by_user_id=user_id,
                )
            )
            await session.flush()
            state = OrganizationBillingState(
                organization_id=org_id,
                projected_spendable_balance_usd=balance,
                setup_status="ready" if admission_ready else "unprovisioned",
                metronome_customer_id=(
                    f"metro_customer_{index}_{suffix}" if admission_ready else None
                ),
                metronome_contract_id=(
                    f"metro_contract_{index}_{suffix}" if admission_ready else None
                ),
                stripe_customer_id=(
                    f"cus_{index}_{suffix}" if with_stripe_customer else None
                ),
            )
            if billing_active:
                now = datetime.now(tz=UTC)
                state.billing_policy_version = "savings_v1"
                state.activated_at = now
            session.add(state)
            identities.append((org_id, user_id))
        await session.commit()
    return identities


async def cleanup(
    session_factory: SessionFactory,
    identities: list[tuple[str, str]],
    *,
    notification_ids: tuple[str, ...] = (),
) -> None:
    organization_ids = [organization_id for organization_id, _ in identities]
    user_ids = [user_id for _, user_id in identities]
    async with session_factory() as session:
        if notification_ids:
            await session.execute(
                delete(MetronomeWebhookReceipt).where(
                    MetronomeWebhookReceipt.notification_id.in_(notification_ids)
                )
            )
        await session.execute(
            delete(RoutingRequestLease).where(
                RoutingRequestLease.organization_id.in_(organization_ids)
            )
        )
        await session.execute(
            delete(BillingFundingReceipt).where(
                BillingFundingReceipt.organization_id.in_(organization_ids)
            )
        )
        await session.execute(
            delete(RoutingBillingEvent).where(
                RoutingBillingEvent.organization_id.in_(organization_ids)
            )
        )
        await session.execute(
            delete(RoutingRequest).where(
                RoutingRequest.organization_id.in_(organization_ids)
            )
        )
        await session.execute(
            delete(OrganizationBillingState).where(
                OrganizationBillingState.organization_id.in_(organization_ids)
            )
        )
        await session.execute(
            delete(Organization).where(Organization.id.in_(organization_ids))
        )
        await session.execute(delete(User).where(User.id.in_(user_ids)))
        await session.commit()


def billing_event(
    *,
    event_id: str,
    organization_id: str,
    request_id: str,
    admitted_at: datetime,
    routing_request_id: str | None = None,
    router_fee_usd: Decimal = Decimal("0.2"),
    billable: bool = True,
) -> RoutingBillingEvent:
    provider_cost_usd = Decimal("1") if billable else Decimal("0")
    fee_usd = router_fee_usd if billable else Decimal("0")
    savings_usd = Decimal("2") if billable else Decimal("0")
    finalized_at = admitted_at + timedelta(seconds=5)
    return RoutingBillingEvent(
        id=event_id,
        organization_id=organization_id,
        routing_request_id=routing_request_id,
        request_id=request_id,
        billing_policy_version="savings_v1",
        event_schema_version=1,
        provider_attempts=[
            {
                "provider": "openai",
                "model": "openai/gpt-5-mini",
                "provider_key_source": "managed",
                "role": "primary",
                "attempt": 1,
                "outcome": "completed" if billable else "provider_failed",
                "provider_request_id": f"provider-{request_id}",
                "provider_input_tokens": 10 if billable else 0,
                "provider_cache_read_tokens": 2 if billable else 0,
                "provider_cache_write_tokens": 0,
                "provider_output_tokens": 5 if billable else 0,
                "provider_input_cost_usd": str(provider_cost_usd),
                "provider_cache_read_cost_usd": "0",
                "provider_cache_write_cost_usd": "0",
                "provider_output_cost_usd": "0",
                "provider_cost_usd": str(provider_cost_usd),
                "provider_pricing_known": True,
            }
        ],
        provider="openai",
        model="openai/gpt-5-mini",
        provider_key_source="managed",
        provider_request_id=f"provider-{request_id}",
        provider_input_tokens=10 if billable else 0,
        provider_cache_read_tokens=2 if billable else 0,
        provider_cache_write_tokens=0,
        provider_output_tokens=5 if billable else 0,
        provider_input_cost_usd=provider_cost_usd,
        provider_cache_read_cost_usd=Decimal("0"),
        provider_cache_write_cost_usd=Decimal("0"),
        provider_output_cost_usd=Decimal("0"),
        provider_cost_usd=provider_cost_usd,
        provider_pricing_known=True,
        billable_provider_cost_usd=provider_cost_usd,
        benchmark_replay_cost_usd=(
            provider_cost_usd + savings_usd if billable else Decimal("0")
        ),
        benchmark_pricing_known=True,
        raw_savings_usd=savings_usd,
        positive_savings_usd=savings_usd,
        router_fee_usd=fee_usd,
        customer_charge_usd=provider_cost_usd + fee_usd,
        terminal_outcome="completed" if billable else "provider_failed",
        admitted_at=admitted_at,
        finalized_at=finalized_at,
        delivery_status="pending" if billable else "not_billable",
        metronome_event_timestamp=finalized_at if billable else None,
    )


def routing_request(
    *,
    row_id: str,
    organization_id: str,
    request_id: str,
    admitted_at: datetime,
) -> RoutingRequest:
    return RoutingRequest(
        id=row_id,
        organization_id=organization_id,
        request_id=request_id,
        billing_policy_version="savings_v1",
        billing_terminal_outcome="completed",
        billing_provider_attempts=[
            {
                "provider": "openai",
                "model": "openai/gpt-5-mini",
                "provider_key_source": "managed",
                "role": "primary",
                "attempt": 1,
                "outcome": "completed",
                "provider_request_id": f"provider-{request_id}",
                "provider_input_tokens": 10,
                "provider_cache_read_tokens": 2,
                "provider_cache_write_tokens": 0,
                "provider_output_tokens": 5,
                "provider_input_cost_usd": "1",
                "provider_cache_read_cost_usd": "0",
                "provider_cache_write_cost_usd": "0",
                "provider_output_cost_usd": "0",
                "provider_cost_usd": "1",
                "provider_pricing_known": True,
            }
        ],
        admitted_at=admitted_at,
        completed_at=admitted_at + timedelta(seconds=5),
        stream=False,
        status="completed",
        message_count=1,
        has_tools=False,
        received_at=admitted_at,
    )


async def acquire(
    session_factory: SessionFactory,
    *,
    organization_id: str,
    request_id: str,
) -> RoutingLeaseAcquireResult:
    async with session_factory() as session:
        result = await acquire_routing_request_lease(
            session,
            organization_id=organization_id,
            request_id=request_id,
            lease_duration=timedelta(minutes=31),
        )
        await session.commit()
        return result


async def wait_until_database_time(
    session_factory: SessionFactory,
    target: datetime,
) -> None:
    """Wait against PostgreSQL wall time, independent of host clock skew."""
    async with session_factory() as session:
        while await database_wall_clock_now(session) < target:
            await asyncio.sleep(0.01)


async def wait_until_backend_is_lock_blocked(
    session_factory: SessionFactory,
    *,
    backend_pid: int,
) -> None:
    """Prove a contender reached its database lock before advancing time."""
    async with session_factory() as session:
        for _ in range(200):
            wait_event_type = await session.scalar(
                text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"),
                {"pid": backend_pid},
            )
            if wait_event_type == "Lock":
                return
            await asyncio.sleep(0.01)
    raise AssertionError("PostgreSQL contender did not block on the expected row lock.")


async def finalize(
    session_factory: SessionFactory,
    event: RoutingBillingEvent,
) -> BillingEventFinalizationResult:
    async with session_factory() as session:
        result = await finalize_routing_billing_event(session, event)
        await session.commit()
        return result

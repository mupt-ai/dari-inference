from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.db import (
    BillingFundingReceipt,
    BillingPurchaseOperation,
    Organization,
    OrganizationBillingState,
    RoutingBillingEvent,
    User,
    metadata,
)


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=UTC)
SessionFactory = async_sessionmaker[AsyncSession]


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@pytest.fixture
async def sqlite_sessions() -> AsyncIterator[SessionFactory]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def enable_foreign_keys(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.drop_all)
        await engine.dispose()


async def seed_organization(
    session: AsyncSession,
    suffix: str,
    *,
    with_billing_state: bool = True,
    projected_balance: Decimal = Decimal("20"),
    admission_ready: bool = False,
    billing_active: bool = False,
) -> str:
    user_id = f"usr_{suffix}"
    organization_id = f"org_{suffix}"
    session.add(
        User(
            id=user_id,
            supabase_user_id=f"sup_{suffix}",
            email=f"{suffix}@example.test",
            display_name=suffix,
        )
    )
    await session.flush()
    session.add(
        Organization(
            id=organization_id,
            name=suffix,
            slug=suffix,
            created_by_user_id=user_id,
        )
    )
    await session.flush()
    if with_billing_state:
        state = OrganizationBillingState(
            organization_id=organization_id,
            projected_spendable_balance_usd=projected_balance,
            setup_status="ready" if admission_ready else "unprovisioned",
            metronome_customer_id=(
                f"metro_customer_{suffix}" if admission_ready else None
            ),
            metronome_contract_id=(
                f"metro_contract_{suffix}" if admission_ready else None
            ),
        )
        if billing_active:
            state.billing_policy_version = "savings_v1"
            state.activated_at = NOW
        session.add(state)
    await session.commit()
    return organization_id


def billing_event(
    *,
    event_id: str,
    organization_id: str,
    request_id: str,
    routing_request_id: str | None = None,
    provider_cost: str = "1.0000000000",
    router_fee: str = "0.2000000000",
) -> RoutingBillingEvent:
    provider = Decimal(provider_cost)
    fee = Decimal(router_fee)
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
                "outcome": "completed",
                "provider_request_id": "provider-request",
                "provider_input_tokens": 10,
                "provider_cache_read_tokens": 2,
                "provider_cache_write_tokens": 0,
                "provider_output_tokens": 5,
                "provider_input_cost_usd": provider_cost,
                "provider_cache_read_cost_usd": "0",
                "provider_cache_write_cost_usd": "0",
                "provider_output_cost_usd": "0",
                "provider_cost_usd": provider_cost,
                "provider_pricing_known": True,
            }
        ],
        provider="openai",
        model="openai/gpt-5-mini",
        provider_key_source="managed",
        provider_request_id="provider-request",
        provider_input_tokens=10,
        provider_cache_read_tokens=2,
        provider_cache_write_tokens=0,
        provider_output_tokens=5,
        provider_input_cost_usd=provider,
        provider_cache_read_cost_usd=Decimal("0"),
        provider_cache_write_cost_usd=Decimal("0"),
        provider_output_cost_usd=Decimal("0"),
        provider_cost_usd=provider,
        provider_pricing_known=True,
        billable_provider_cost_usd=provider,
        benchmark_replay_cost_usd=provider + Decimal("2"),
        benchmark_pricing_known=True,
        raw_savings_usd=Decimal("2"),
        positive_savings_usd=Decimal("2"),
        router_fee_usd=fee,
        customer_charge_usd=provider + fee,
        terminal_outcome="completed",
        admitted_at=NOW,
        finalized_at=NOW + timedelta(seconds=5),
        delivery_status="pending",
        metronome_event_timestamp=NOW + timedelta(seconds=5),
    )


def funding_receipt(
    *,
    receipt_id: str,
    organization_id: str,
    source_id: str,
    trial_claim_key: str | None = None,
    funding_kind: str | None = None,
) -> BillingFundingReceipt:
    return BillingFundingReceipt(
        id=receipt_id,
        organization_id=organization_id,
        funding_kind=(
            funding_kind
            if funding_kind is not None
            else "trial"
            if trial_claim_key
            else "manual_purchase"
        ),
        source_id=source_id,
        requested_amount_usd=Decimal("10"),
        requested_expires_at=NOW + timedelta(days=365),
        status="pending",
        trial_claim_key=trial_claim_key,
        note="test funding",
    )


def purchase(
    *,
    operation_id: str,
    purchase_id: str,
    organization_id: str,
    amount: str = "25",
) -> BillingPurchaseOperation:
    return BillingPurchaseOperation(
        id=operation_id,
        purchase_id=purchase_id,
        organization_id=organization_id,
        amount_usd=Decimal(amount),
        requested_expires_at=NOW + timedelta(days=365),
        metronome_idempotency_key=f"metronome:{purchase_id}",
        status="pending",
    )

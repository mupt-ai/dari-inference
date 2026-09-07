from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import func, select

from agent_host.db import (
    BillingFundingReceipt,
    MetronomeWebhookReceipt,
    OrganizationBillingState,
    claim_metronome_webhook_receipt,
    insert_billing_funding_receipt_once,
    lock_organization_billing_state,
    release_billing_funding_receipt,
)

from billing_repository_postgres_test_support import (
    TEST_TIMEOUT_SECONDS,
    SessionFactory,
    billing_event,
    cleanup,
    finalize,
    postgres_sessions as postgres_sessions,
    seed_orgs,
    wait_until_backend_is_lock_blocked,
    wait_until_database_time,
)


@pytest.mark.asyncio
async def test_postgres_funding_and_webhook_claims_apply_once(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        with_stripe_customer=True,
        billing_active=True,
    )
    organization_id = identities[0][0]
    source_id = f"purchase-{uuid.uuid4().hex}"
    notification_id = f"notification-{uuid.uuid4().hex}"
    released_at = datetime.now(tz=UTC)
    expires_at = released_at + timedelta(days=365)
    try:

        async def insert_receipt(index: int):
            async with session_factory() as session:
                result = await insert_billing_funding_receipt_once(
                    session,
                    BillingFundingReceipt(
                        id=f"funding-{index}-{uuid.uuid4().hex}",
                        organization_id=organization_id,
                        funding_kind="manual_purchase",
                        source_id=source_id,
                        requested_amount_usd=Decimal("10"),
                        requested_expires_at=expires_at,
                        status="pending",
                        note="concurrent funding",
                    ),
                )
                await session.commit()
                return result

        receipts = await asyncio.wait_for(
            asyncio.gather(*(insert_receipt(index) for index in range(12))),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert sum(result.created for result in receipts) == 1
        receipt_id = receipts[0].record.id

        async def release() -> bool:
            async with session_factory() as session:
                result = await release_billing_funding_receipt(
                    session,
                    receipt_id=receipt_id,
                    organization_id=organization_id,
                    metronome_instrument_id=f"commit-{source_id}",
                    released_at=released_at,
                )
                await session.commit()
                return result.changed

        releases = await asyncio.wait_for(
            asyncio.gather(*(release() for _ in range(12))),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert sum(releases) == 1

        async def claim_notification() -> bool:
            async with session_factory() as session:
                now = datetime.now(tz=UTC)
                result = await claim_metronome_webhook_receipt(
                    session,
                    MetronomeWebhookReceipt(
                        notification_id=notification_id,
                        notification_type="commit.create",
                        received_at=now,
                        processed_at=now,
                    ),
                )
                await session.commit()
                return result.created

        claims = await asyncio.wait_for(
            asyncio.gather(*(claim_notification() for _ in range(12))),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert sum(claims) == 1

        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            assert state is not None
            assert state.projected_spendable_balance_usd == Decimal("10")
    finally:
        await cleanup(
            session_factory,
            identities,
            notification_ids=(notification_id,),
        )


@pytest.mark.asyncio
async def test_postgres_funding_insert_and_release_share_one_lock_order(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        with_stripe_customer=True,
        billing_active=True,
    )
    organization_id = identities[0][0]
    receipt_id = f"funding-lock-order-{uuid.uuid4().hex}"
    source_id = f"purchase-lock-order-{uuid.uuid4().hex}"
    released_at = datetime.now(tz=UTC)
    expires_at = released_at + timedelta(days=365)
    try:
        async with session_factory() as session:
            created = await insert_billing_funding_receipt_once(
                session,
                BillingFundingReceipt(
                    id=receipt_id,
                    organization_id=organization_id,
                    funding_kind="manual_purchase",
                    source_id=source_id,
                    requested_amount_usd=Decimal("10"),
                    requested_expires_at=expires_at,
                    status="pending",
                    note="lock-order race",
                ),
            )
            assert created.created is True
            await session.commit()

        async def duplicate_insert(index: int) -> tuple[str, bool]:
            async with session_factory() as session:
                result = await insert_billing_funding_receipt_once(
                    session,
                    BillingFundingReceipt(
                        id=f"duplicate-{index}-{uuid.uuid4().hex}",
                        organization_id=organization_id,
                        funding_kind="manual_purchase",
                        source_id=source_id,
                        requested_amount_usd=Decimal("10"),
                        requested_expires_at=expires_at,
                        status="pending",
                        note="lock-order race",
                    ),
                )
                await session.commit()
                return "insert", result.created

        async def release() -> tuple[str, bool]:
            async with session_factory() as session:
                result = await release_billing_funding_receipt(
                    session,
                    receipt_id=receipt_id,
                    organization_id=organization_id,
                    metronome_instrument_id=f"commit-{source_id}",
                    released_at=released_at,
                )
                await session.commit()
                return "release", result.changed

        operations = await asyncio.wait_for(
            asyncio.gather(
                *(
                    operation
                    for index in range(12)
                    for operation in (duplicate_insert(index), release())
                )
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert [value for kind, value in operations if kind == "insert"] == [False] * 12
        assert sum(value for kind, value in operations if kind == "release") == 1

        async with session_factory() as session:
            receipt_count = await session.scalar(
                select(func.count())
                .select_from(BillingFundingReceipt)
                .where(
                    BillingFundingReceipt.organization_id == organization_id,
                    BillingFundingReceipt.funding_kind == "manual_purchase",
                    BillingFundingReceipt.source_id == source_id,
                )
            )
            state = await session.get(OrganizationBillingState, organization_id)
            assert receipt_count == 1
            assert state is not None
            assert state.projected_spendable_balance_usd == Decimal("10")
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_charge_and_funding_race_is_serialized_and_bounded(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=8,
        with_stripe_customer=True,
        billing_active=True,
    )
    admitted_at = datetime.now(tz=UTC)
    expires_at = admitted_at + timedelta(days=365)
    cases = [
        (
            organization_id,
            f"charge-{index}-{uuid.uuid4().hex}",
            f"funding-{index}-{uuid.uuid4().hex}",
            f"purchase-{index}-{uuid.uuid4().hex}",
        )
        for index, (organization_id, _) in enumerate(identities)
    ]
    try:
        async with session_factory() as session:
            for organization_id, _, receipt_id, source_id in cases:
                result = await insert_billing_funding_receipt_once(
                    session,
                    BillingFundingReceipt(
                        id=receipt_id,
                        organization_id=organization_id,
                        funding_kind="manual_purchase",
                        source_id=source_id,
                        requested_amount_usd=Decimal("10"),
                        requested_expires_at=expires_at,
                        status="pending",
                        note="concurrent charge/funding order",
                    ),
                )
                assert result.created is True
            await session.commit()

        async def release(
            organization_id: str,
            receipt_id: str,
            source_id: str,
        ) -> bool:
            async with session_factory() as session:
                result = await release_billing_funding_receipt(
                    session,
                    receipt_id=receipt_id,
                    organization_id=organization_id,
                    metronome_instrument_id=f"commit-{source_id}",
                    released_at=admitted_at,
                )
                await session.commit()
                return result.changed

        operations = await asyncio.wait_for(
            asyncio.gather(
                *(
                    operation
                    for organization_id, request_id, receipt_id, source_id in cases
                    for operation in (
                        finalize(
                            session_factory,
                            billing_event(
                                event_id=f"event-{request_id}",
                                organization_id=organization_id,
                                request_id=request_id,
                                admitted_at=admitted_at,
                            ),
                        ),
                        release(organization_id, receipt_id, source_id),
                    )
                )
            ),
            timeout=TEST_TIMEOUT_SECONDS,
        )
        assert all(result.created for result in operations[::2])
        assert all(operations[1::2])

        async with session_factory() as session:
            balances = tuple(
                await session.scalars(
                    select(
                        OrganizationBillingState.projected_spendable_balance_usd
                    ).where(
                        OrganizationBillingState.organization_id.in_(
                            organization_id for organization_id, _ in identities
                        )
                    )
                )
            )
            # With no local debt ledger, either serialized order is valid. The
            # bounded difference is the single in-flight $1.20 request.
            assert set(map(Decimal, balances)) <= {
                Decimal("8.8"),
                Decimal("10"),
            }
    finally:
        await cleanup(session_factory, identities)


@pytest.mark.asyncio
async def test_postgres_expired_funding_releases_without_increment_after_lock_wait(
    postgres_sessions: SessionFactory,
) -> None:
    session_factory = postgres_sessions
    identities = await seed_orgs(
        session_factory,
        count=1,
        with_stripe_customer=True,
        billing_active=True,
    )
    organization_id = identities[0][0]
    receipt_id = f"funding-expiry-lock-{uuid.uuid4().hex}"
    backend_pid: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    try:
        async with session_factory() as setup:
            wall_now = await setup.scalar(select(func.clock_timestamp()))
            assert isinstance(wall_now, datetime)
            expires_at = wall_now + timedelta(seconds=1)
            inserted = await insert_billing_funding_receipt_once(
                setup,
                BillingFundingReceipt(
                    id=receipt_id,
                    organization_id=organization_id,
                    funding_kind="manual_purchase",
                    source_id=f"purchase-{receipt_id}",
                    requested_amount_usd=Decimal("10"),
                    requested_expires_at=expires_at,
                    status="pending",
                    note="blocked expiry cutoff",
                ),
            )
            assert inserted.created is True
            await setup.commit()

        async with session_factory() as lock_holder:
            await lock_organization_billing_state(
                lock_holder,
                organization_id=organization_id,
            )

            async def release_after_lock() -> tuple[bool, str]:
                async with session_factory() as contender:
                    pid = await contender.scalar(select(func.pg_backend_pid()))
                    assert isinstance(pid, int)
                    backend_pid.set_result(pid)
                    result = await release_billing_funding_receipt(
                        contender,
                        receipt_id=receipt_id,
                        organization_id=organization_id,
                        metronome_instrument_id=f"commit-{receipt_id}",
                        released_at=wall_now,
                    )
                    await contender.commit()
                    return result.changed, result.receipt.status

            task = asyncio.create_task(release_after_lock())
            pid = await asyncio.wait_for(backend_pid, timeout=5)
            await wait_until_backend_is_lock_blocked(
                session_factory,
                backend_pid=pid,
            )
            await wait_until_database_time(session_factory, expires_at)
            assert task.done() is False
            await lock_holder.commit()

            projection_incremented, status = await asyncio.wait_for(task, timeout=5)
            assert projection_incremented is False
            assert status == "released"

        async with session_factory() as session:
            state = await session.get(OrganizationBillingState, organization_id)
            assert state is not None
            assert state.projected_spendable_balance_usd == Decimal("0")
    finally:
        if "task" in locals():
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await cleanup(session_factory, identities)

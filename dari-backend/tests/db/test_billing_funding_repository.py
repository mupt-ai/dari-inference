"""Funding receipt identity and release tests."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from agent_host.db import (
    BillingFundingStateError,
    BillingRecordConflictError,
    OrganizationBillingState,
    attach_pending_funding_instrument,
    fail_billing_funding_receipt,
    insert_billing_funding_receipt_once,
    release_billing_funding_receipt,
)

from billing_repository_test_support import (
    NOW,
    SessionFactory,
    funding_receipt,
    seed_organization,
    sqlite_sessions as sqlite_sessions,
)


@pytest.mark.asyncio
async def test_receipt_claim_is_idempotent_and_globally_unique(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "funding_claim")
        proposed = funding_receipt(
            receipt_id="bfr_claim",
            organization_id=organization_id,
            source_id="purchase_claim",
        )
        first = await insert_billing_funding_receipt_once(session, proposed)
        await session.commit()
        second = await insert_billing_funding_receipt_once(
            session,
            funding_receipt(
                receipt_id="bfr_claim",
                organization_id=organization_id,
                source_id="purchase_claim",
            ),
        )
        assert first.created is True
        assert second.created is False

        conflict = funding_receipt(
            receipt_id="bfr_claim",
            organization_id=organization_id,
            source_id="purchase_claim",
        )
        conflict.requested_amount_usd = Decimal("11")
        with pytest.raises(BillingRecordConflictError):
            await insert_billing_funding_receipt_once(session, conflict)


@pytest.mark.asyncio
async def test_instrument_is_attach_once(sqlite_sessions: SessionFactory) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "funding_attach")
        await insert_billing_funding_receipt_once(
            session,
            funding_receipt(
                receipt_id="bfr_attach",
                organization_id=organization_id,
                source_id="purchase_attach",
            ),
        )
        first = await attach_pending_funding_instrument(
            session,
            receipt_id="bfr_attach",
            organization_id=organization_id,
            metronome_instrument_id="commit_attach",
        )
        duplicate = await attach_pending_funding_instrument(
            session,
            receipt_id="bfr_attach",
            organization_id=organization_id,
            metronome_instrument_id="commit_attach",
        )
        assert first.changed is True
        assert duplicate.changed is False
        with pytest.raises(BillingRecordConflictError):
            await attach_pending_funding_instrument(
                session,
                receipt_id="bfr_attach",
                organization_id=organization_id,
                metronome_instrument_id="commit_other",
            )


@pytest.mark.asyncio
async def test_release_increments_active_projection_once(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "funding_release",
            projected_balance=Decimal("2"),
            admission_ready=True,
            billing_active=True,
        )
        state = await session.get(OrganizationBillingState, organization_id)
        assert state is not None
        state.stripe_customer_id = "cus_funding"
        await insert_billing_funding_receipt_once(
            session,
            funding_receipt(
                receipt_id="bfr_release",
                organization_id=organization_id,
                source_id="purchase_release",
            ),
        )
        first = await release_billing_funding_receipt(
            session,
            receipt_id="bfr_release",
            organization_id=organization_id,
            metronome_instrument_id="commit_release",
            released_at=NOW,
        )
        duplicate = await release_billing_funding_receipt(
            session,
            receipt_id="bfr_release",
            organization_id=organization_id,
            metronome_instrument_id="commit_release",
            released_at=NOW,
        )
        assert first.changed is True
        assert duplicate.changed is False
        assert state.projected_spendable_balance_usd == Decimal("12")
        assert state.last_successful_payment_at is not None
        assert state.next_known_expiry_at is not None


@pytest.mark.asyncio
async def test_pre_activation_release_does_not_increment_projection(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "funding_legacy",
            projected_balance=Decimal("0"),
        )
        await insert_billing_funding_receipt_once(
            session,
            funding_receipt(
                receipt_id="bfr_legacy",
                organization_id=organization_id,
                source_id="grant_legacy",
                funding_kind="admin_grant",
            ),
        )
        result = await release_billing_funding_receipt(
            session,
            receipt_id="bfr_legacy",
            organization_id=organization_id,
            metronome_instrument_id="credit_legacy",
            released_at=NOW,
        )
        state = await session.get(OrganizationBillingState, organization_id)
        assert result.changed is False
        assert state is not None
        assert state.projected_spendable_balance_usd == 0


@pytest.mark.asyncio
async def test_expired_release_does_not_increment_projection(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(
            session,
            "funding_expired",
            billing_active=True,
        )
        receipt = funding_receipt(
            receipt_id="bfr_expired",
            organization_id=organization_id,
            source_id="grant_expired",
            funding_kind="admin_grant",
        )
        receipt.requested_expires_at = NOW - timedelta(seconds=1)
        await insert_billing_funding_receipt_once(session, receipt)
        result = await release_billing_funding_receipt(
            session,
            receipt_id=receipt.id,
            organization_id=organization_id,
            metronome_instrument_id="credit_expired",
            released_at=NOW,
        )
        assert result.changed is False


@pytest.mark.asyncio
async def test_failure_is_terminal(sqlite_sessions: SessionFactory) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "funding_failure")
        await insert_billing_funding_receipt_once(
            session,
            funding_receipt(
                receipt_id="bfr_failure",
                organization_id=organization_id,
                source_id="purchase_failure",
            ),
        )
        first = await fail_billing_funding_receipt(
            session,
            receipt_id="bfr_failure",
            organization_id=organization_id,
            error="Card declined.",
        )
        duplicate = await fail_billing_funding_receipt(
            session,
            receipt_id="bfr_failure",
            organization_id=organization_id,
            error="Card declined.",
        )
        assert first.changed is True
        assert duplicate.changed is False
        with pytest.raises(BillingFundingStateError):
            await release_billing_funding_receipt(
                session,
                receipt_id="bfr_failure",
                organization_id=organization_id,
                metronome_instrument_id="commit_failure",
                released_at=NOW,
            )

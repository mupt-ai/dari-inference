"""Durable purchase operation transition tests."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from agent_host.db import (
    BillingPurchaseOperation,
    BillingRecordConflictError,
    apply_billing_purchase_evidence,
    insert_billing_purchase_operation_once,
)
from billing_repository_test_support import (
    NOW,
    SessionFactory,
    seed_organization,
)
from billing_repository_test_support import (
    sqlite_sessions as sqlite_sessions,
)


def _purchase(*, organization_id: str, purchase_id: str = "purchase_one"):
    return BillingPurchaseOperation(
        id=f"bpo_{purchase_id}",
        purchase_id=purchase_id,
        organization_id=organization_id,
        amount_usd=Decimal("10"),
        requested_expires_at=NOW + timedelta(days=365),
        metronome_idempotency_key=f"key_{purchase_id}",
        status="pending",
    )


@pytest.mark.asyncio
async def test_purchase_claim_is_idempotent_and_immutable(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "purchase_claim")
        first = await insert_billing_purchase_operation_once(
            session,
            _purchase(organization_id=organization_id),
        )
        await session.commit()
        same = await insert_billing_purchase_operation_once(
            session,
            _purchase(organization_id=organization_id),
        )
        assert first.created is True
        assert same.created is False

        conflicting = _purchase(organization_id=organization_id)
        conflicting.amount_usd = Decimal("11")
        with pytest.raises(BillingRecordConflictError):
            await insert_billing_purchase_operation_once(session, conflicting)


@pytest.mark.asyncio
async def test_purchase_evidence_attaches_once_and_reaches_success(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "purchase_success")
        await insert_billing_purchase_operation_once(
            session,
            _purchase(organization_id=organization_id),
        )
        action = await apply_billing_purchase_evidence(
            session,
            organization_id=organization_id,
            purchase_id="purchase_one",
            target_status="action_required",
            metronome_commit_id="commit_one",
            metronome_invoice_id="invoice_one",
            stripe_payment_intent_id="pi_one",
        )
        assert action.transitioned is True
        assert action.operation.status == "action_required"

        succeeded = await apply_billing_purchase_evidence(
            session,
            organization_id=organization_id,
            purchase_id="purchase_one",
            target_status="succeeded",
            metronome_commit_id="commit_one",
            metronome_invoice_id="invoice_one",
            stripe_payment_intent_id="pi_one",
        )
        assert succeeded.transitioned is True
        assert succeeded.operation.status == "succeeded"
        assert succeeded.operation.completed_at is not None


@pytest.mark.asyncio
async def test_declined_purchase_is_terminal(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "purchase_decline")
        await insert_billing_purchase_operation_once(
            session,
            _purchase(organization_id=organization_id),
        )
        failed = await apply_billing_purchase_evidence(
            session,
            organization_id=organization_id,
            purchase_id="purchase_one",
            target_status="failed",
            failure_code="payment_method_required",
            last_error="Card declined.",
        )
        late = await apply_billing_purchase_evidence(
            session,
            organization_id=organization_id,
            purchase_id="purchase_one",
            target_status="succeeded",
            metronome_commit_id="commit_late",
            metronome_invoice_id="invoice_late",
            stripe_payment_intent_id="pi_late",
        )
        assert failed.operation.status == "failed"
        assert late.transitioned is False
        assert late.operation.status == "failed"
        assert late.operation.metronome_commit_id is None


@pytest.mark.asyncio
async def test_external_purchase_identity_cannot_change(
    sqlite_sessions: SessionFactory,
) -> None:
    async with sqlite_sessions() as session:
        organization_id = await seed_organization(session, "purchase_identity")
        await insert_billing_purchase_operation_once(
            session,
            _purchase(organization_id=organization_id),
        )
        await apply_billing_purchase_evidence(
            session,
            organization_id=organization_id,
            purchase_id="purchase_one",
            target_status="pending",
            metronome_commit_id="commit_one",
        )
        with pytest.raises(BillingRecordConflictError):
            await apply_billing_purchase_evidence(
                session,
                organization_id=organization_id,
                purchase_id="purchase_one",
                target_status="pending",
                metronome_commit_id="commit_other",
            )

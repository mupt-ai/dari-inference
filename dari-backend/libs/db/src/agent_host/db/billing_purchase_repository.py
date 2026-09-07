"""Durable customer purchase operation persistence."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.domain import BillingPurchaseStatus

from .billing_models import BillingPurchaseOperation
from .billing_repository_support import (
    BillingFundingStateError,
    BillingRecordConflictError,
    BillingRepositoryError,
    IdempotentRecordResult,
    assert_fields_match,
    database_wall_clock_now,
    insert_do_nothing,
    require_aware_datetime,
    require_transient,
)
from .billing_state_repository import lock_organization_billing_state

_PURCHASE_IMMUTABLE_FIELDS = (
    "purchase_id",
    "organization_id",
    "amount_usd",
    "requested_expires_at",
    "metronome_idempotency_key",
)


@dataclass(frozen=True, slots=True)
class BillingPurchaseTransitionResult:
    """Result of applying authoritative evidence to one purchase workflow."""

    operation: BillingPurchaseOperation
    transitioned: bool


async def insert_billing_purchase_operation_once(
    session: AsyncSession,
    proposed: BillingPurchaseOperation,
) -> IdempotentRecordResult[BillingPurchaseOperation]:
    """Claim a client purchase ID before any external contract edit.

    ``requested_expires_at`` is server-derived. An idempotent caller must use
    the persisted winner returned here instead of recalculating its expiry.
    """
    require_transient(proposed)
    require_aware_datetime(
        proposed.requested_expires_at,
        field="requested_expires_at",
    )
    if proposed.status != "pending":
        raise BillingRepositoryError("A purchase operation must start pending.")
    if any(
        value is not None
        for value in (
            proposed.metronome_commit_id,
            proposed.metronome_invoice_id,
            proposed.stripe_payment_intent_id,
            proposed.failure_code,
            proposed.last_error,
            proposed.completed_at,
        )
    ):
        raise BillingRepositoryError(
            "A purchase operation must start without payment side effects."
        )
    await lock_organization_billing_state(
        session,
        organization_id=proposed.organization_id,
    )
    created = await insert_do_nothing(session, proposed)
    winner = await session.scalar(
        select(BillingPurchaseOperation)
        .where(
            BillingPurchaseOperation.organization_id == proposed.organization_id,
            BillingPurchaseOperation.purchase_id == proposed.purchase_id,
        )
        .with_for_update()
    )
    if winner is None:
        raise BillingRecordConflictError(
            "Purchase conflicted with another active purchase or external identity."
        )
    assert_fields_match(
        winner,
        proposed,
        fields=_PURCHASE_IMMUTABLE_FIELDS,
        record_name="purchase operation",
    )
    return IdempotentRecordResult(record=winner, created=created)


async def apply_billing_purchase_evidence(
    session: AsyncSession,
    *,
    organization_id: str,
    purchase_id: str,
    target_status: BillingPurchaseStatus,
    metronome_commit_id: str | None = None,
    metronome_invoice_id: str | None = None,
    stripe_payment_intent_id: str | None = None,
    failure_code: str | None = None,
    last_error: str | None = None,
) -> BillingPurchaseTransitionResult:
    """Advance one purchase from authoritative provider evidence.

    External identities are attach-once. Terminal states ignore every late
    notification; retrying a declined purchase requires a new purchase ID.
    """
    await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    operation = await session.scalar(
        select(BillingPurchaseOperation)
        .where(
            BillingPurchaseOperation.organization_id == organization_id,
            BillingPurchaseOperation.purchase_id == purchase_id,
        )
        .with_for_update()
    )
    if operation is None:
        raise BillingRecordConflictError(
            "Purchase belongs to another organization or does not exist."
        )
    if operation.status in {"succeeded", "failed"}:
        return BillingPurchaseTransitionResult(
            operation=operation,
            transitioned=False,
        )
    supplied_identities = {
        "metronome_commit_id": metronome_commit_id,
        "metronome_invoice_id": metronome_invoice_id,
        "stripe_payment_intent_id": stripe_payment_intent_id,
    }
    _assert_purchase_external_identities(operation, supplied_identities)

    if target_status == operation.status and all(
        value is None or getattr(operation, field) == value
        for field, value in supplied_identities.items()
    ):
        return BillingPurchaseTransitionResult(
            operation=operation,
            transitioned=False,
        )
    resulting_identities = {
        field: value if value is not None else getattr(operation, field)
        for field, value in supplied_identities.items()
    }
    if target_status == "action_required" and (
        any(value is None for value in resulting_identities.values())
    ):
        raise BillingFundingStateError(
            "Action-required purchase evidence needs commit, invoice, and PaymentIntent IDs."
        )
    if target_status == "succeeded" and any(
        value is None for value in resulting_identities.values()
    ):
        raise BillingFundingStateError(
            "Successful purchase evidence needs commit, invoice, and PaymentIntent IDs."
        )
    for field, value in supplied_identities.items():
        if value is not None:
            setattr(operation, field, value)
    now = await database_wall_clock_now(session)
    operation.status = target_status
    operation.failure_code = failure_code if target_status == "failed" else None
    operation.last_error = last_error if target_status == "failed" else None
    operation.completed_at = now if target_status in {"succeeded", "failed"} else None
    operation.updated_at = now
    await session.flush()
    return BillingPurchaseTransitionResult(operation=operation, transitioned=True)


def _assert_purchase_external_identities(
    operation: BillingPurchaseOperation,
    supplied: dict[str, str | None],
) -> None:
    for field, value in supplied.items():
        existing = getattr(operation, field)
        if existing is not None and value is not None and existing != value:
            raise BillingRecordConflictError(
                f"Purchase external identity {field} cannot be replaced."
            )

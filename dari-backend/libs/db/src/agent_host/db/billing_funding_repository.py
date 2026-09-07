"""Funding receipt claims and one-time projection release."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .billing_models import BillingFundingReceipt, OrganizationBillingState
from .billing_repository_support import (
    BillingFundingReceiptNotFoundError,
    BillingFundingStateError,
    BillingRecordConflictError,
    BillingRepositoryError,
    IdempotentRecordResult,
    assert_fields_match,
    database_wall_clock_now,
    insert_do_nothing,
    normalized_datetime,
    require_aware_datetime,
    require_transient,
)
from .billing_state_repository import lock_organization_billing_state

_FUNDING_IMMUTABLE_FIELDS = (
    "organization_id",
    "funding_kind",
    "source_id",
    "trial_claim_key",
    "requested_amount_usd",
    "requested_expires_at",
    "actor_user_id",
    "note",
)


@dataclass(frozen=True, slots=True)
class FundingMutationResult:
    """The receipt after one idempotent mutation and whether it changed."""

    receipt: BillingFundingReceipt
    changed: bool


async def insert_billing_funding_receipt_once(
    session: AsyncSession,
    proposed: BillingFundingReceipt,
) -> IdempotentRecordResult[BillingFundingReceipt]:
    """Claim one organization-scoped funding source idempotently."""
    require_transient(proposed)
    require_aware_datetime(proposed.requested_expires_at, field="requested_expires_at")
    if proposed.status != "pending" or proposed.metronome_instrument_id is not None:
        raise BillingRepositoryError(
            "A funding receipt must start pending without an instrument."
        )
    await lock_organization_billing_state(
        session, organization_id=proposed.organization_id
    )
    created = await insert_do_nothing(session, proposed)
    winner = await session.scalar(
        select(BillingFundingReceipt)
        .where(
            BillingFundingReceipt.organization_id == proposed.organization_id,
            BillingFundingReceipt.funding_kind == proposed.funding_kind,
            BillingFundingReceipt.source_id == proposed.source_id,
        )
        .with_for_update()
    )
    if winner is None:
        raise BillingRecordConflictError(
            "Funding receipt conflicted with another unique claim."
        )
    assert_fields_match(
        winner,
        proposed,
        fields=_FUNDING_IMMUTABLE_FIELDS,
        record_name="funding receipt",
    )
    return IdempotentRecordResult(record=winner, created=created)


async def attach_pending_funding_instrument(
    session: AsyncSession,
    *,
    receipt_id: str,
    organization_id: str,
    metronome_instrument_id: str,
) -> FundingMutationResult:
    """Attach the stable Metronome identity without releasing balance."""
    instrument_id = metronome_instrument_id.strip()
    if not instrument_id:
        raise ValueError("metronome_instrument_id must be non-empty.")
    await lock_organization_billing_state(session, organization_id=organization_id)
    receipt = await _locked_receipt(session, receipt_id=receipt_id)
    _require_receipt_owner(receipt, organization_id=organization_id)
    if receipt.metronome_instrument_id == instrument_id:
        return FundingMutationResult(receipt=receipt, changed=False)
    if receipt.metronome_instrument_id is not None or receipt.status != "pending":
        raise BillingRecordConflictError(
            "Funding receipt cannot replace its Metronome instrument."
        )
    try:
        async with session.begin_nested():
            receipt.metronome_instrument_id = instrument_id
            receipt.updated_at = await database_wall_clock_now(session)
            await session.flush()
    except IntegrityError as exc:
        raise BillingRecordConflictError(
            "Metronome funding instrument belongs to another receipt."
        ) from exc
    return FundingMutationResult(receipt=receipt, changed=True)


async def release_billing_funding_receipt(
    session: AsyncSession,
    *,
    receipt_id: str,
    organization_id: str,
    metronome_instrument_id: str,
    released_at: datetime,
) -> FundingMutationResult:
    """Release one provider-confirmed instrument and increment the cache once."""
    instrument_id = metronome_instrument_id.strip()
    if not instrument_id:
        raise ValueError("metronome_instrument_id must be non-empty.")
    require_aware_datetime(released_at, field="released_at")
    released_at = normalized_datetime(released_at)
    state = await lock_organization_billing_state(
        session, organization_id=organization_id
    )
    receipt = await _locked_receipt(session, receipt_id=receipt_id)
    _require_receipt_owner(receipt, organization_id=organization_id)
    if receipt.status == "released":
        if receipt.metronome_instrument_id != instrument_id:
            raise BillingRecordConflictError(
                "Released funding receipt names another Metronome instrument."
            )
        return FundingMutationResult(receipt=receipt, changed=False)
    if receipt.status != "pending":
        raise BillingFundingStateError(
            f"Funding receipt in {receipt.status!r} cannot be released."
        )
    if receipt.metronome_instrument_id not in {None, instrument_id}:
        raise BillingRecordConflictError(
            "Funding receipt names another Metronome instrument."
        )
    mutation_at = await database_wall_clock_now(session)
    try:
        async with session.begin_nested():
            receipt.metronome_instrument_id = instrument_id
            receipt.status = "released"
            receipt.updated_at = mutation_at
            await session.flush()
    except IntegrityError as exc:
        raise BillingRecordConflictError(
            "Metronome funding instrument belongs to another receipt."
        ) from exc

    expires_at = normalized_datetime(receipt.requested_expires_at)
    incremented = (
        state.billing_policy_version == "savings_v1" and expires_at > mutation_at
    )
    if incremented:
        state.projected_spendable_balance_usd = Decimal(
            state.projected_spendable_balance_usd
        ) + Decimal(receipt.requested_amount_usd)
        state.last_local_increment_at = mutation_at
    if receipt.funding_kind in {"manual_purchase", "auto_reload"}:
        if state.stripe_customer_id is None:
            raise BillingFundingStateError(
                "Paid funding cannot release without a Stripe Customer."
            )
        if (
            state.last_successful_payment_at is None
            or normalized_datetime(state.last_successful_payment_at) < released_at
        ):
            state.last_successful_payment_at = released_at
    await refresh_next_known_funding_expiry_locked(
        session, state=state, now=mutation_at
    )
    state.updated_at = mutation_at
    return FundingMutationResult(receipt=receipt, changed=incremented)


async def fail_billing_funding_receipt(
    session: AsyncSession,
    *,
    receipt_id: str,
    organization_id: str,
    error: str,
) -> FundingMutationResult:
    """Terminally fail one pending claim; the error is reported by its caller."""
    if not error.strip():
        raise ValueError("error must be non-empty.")
    state = await lock_organization_billing_state(
        session, organization_id=organization_id
    )
    receipt = await _locked_receipt(session, receipt_id=receipt_id)
    _require_receipt_owner(receipt, organization_id=organization_id)
    if receipt.status == "failed":
        return FundingMutationResult(receipt=receipt, changed=False)
    if receipt.status != "pending":
        raise BillingFundingStateError(
            f"Funding receipt in {receipt.status!r} cannot be failed."
        )
    receipt.status = "failed"
    receipt.updated_at = await database_wall_clock_now(session)
    state.updated_at = receipt.updated_at
    return FundingMutationResult(receipt=receipt, changed=True)


async def list_stale_pending_funding_receipt_ids(
    session: AsyncSession,
    *,
    due_before: datetime,
    limit: int,
) -> tuple[str, ...]:
    require_aware_datetime(due_before, field="due_before")
    if not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000.")
    return tuple(
        await session.scalars(
            select(BillingFundingReceipt.id)
            .where(
                BillingFundingReceipt.status == "pending",
                BillingFundingReceipt.created_at <= due_before,
            )
            .order_by(BillingFundingReceipt.created_at, BillingFundingReceipt.id)
            .limit(limit)
        )
    )


async def refresh_next_known_funding_expiry_locked(
    session: AsyncSession,
    *,
    state: OrganizationBillingState,
    now: datetime,
) -> datetime | None:
    require_aware_datetime(now, field="now")
    now = normalized_datetime(now)
    next_expiry = await session.scalar(
        select(func.min(BillingFundingReceipt.requested_expires_at)).where(
            BillingFundingReceipt.organization_id == state.organization_id,
            BillingFundingReceipt.status == "released",
            BillingFundingReceipt.requested_expires_at > now,
        )
    )
    state.next_known_expiry_at = (
        normalized_datetime(next_expiry) if isinstance(next_expiry, datetime) else None
    )
    return state.next_known_expiry_at


async def _locked_receipt(
    session: AsyncSession, *, receipt_id: str
) -> BillingFundingReceipt:
    receipt = await session.scalar(
        select(BillingFundingReceipt)
        .where(BillingFundingReceipt.id == receipt_id)
        .with_for_update()
    )
    if receipt is None:
        raise BillingFundingReceiptNotFoundError(
            f"Unknown funding receipt {receipt_id!r}."
        )
    return receipt


def _require_receipt_owner(
    receipt: BillingFundingReceipt, *, organization_id: str
) -> None:
    if receipt.organization_id != organization_id:
        raise BillingRecordConflictError(
            "Funding receipt belongs to a different organization."
        )

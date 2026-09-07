"""Mutations of one organization's billing state row."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.domain import (
    BILLING_POLICY_VERSION_VALUES,
    billing_policy_updates_projection,
)

from .billing_models import OrganizationBillingState, RoutingBillingEvent
from .billing_repository_support import (
    BillingFundingStateError,
    BillingNewFundingBlockedError,
    BillingRecordConflictError,
    IdempotentRecordResult,
    OrganizationBillingStateNotFoundError,
    assert_fields_match,
    database_now,
    database_wall_clock_now,
    insert_do_nothing,
    normalized_datetime,
    require_aware_datetime,
    require_transient,
)

_EXTERNAL_ID_FIELDS = (
    "metronome_customer_id",
    "metronome_contract_id",
    "stripe_customer_id",
)


@dataclass(frozen=True, slots=True)
class BillingStateMutationResult:
    """One serialized organization billing-state mutation."""

    state: OrganizationBillingState
    changed: bool
    accepted: bool = True


async def organization_id_for_stripe_customer(
    session: AsyncSession,
    *,
    stripe_customer_id: str,
) -> str | None:
    """Resolve the organization owning one globally unique Stripe Customer."""
    stripe_customer_id = stripe_customer_id.strip()
    if not stripe_customer_id:
        raise ValueError("stripe_customer_id must be non-empty.")
    return await session.scalar(
        select(OrganizationBillingState.organization_id).where(
            OrganizationBillingState.stripe_customer_id == stripe_customer_id
        )
    )


async def lock_organization_billing_state(
    session: AsyncSession,
    *,
    organization_id: str,
) -> OrganizationBillingState:
    """Lock and return the pre-provisioned organization projection row."""
    state = await session.scalar(
        select(OrganizationBillingState)
        .where(OrganizationBillingState.organization_id == organization_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if state is None:
        raise OrganizationBillingStateNotFoundError(
            f"Billing state is not provisioned for organization {organization_id!r}."
        )
    return state


async def create_organization_billing_state_once(
    session: AsyncSession,
    proposed: OrganizationBillingState,
) -> IdempotentRecordResult[OrganizationBillingState]:
    """Create one explicit projection row without mutating an existing row."""
    require_transient(proposed)
    created = await insert_do_nothing(session, proposed)
    winner = await session.get(
        OrganizationBillingState,
        proposed.organization_id,
        populate_existing=True,
    )
    if winner is None:
        raise BillingRecordConflictError(
            "Organization billing state conflicted with another external identity."
        )
    assert_fields_match(
        winner,
        proposed,
        fields=_EXTERNAL_ID_FIELDS,
        record_name="organization billing state",
        only_supplied=True,
    )
    return IdempotentRecordResult(record=winner, created=created)


async def record_stripe_customer_once(
    session: AsyncSession,
    *,
    organization_id: str,
    stripe_customer_id: str,
) -> BillingStateMutationResult:
    """Attach one Stripe Customer identity without permitting replacement."""
    if not stripe_customer_id.strip():
        raise ValueError("stripe_customer_id must be non-empty.")
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.stripe_customer_id is not None:
        if state.stripe_customer_id != stripe_customer_id:
            raise BillingRecordConflictError(
                "Organization Stripe Customer identity cannot be replaced."
            )
        return BillingStateMutationResult(state=state, changed=False)

    try:
        async with session.begin_nested():
            changed_at = await database_wall_clock_now(session)
            state.stripe_customer_id = stripe_customer_id
            state.updated_at = changed_at
            await session.flush()
    except IntegrityError as exc:
        owner = await session.scalar(
            select(OrganizationBillingState.organization_id).where(
                OrganizationBillingState.stripe_customer_id == stripe_customer_id
            )
        )
        if owner is not None and owner != organization_id:
            raise BillingRecordConflictError(
                "Stripe Customer identity is already attached to another organization."
            ) from exc
        raise
    return BillingStateMutationResult(state=state, changed=True)


def require_locked_new_funding_allowed(state: OrganizationBillingState) -> None:
    """Reject new funding while an explicit risk block is active."""
    if new_funding_is_blocked(state):
        raise BillingNewFundingBlockedError(
            "Resolve the organization's billing hold before adding new funding."
        )


def new_funding_is_blocked(state: OrganizationBillingState) -> bool:
    return state.risk_block_reason is not None


async def set_organization_risk_block(
    session: AsyncSession,
    *,
    organization_id: str,
    reason: str,
) -> BillingStateMutationResult:
    """Block new funding and stop auto-reload; an existing reason is kept."""
    reason = reason.strip()
    if not reason:
        raise ValueError("reason must be non-empty.")
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.risk_block_reason is not None:
        return BillingStateMutationResult(
            state=state,
            changed=False,
            accepted=state.risk_block_reason == reason,
        )
    changed_at = await database_wall_clock_now(session)
    state.risk_block_reason = reason
    state.risk_blocked_at = changed_at
    if state.auto_reload_operational_status != "disabled":
        state.auto_reload_operational_status = "failed"
        state.auto_reload_attention_reason = reason
        state.auto_reload_action_payment_intent_id = None
    state.updated_at = changed_at
    return BillingStateMutationResult(state=state, changed=True)


async def clear_organization_risk_block(
    session: AsyncSession,
    *,
    organization_id: str,
) -> BillingStateMutationResult:
    """Allow new funding again; auto-reload stays off until re-enabled."""
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.risk_block_reason is None:
        return BillingStateMutationResult(state=state, changed=False)
    changed_at = await database_wall_clock_now(session)
    state.risk_block_reason = None
    state.risk_blocked_at = None
    state.updated_at = changed_at
    return BillingStateMutationResult(state=state, changed=True)


type AutoReloadOperationalOutcome = Literal[
    "disabled",
    "pending",
    "enabled",
    "action_required",
    "failed",
]


async def request_organization_auto_reload(
    session: AsyncSession,
    *,
    organization_id: str,
) -> BillingStateMutationResult:
    """Record customer intent before the provider edit begins."""
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.stripe_customer_id is None:
        raise BillingFundingStateError(
            "Auto-reload requires a recorded Stripe Customer identity."
        )
    require_locked_new_funding_allowed(state)
    desired = (True, "pending", None, None)
    current = (
        state.auto_reload_requested,
        state.auto_reload_operational_status,
        state.auto_reload_attention_reason,
        state.auto_reload_action_payment_intent_id,
    )
    if current == desired:
        return BillingStateMutationResult(state=state, changed=False)
    changed_at = await database_wall_clock_now(session)
    state.auto_reload_requested = True
    state.auto_reload_operational_status = "pending"
    state.auto_reload_attention_reason = None
    state.auto_reload_action_payment_intent_id = None
    state.updated_at = changed_at
    return BillingStateMutationResult(state=state, changed=True)


async def disable_organization_auto_reload(
    session: AsyncSession,
    *,
    organization_id: str,
) -> BillingStateMutationResult:
    """Record disabled intent before the provider edit begins."""
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    desired = (False, "pending", None, None)
    current = (
        state.auto_reload_requested,
        state.auto_reload_operational_status,
        state.auto_reload_attention_reason,
        state.auto_reload_action_payment_intent_id,
    )
    if current == desired:
        return BillingStateMutationResult(state=state, changed=False)
    changed_at = await database_wall_clock_now(session)
    state.auto_reload_requested = False
    state.auto_reload_operational_status = "pending"
    state.auto_reload_attention_reason = None
    state.auto_reload_action_payment_intent_id = None
    state.updated_at = changed_at
    return BillingStateMutationResult(state=state, changed=True)


async def apply_authoritative_auto_reload_outcome(
    session: AsyncSession,
    *,
    organization_id: str,
    expected_requested: bool = True,
    operational_status: AutoReloadOperationalOutcome,
    payment_intent_id: str | None = None,
    attention_reason: str | None = None,
) -> BillingStateMutationResult:
    """Apply one provider readback or payment webhook to current customer intent."""
    if operational_status == "action_required":
        if payment_intent_id is None or not payment_intent_id.strip():
            raise BillingFundingStateError(
                "An action-required reload outcome needs a PaymentIntent ID."
            )
    elif payment_intent_id is not None:
        raise BillingFundingStateError(
            "Only an action-required reload outcome may carry a PaymentIntent ID."
        )
    if attention_reason is not None and not attention_reason.strip():
        raise ValueError("attention_reason must be non-empty when supplied.")

    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.auto_reload_requested != expected_requested:
        return BillingStateMutationResult(state=state, changed=False, accepted=False)
    if expected_requested and new_funding_is_blocked(state):
        desired = ("failed", "billing_hold", None)
    else:
        desired = (
            operational_status,
            attention_reason
            if operational_status in {"action_required", "failed"}
            else None,
            payment_intent_id if operational_status == "action_required" else None,
        )
    current = (
        state.auto_reload_operational_status,
        state.auto_reload_attention_reason,
        state.auto_reload_action_payment_intent_id,
    )
    if current == desired:
        return BillingStateMutationResult(state=state, changed=False)
    changed_at = await database_wall_clock_now(session)
    (
        state.auto_reload_operational_status,
        state.auto_reload_attention_reason,
        state.auto_reload_action_payment_intent_id,
    ) = desired
    state.updated_at = changed_at
    return BillingStateMutationResult(state=state, changed=True)


async def record_payment_method_setup_session(
    session: AsyncSession,
    *,
    organization_id: str,
    stripe_customer_id: str,
    checkout_session_id: str,
) -> None:
    """Make one Checkout session the organization's current card setup."""
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.stripe_customer_id != stripe_customer_id:
        raise BillingRecordConflictError(
            "Payment-method setup customer differs from billing state."
        )
    if state.payment_method_setup_session_id == checkout_session_id:
        return
    now = await database_wall_clock_now(session)
    state.payment_method_setup_session_id = checkout_session_id
    state.payment_method_desired_id = state.payment_method_confirmed_id
    state.updated_at = now


async def claim_payment_method_setup_card(
    session: AsyncSession,
    *,
    organization_id: str,
    stripe_customer_id: str,
    checkout_session_id: str,
    payment_method_id: str,
) -> Literal["apply", "completed", "superseded"]:
    """Record the card command or identify a harmless stale completion."""
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.stripe_customer_id != stripe_customer_id:
        raise BillingRecordConflictError(
            "Payment-method setup customer differs from billing state."
        )
    if state.payment_method_setup_session_id is None:
        if (
            state.payment_method_confirmed_id is not None
            and state.payment_method_desired_id == state.payment_method_confirmed_id
        ):
            return (
                "completed"
                if state.payment_method_confirmed_id == payment_method_id
                else "superseded"
            )
        raise BillingRecordConflictError(
            "Payment-method setup session is no longer current."
        )
    if state.payment_method_setup_session_id != checkout_session_id:
        return "superseded"
    if state.payment_method_desired_id == payment_method_id:
        return "apply"
    now = await database_wall_clock_now(session)
    state.payment_method_desired_id = payment_method_id
    state.updated_at = now
    return "apply"


async def confirm_payment_method_setup_card(
    session: AsyncSession,
    *,
    organization_id: str,
    checkout_session_id: str,
    payment_method_id: str,
) -> bool:
    """Accept the provider result once and close the active setup session."""
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    if state.payment_method_setup_session_id is None:
        if (
            state.payment_method_desired_id == payment_method_id
            and state.payment_method_confirmed_id == payment_method_id
        ):
            return False
        raise BillingRecordConflictError(
            "Payment-method setup completion conflicts with billing state."
        )
    if (
        state.payment_method_setup_session_id != checkout_session_id
        or state.payment_method_desired_id != payment_method_id
    ):
        raise BillingRecordConflictError(
            "Payment-method setup completion is not the current command."
        )
    now = await database_wall_clock_now(session)
    state.payment_method_confirmed_id = payment_method_id
    state.payment_method_setup_session_id = None
    state.updated_at = now
    return True


ADMISSION_REPAIR_INTERVAL = timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class BalanceObservationResult:
    state: OrganizationBillingState
    accepted: bool


async def clamp_projected_spendable_balance(
    session: AsyncSession,
    *,
    organization_id: str,
    ceiling_usd: Decimal,
) -> bool:
    """Apply a conservative webhook hint without ever increasing the cache."""
    ceiling = Decimal(ceiling_usd)
    if not ceiling.is_finite() or ceiling < 0:
        raise ValueError("ceiling_usd must be finite and non-negative.")
    state = await lock_organization_billing_state(
        session,
        organization_id=organization_id,
    )
    current = Decimal(state.projected_spendable_balance_usd)
    if current <= ceiling:
        return False
    state.projected_spendable_balance_usd = ceiling
    state.updated_at = await database_wall_clock_now(session)
    return True


# Canonical events on these policy versions decrement the projection when
# they are finalized (see billing_policy_updates_projection).
PROJECTION_UPDATING_POLICY_VERSIONS: tuple[str, ...] = tuple(
    version for version in BILLING_POLICY_VERSION_VALUES
    if billing_policy_updates_projection(version)
)


async def snapshot_balance_projection(
    session: AsyncSession,
    *,
    organization_id: str,
) -> datetime:
    """Capture the database-clock start of an external balance read."""
    await lock_organization_billing_state(session, organization_id=organization_id)
    return await database_now(session)


async def apply_authoritative_balance_observation(
    session: AsyncSession,
    *,
    organization_id: str,
    balance_usd: Decimal,
    read_started_at: datetime,
) -> BalanceObservationResult:
    """Replace the cache with a Metronome read, without losing local writes.

    Funding increments fence the read: one that started before the last
    increment is rejected, since it cannot know about the credit. Charges are
    folded forward instead: every local charge Metronome had not ingested when
    the read started, whether still pending delivery, dead-lettered, or
    ingested only after the read began, is subtracted from the observed
    balance. A charge ingested inside the read window is subtracted once more
    than it should be; that error is fail-closed and the next observation
    corrects it.
    """
    require_aware_datetime(read_started_at, field="read_started_at")
    observed_at = normalized_datetime(read_started_at)
    balance = Decimal(balance_usd)
    if not balance.is_finite():
        raise ValueError("balance_usd must be finite.")
    state = await lock_organization_billing_state(
        session, organization_id=organization_id
    )
    last_increment = (
        normalized_datetime(state.last_local_increment_at)
        if state.last_local_increment_at is not None
        else None
    )
    last_observation = (
        normalized_datetime(state.metronome_balance_observed_at)
        if state.metronome_balance_observed_at is not None
        else None
    )
    if (last_increment is not None and observed_at <= last_increment) or (
        last_observation is not None and observed_at <= last_observation
    ):
        return BalanceObservationResult(state=state, accepted=False)
    # Metronome's balance reflects only the charges it had ingested when the
    # read started. Everything else already decremented the projection here.
    not_yet_ingested = await session.scalar(
        select(func.coalesce(func.sum(RoutingBillingEvent.customer_charge_usd), 0)).where(
            RoutingBillingEvent.organization_id == organization_id,
            RoutingBillingEvent.billing_policy_version.in_(
                PROJECTION_UPDATING_POLICY_VERSIONS
            ),
            RoutingBillingEvent.ingested_at.is_(None)
            | (RoutingBillingEvent.ingested_at > observed_at),
        )
    )
    spendable = max(balance - Decimal(not_yet_ingested or 0), Decimal("0"))
    now = await database_wall_clock_now(session)
    state.projected_spendable_balance_usd = spendable
    state.metronome_balance_observed_at = observed_at
    state.updated_at = now
    return BalanceObservationResult(state=state, accepted=True)


async def claim_admission_repair(
    session: AsyncSession,
    *,
    organization_id: str,
) -> bool:
    """Rate-limit request-triggered balance observations to once per minute."""
    state = await lock_organization_billing_state(
        session, organization_id=organization_id
    )
    now = await database_wall_clock_now(session)
    previous = (
        normalized_datetime(state.last_repair_attempt_at)
        if state.last_repair_attempt_at is not None
        else None
    )
    if previous is not None and previous > now - ADMISSION_REPAIR_INTERVAL:
        return False
    state.last_repair_attempt_at = now
    state.updated_at = now
    return True

"""Canonical product policy for savings billing and request admission."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import re
from typing import Literal


BillingPolicyVersion = Literal["legacy", "savings_v1"]
RoutingBillingTerminalOutcome = Literal[
    "completed",
    "customer_canceled",
    "provider_failed",
    "selection",
]
RoutingBillingDeliveryStatus = Literal[
    "pending",
    "ingested",
    "dead_letter",
    "not_billable",
]
OrganizationBillingSetupStatus = Literal[
    "unprovisioned",
    "provisioning",
    "ready",
    "provisioning_failed",
]
AutoReloadOperationalStatus = Literal[
    "disabled",
    "pending",
    "enabled",
    "action_required",
    "failed",
]
BillingPurchaseStatus = Literal[
    "pending",
    "action_required",
    "succeeded",
    "failed",
]
BillingFundingStatus = Literal[
    "pending",
    "released",
    "failed",
]
BillingFundingKind = Literal[
    "trial",
    "admin_grant",
    "manual_purchase",
    "auto_reload",
]
# Decimal places every money column and every quantized amount carry. Ten is
# needed because per-token prices are around a ten-millionth of a dollar.
BILLING_MONEY_SCALE = 10
BILLING_POLICY_VERSION_LEGACY: BillingPolicyVersion = "legacy"
BILLING_POLICY_VERSION_SAVINGS_V1: BillingPolicyVersion = "savings_v1"

BILLING_POLICY_VERSION_VALUES: tuple[BillingPolicyVersion, ...] = (
    BILLING_POLICY_VERSION_LEGACY,
    BILLING_POLICY_VERSION_SAVINGS_V1,
)

ROUTING_BILLING_TERMINAL_OUTCOME_VALUES: tuple[RoutingBillingTerminalOutcome, ...] = (
    "completed",
    "customer_canceled",
    "provider_failed",
    "selection",
)

AUTO_RELOAD_OPERATIONAL_STATUS_ENABLED: AutoReloadOperationalStatus = "enabled"
DEFAULT_RESTRICTED_CONCURRENCY_LIMIT = 3
DEFAULT_RELOAD_READY_CONCURRENCY_LIMIT = 1_000
MAX_BILLING_CONCURRENCY_LIMIT = 2_147_483_647

RoutingBillingAdmissionDenialCode = Literal[
    "credits_exhausted",
    "billing_setup_pending",
    "billing_blocked",
    "concurrency_limited",
]
RoutingBillingAdmissionAction = Literal[
    "add_credits",
    "contact_support",
    "retry_later",
]

ROUTING_BILLING_ADMISSION_ACTION_BY_CODE: dict[
    RoutingBillingAdmissionDenialCode,
    RoutingBillingAdmissionAction,
] = {
    "credits_exhausted": "add_credits",
    "billing_setup_pending": "retry_later",
    "billing_blocked": "contact_support",
    "concurrency_limited": "retry_later",
}


@dataclass(frozen=True, slots=True)
class RoutingBillingAdmissionFacts:
    """Organization facts needed for one pure billing-admission decision."""

    risk_block_reason: str | None
    setup_status: OrganizationBillingSetupStatus
    last_local_increment_at: datetime | None
    balance_observed_at: datetime | None
    next_known_expiry_at: datetime | None
    projected_spendable_balance_usd: Decimal


BILLING_CREDIT_FUNDING_KIND_VALUES: tuple[BillingFundingKind, ...] = (
    "trial",
    "admin_grant",
)
BILLING_COMMIT_FUNDING_KIND_VALUES: tuple[BillingFundingKind, ...] = (
    "manual_purchase",
    "auto_reload",
)
BILLING_FUNDING_KIND_VALUES: tuple[BillingFundingKind, ...] = (
    *BILLING_CREDIT_FUNDING_KIND_VALUES,
    *BILLING_COMMIT_FUNDING_KIND_VALUES,
)

SAVINGS_V1_MINIMUM_PURCHASE_USD = Decimal("5.00")
SAVINGS_V1_MAXIMUM_PURCHASE_USD = Decimal("500.00")
SAVINGS_V1_MINIMUM_RELOAD_THRESHOLD_USD = Decimal("5.00")
SAVINGS_V1_MINIMUM_RELOAD_HEADROOM_USD = Decimal("10.00")
SAVINGS_V1_DEFAULT_RELOAD_THRESHOLD_USD = Decimal("5.00")
SAVINGS_V1_DEFAULT_RELOAD_TARGET_USD = Decimal("50.00")
SAVINGS_V1_MAXIMUM_RELOAD_TARGET_USD = Decimal("500.00")
_BILLING_CLIENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_billing_client_id(
    value: str,
    *,
    field: str = "Billing client ID",
    max_length: int = 128,
) -> str:
    """Return a safe client-supplied idempotency identity."""
    if (
        not 1 <= len(value) <= max_length
        or _BILLING_CLIENT_ID_PATTERN.fullmatch(value) is None
    ):
        raise ValueError(
            f"{field} must be 1-{max_length} letters, numbers, underscores, or hyphens."
        )
    return value


def validate_savings_v1_purchase_amount(amount_usd: Decimal) -> Decimal:
    """Return an exact-cent purchase amount within the public product limits."""
    amount = _positive_finite_usd(amount_usd, field="Manual purchase amount")
    if (
        amount < SAVINGS_V1_MINIMUM_PURCHASE_USD
        or amount > SAVINGS_V1_MAXIMUM_PURCHASE_USD
    ):
        raise ValueError("Manual purchase amount must be between $5 and $500.")
    return _exact_cent_usd(amount, field="Manual purchase amount")


def validate_savings_v1_reload_terms(
    threshold_usd: Decimal,
    recharge_to_usd: Decimal,
) -> tuple[Decimal, Decimal]:
    """Return canonical auto-reload terms after enforcing product policy."""
    threshold = _positive_finite_usd(
        threshold_usd,
        field="Auto-reload threshold",
    )
    recharge_to = _positive_finite_usd(
        recharge_to_usd,
        field="Auto-reload target",
    )
    if threshold < SAVINGS_V1_MINIMUM_RELOAD_THRESHOLD_USD:
        raise ValueError("Auto-reload threshold must be at least $5.")
    if recharge_to > SAVINGS_V1_MAXIMUM_RELOAD_TARGET_USD:
        raise ValueError("Auto-reload target must be at most $500.")
    if threshold > recharge_to - SAVINGS_V1_MINIMUM_RELOAD_HEADROOM_USD:
        raise ValueError("Auto-reload target must be at least $10 above threshold.")
    return (
        _exact_cent_usd(threshold, field="Auto-reload threshold"),
        _exact_cent_usd(recharge_to, field="Auto-reload target"),
    )


def _positive_finite_usd(value: Decimal, *, field: str) -> Decimal:
    amount = Decimal(value)
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"{field} must be finite and positive.")
    return amount


def _exact_cent_usd(amount: Decimal, *, field: str) -> Decimal:
    if amount * 100 != (amount * 100).to_integral_value():
        raise ValueError(f"{field} must be expressed in whole cents.")
    return amount


def billing_policy_updates_projection(version: BillingPolicyVersion) -> bool:
    """Return whether a canonical event affects active request admission."""
    return version == BILLING_POLICY_VERSION_SAVINGS_V1


def effective_billing_concurrency_limit(
    *,
    override: int | None,
    has_successful_payment: bool,
    auto_reload_requested: bool,
    auto_reload_operational_status: AutoReloadOperationalStatus,
    risk_block_reason: str | None,
) -> int:
    """Derive the product limit from organization facts read under one lock."""
    if override is not None:
        if not 1 <= override <= MAX_BILLING_CONCURRENCY_LIMIT:
            raise ValueError(
                "concurrency limit override must fit a positive database integer."
            )
        return override
    if (
        has_successful_payment
        and auto_reload_requested
        and auto_reload_operational_status == AUTO_RELOAD_OPERATIONAL_STATUS_ENABLED
        and risk_block_reason is None
    ):
        return DEFAULT_RELOAD_READY_CONCURRENCY_LIMIT
    return DEFAULT_RESTRICTED_CONCURRENCY_LIMIT


def routing_billing_admission_denial(
    facts: RoutingBillingAdmissionFacts,
    *,
    now: datetime,
) -> RoutingBillingAdmissionDenialCode | None:
    """Evaluate the four public admission outcomes from the local cache."""
    if facts.risk_block_reason is not None:
        return "billing_blocked"
    if facts.setup_status != "ready":
        return "billing_setup_pending"
    expired_balance_is_unobserved = (
        facts.next_known_expiry_at is not None
        and facts.next_known_expiry_at <= now
        and (
            facts.balance_observed_at is None
            or facts.balance_observed_at <= facts.next_known_expiry_at
        )
    )
    if expired_balance_is_unobserved or facts.projected_spendable_balance_usd <= 0:
        return "credits_exhausted"
    return None

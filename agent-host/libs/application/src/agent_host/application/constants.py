"""Application-level constants."""

from __future__ import annotations

from decimal import Decimal


DEFAULT_ORGANIZATION_TRIAL_CREDIT_USD = Decimal("10.0000000000")
DEFAULT_ORGANIZATION_TRIAL_CREDIT_EXPIRATION_DAYS = 30

# Organization concurrency is enforced as the number of queued/running/waiting
# messages across all sessions in the organization.
PRO_ORGANIZATION_CONCURRENCY_LIMIT = 20
PRO_BILLING_SUBSCRIPTION_STATUSES = frozenset(
    {"active", "trialing", "past_due", "unpaid"}
)

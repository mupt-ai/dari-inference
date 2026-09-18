"""Application-level constants."""

from __future__ import annotations

from decimal import Decimal


PRO_BILLING_SUBSCRIPTION_STATUSES = frozenset(
    {"active", "trialing", "past_due", "unpaid"}
)

# Credits granted for each month on the Pro plan, paid or complimentary.
MONTHLY_SUBSCRIPTION_CREDIT_USD = Decimal("20.00")

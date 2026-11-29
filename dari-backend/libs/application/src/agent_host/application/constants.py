"""Application-level constants."""

from __future__ import annotations

from decimal import Decimal


PRO_BILLING_SUBSCRIPTION_STATUSES = frozenset(
    {"active", "trialing", "past_due", "unpaid"}
)

# Credits granted for each month on the Pro plan, paid or complimentary.
MONTHLY_SUBSCRIPTION_CREDIT_USD = Decimal("20.00")

# What Dari Link charges an organization each month for each user connected
# to its apps, however many plans or accounts that user connected.
LINK_USER_MONTHLY_USD = Decimal("0.25")
# The users each month that Dari Link does not charge for.
LINK_FREE_USERS_PER_MONTH = 100

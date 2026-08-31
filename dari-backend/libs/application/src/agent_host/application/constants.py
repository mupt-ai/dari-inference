"""Application-level constants."""

from __future__ import annotations


PRO_BILLING_SUBSCRIPTION_STATUSES = frozenset(
    {"active", "trialing", "past_due", "unpaid"}
)

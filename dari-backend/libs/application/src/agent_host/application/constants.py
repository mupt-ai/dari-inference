"""Application-level constants."""

from __future__ import annotations

from decimal import Decimal


DEFAULT_ORGANIZATION_TRIAL_CREDIT_USD = Decimal("10.0000000000")
DEFAULT_ORGANIZATION_TRIAL_CREDIT_EXPIRATION_DAYS = 30

# Trial credits are only granted to verified emails on these domains. Disposable
# email domains were used to farm trial credits across throwaway signups, so
# eligibility is an explicit allowlist rather than a disposable-domain blocklist.
TRIAL_CREDIT_ELIGIBLE_EMAIL_DOMAINS = frozenset({"gmail.com"})

# Organization concurrency is enforced as the number of queued/running/waiting
# messages across all sessions in the organization.
PRO_ORGANIZATION_CONCURRENCY_LIMIT = 20
PRO_BILLING_SUBSCRIPTION_STATUSES = frozenset(
    {"active", "trialing", "past_due", "unpaid"}
)

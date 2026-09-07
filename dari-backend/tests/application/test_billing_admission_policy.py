from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agent_host.domain import (
    RoutingBillingAdmissionFacts,
    routing_billing_admission_denial,
)


NOW = datetime(2026, 8, 31, 12, tzinfo=UTC)


def _ready_facts() -> RoutingBillingAdmissionFacts:
    return RoutingBillingAdmissionFacts(
        risk_block_reason=None,
        setup_status="ready",
        last_local_increment_at=None,
        balance_observed_at=NOW,
        next_known_expiry_at=None,
        projected_spendable_balance_usd=Decimal("10"),
    )


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"risk_block_reason": "payment_dispute"}, "billing_blocked"),
        ({"setup_status": "provisioning"}, "billing_setup_pending"),
        ({"projected_spendable_balance_usd": Decimal("0")}, "credits_exhausted"),
        (
            {
                "next_known_expiry_at": NOW,
                "balance_observed_at": NOW - timedelta(seconds=1),
            },
            "credits_exhausted",
        ),
    ],
)
def test_admission_policy_returns_one_of_four_public_reasons(
    changes: dict[str, object],
    expected: str,
) -> None:
    assert (
        routing_billing_admission_denial(
            replace(_ready_facts(), **changes),
            now=NOW,
        )
        == expected
    )


def test_fresh_observation_after_expiry_keeps_positive_balance_spendable() -> None:
    facts = replace(
        _ready_facts(),
        next_known_expiry_at=NOW - timedelta(seconds=1),
        balance_observed_at=NOW,
    )
    assert routing_billing_admission_denial(facts, now=NOW) is None

from __future__ import annotations

from decimal import Decimal

import pytest

from agent_host.domain import (
    RoutingBillingAdmissionFacts,
    routing_billing_admission_denial,
)


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (
            RoutingBillingAdmissionFacts(
                risk_block_reason="payment_dispute", balance_usd=Decimal("10")
            ),
            "billing_blocked",
        ),
        (
            RoutingBillingAdmissionFacts(risk_block_reason=None, balance_usd=Decimal("0")),
            "credits_exhausted",
        ),
        (
            RoutingBillingAdmissionFacts(
                risk_block_reason=None, balance_usd=Decimal("-0.4")
            ),
            "credits_exhausted",
        ),
        (
            RoutingBillingAdmissionFacts(
                risk_block_reason=None, balance_usd=Decimal("0.01")
            ),
            None,
        ),
    ],
)
def test_admission_policy_gates_on_risk_block_then_balance(
    facts: RoutingBillingAdmissionFacts,
    expected: str | None,
) -> None:
    assert routing_billing_admission_denial(facts) == expected

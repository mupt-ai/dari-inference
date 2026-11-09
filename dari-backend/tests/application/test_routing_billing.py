from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agent_host.application import (
    AUTO_ROUTER_SELECTION_FEE_USD,
    calculate_routing_charge,
)
from agent_host.contracts import RoutingBillingFinalizationPayload
from agent_host.contracts.routing_api import RoutingBillingProviderAttemptPayload


NOW = datetime(2026, 9, 1, 12, tzinfo=UTC)


def _payload(
    *,
    attempt_changes: dict[str, object] | None = None,
    **changes: object,
) -> RoutingBillingFinalizationPayload:
    attempt: dict[str, object] = {
        "provider": "openai",
        "model": "openai/gpt-5.6-sol",
        "provider_key_source": "managed",
        "role": "primary",
        "attempt": 1,
        "outcome": "completed",
        "provider_request_id": "provider-request-1",
        "provider_input_tokens": 10,
        "provider_cache_read_tokens": 2,
        "provider_cache_write_tokens": 1,
        "provider_output_tokens": 4,
        "provider_input_cost_usd": "0.1000000000",
        "provider_cache_read_cost_usd": "0.0200000000",
        "provider_cache_write_cost_usd": "0.0300000000",
        "provider_output_cost_usd": "0.2500000000",
        "provider_cost_usd": "0.4000000000",
        "provider_pricing_known": True,
    }
    if attempt_changes is not None:
        attempt.update(attempt_changes)
    values: dict[str, object] = {
        "request_id": "request-1",
        "organization_id": "org-placeholder",
        "event_schema_version": 1,
        "provider_attempts": [attempt],
        "benchmark_replay_cost_usd": "1.0000000000",
        "benchmark_pricing_known": True,
        "terminal_outcome": "completed",
        "finalized_at": NOW + timedelta(seconds=5),
    }
    values.update(changes)
    return RoutingBillingFinalizationPayload.model_validate(values)


def _attempt(
    *,
    key_source: str = "managed",
    cost: str | None = "1",
    outcome: str = "completed",
    components: tuple[str, str, str, str] | None = None,
    role: str = "primary",
    output_tokens: int | None = None,
) -> RoutingBillingProviderAttemptPayload:
    known = cost is not None
    components = components or (cost or "0", "0", "0", "0")
    return RoutingBillingProviderAttemptPayload(
        provider="openai",
        model="openai/gpt-5.6-sol",
        provider_key_source=key_source,
        role=role,
        attempt=1,
        outcome=outcome,
        provider_output_tokens=output_tokens,
        provider_input_cost_usd=components[0] if known else None,
        provider_cache_read_cost_usd=components[1] if known else None,
        provider_cache_write_cost_usd=components[2] if known else None,
        provider_output_cost_usd=components[3] if known else None,
        provider_cost_usd=cost if known else None,
        provider_pricing_known=known,
    )


def _charge_input(
    *,
    provider_key_source: str | None = "managed",
    terminal_outcome: str = "completed",
    attempt_outcome: str | None = None,
    provider_cost: str | None = "1",
    benchmark_cost: str | None = "3",
    components: tuple[str, str, str, str] = ("1", "0", "0", "0"),
) -> RoutingBillingFinalizationPayload:
    attempts = (
        []
        if provider_key_source is None
        else [
            _attempt(
                key_source=provider_key_source,
                cost=provider_cost,
                outcome=attempt_outcome or terminal_outcome,
                components=components,
            )
        ]
    )
    return _payload(
        provider_attempts=attempts,
        terminal_outcome=terminal_outcome,
        benchmark_replay_cost_usd=benchmark_cost,
        benchmark_pricing_known=benchmark_cost is not None,
    )


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (
            _charge_input(),
            ("1.0000000000", "2.0000000000", "0.2000000000", "1.2000000000"),
        ),
        (
            _charge_input(provider_key_source="user"),
            ("0.0000000000", "2.0000000000", "0.2000000000", "0.2000000000"),
        ),
        (
            _charge_input(provider_key_source="subscription"),
            ("0.0000000000", "2.0000000000", "0.0000000000", "0.0000000000"),
        ),
        (
            _charge_input(terminal_outcome="provider_failed"),
            ("1.0000000000", "2.0000000000", "0.0000000000", "1.0000000000"),
        ),
        (
            _charge_input(
                provider_key_source="user",
                terminal_outcome="customer_canceled",
            ),
            ("0.0000000000", "2.0000000000", "0.2000000000", "0.2000000000"),
        ),
        (
            _charge_input(terminal_outcome="customer_canceled"),
            ("1.0000000000", "2.0000000000", "0.2000000000", "1.2000000000"),
        ),
        (
            _charge_input(
                terminal_outcome="customer_canceled",
                attempt_outcome="provider_failed",
            ),
            ("1.0000000000", "2.0000000000", "0.0000000000", "1.0000000000"),
        ),
        # A gateway-billed total (OpenRouter, Vercel) differs from the
        # rate-priced components; the fee follows the billed total.
        (
            _charge_input(provider_cost="1.5", components=("1", "0", "0", "0")),
            ("1.5000000000", "1.5000000000", "0.1500000000", "1.6500000000"),
        ),
        (
            _charge_input(provider_cost=None),
            ("0.0000000000", "0.0000000000", "0.0000000000", "0.0000000000"),
        ),
        (
            _charge_input(
                provider_cost="3", benchmark_cost="1", components=("3", "0", "0", "0")
            ),
            ("3.0000000000", "-2.0000000000", "0.0000000000", "3.0000000000"),
        ),
    ],
)
def test_calculator_applies_every_v1_outcome_rule(
    facts: RoutingBillingFinalizationPayload,
    expected: tuple[str, str, str, str],
) -> None:
    calculated = calculate_routing_charge(facts)

    assert calculated.billable_provider_cost_usd == Decimal(expected[0])
    assert calculated.raw_savings_usd == Decimal(expected[1])
    assert calculated.router_fee_usd == Decimal(expected[2])
    assert calculated.customer_charge_usd == Decimal(expected[3])


@pytest.mark.parametrize(
    ("attempts", "terminal_outcome", "expected"),
    [
        (
            (
                _attempt(key_source="user", cost="2", outcome="provider_failed"),
                _attempt(
                    key_source="managed", cost="3", outcome="completed", role="fallback"
                ),
            ),
            "completed",
            ("5", "3", "5", "0.5", "3.5", True),
        ),
        # A retry that failed before the provider returned anything cost
        # nothing, so the completed fallback still earns the savings fee.
        (
            (
                _attempt(key_source="managed", cost=None, outcome="provider_failed"),
                _attempt(
                    key_source="managed", cost="3", outcome="completed", role="fallback"
                ),
            ),
            "completed",
            ("3", "3", "7", "0.7", "3.7", True),
        ),
        # A failed attempt that did produce tokens has an unknown, nonzero cost,
        # so savings stay unpriced.
        (
            (
                _attempt(
                    key_source="managed",
                    cost=None,
                    outcome="provider_failed",
                    output_tokens=12,
                ),
                _attempt(
                    key_source="managed", cost="3", outcome="completed", role="fallback"
                ),
            ),
            "completed",
            ("3", "3", "0", "0", "3", False),
        ),
        (
            (
                _attempt(key_source="managed", cost="2", outcome="provider_failed"),
                _attempt(
                    key_source="subscription",
                    cost="3",
                    outcome="completed",
                    role="fallback",
                ),
            ),
            "completed",
            ("5", "2", "5", "0", "2", True),
        ),
    ],
)
def test_calculator_accounts_for_every_retry_and_mixed_key_source(
    attempts: tuple[RoutingBillingProviderAttemptPayload, ...],
    terminal_outcome: str,
    expected: tuple[str, str, str, str, str, bool],
) -> None:
    calculated = calculate_routing_charge(
        _payload(
            provider_attempts=list(attempts),
            terminal_outcome=terminal_outcome,
            benchmark_replay_cost_usd="10",
            benchmark_pricing_known=True,
        )
    )

    assert calculated.provider_cost_usd == Decimal(expected[0])
    assert calculated.billable_provider_cost_usd == Decimal(expected[1])
    assert calculated.raw_savings_usd == Decimal(expected[2])
    assert calculated.router_fee_usd == Decimal(expected[3])
    assert calculated.customer_charge_usd == Decimal(expected[4])
    assert calculated.provider_pricing_known is expected[5]


def test_calculator_quantizes_inputs_and_fee_half_up_once() -> None:
    calculated = calculate_routing_charge(
        _charge_input(
            provider_cost="0.00000000005",
            benchmark_cost="0.00000000105",
            components=("0.00000000005", "0", "0", "0"),
        )
    )

    assert calculated.provider_cost_usd == Decimal("0.0000000001")
    assert calculated.benchmark_replay_cost_usd == Decimal("0.0000000011")
    assert calculated.raw_savings_usd == Decimal("0.0000000010")
    assert calculated.router_fee_usd == Decimal("0.0000000001")
    assert calculated.customer_charge_usd == Decimal("0.0000000002")


def _selection_payload(**changes: object) -> RoutingBillingFinalizationPayload:
    return _payload(
        provider_attempts=[],
        benchmark_replay_cost_usd=None,
        benchmark_pricing_known=False,
        terminal_outcome="selection",
        **changes,
    )


def test_auto_router_selections_carry_no_provider_work() -> None:
    with pytest.raises(ValueError, match="no provider attempts"):
        _payload(
            benchmark_replay_cost_usd=None,
            benchmark_pricing_known=False,
            terminal_outcome="selection",
        )
    with pytest.raises(ValueError, match="no benchmark replay"):
        _payload(provider_attempts=[], terminal_outcome="selection")


def test_calculator_charges_a_flat_fee_for_auto_router_selections() -> None:
    calculated = calculate_routing_charge(_selection_payload())

    assert calculated.provider_cost_usd == Decimal("0")
    assert calculated.provider_pricing_known is False
    assert calculated.billable_provider_cost_usd == Decimal("0")
    assert calculated.raw_savings_usd == Decimal("0")
    assert calculated.router_fee_usd == AUTO_ROUTER_SELECTION_FEE_USD
    assert calculated.customer_charge_usd == Decimal("0.0010000000")

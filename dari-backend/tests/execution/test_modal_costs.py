"""Unit tests for duration-based Modal sandbox cost calculation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from agent_host.execution.sandboxes.modal import ModalPricing, compute_modal_sandbox_cost


_DEFAULT_PRICING = ModalPricing(
    vcpu_usd_per_second=Decimal("0.0473") / Decimal(3600),
    memory_gb_usd_per_second=Decimal("0.008") / Decimal(3600),
)


def test_compute_modal_cost_for_typical_sandbox() -> None:
    started_at = datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC)
    ended_at = started_at + timedelta(seconds=60)
    breakdown = compute_modal_sandbox_cost(
        started_at=started_at,
        ended_at=ended_at,
        cpu_count=2,
        memory_mb=1024,
        pricing=_DEFAULT_PRICING,
    )
    assert breakdown.cpu_count == 2
    assert breakdown.memory_mb == 1024
    assert breakdown.duration_ms == 60_000
    # 60 * 2 * (0.0473 / 3600) = 0.001576666...
    assert breakdown.vcpu_cost_usd == Decimal(
        "0.001576666666666666666666666667"
    )
    # 60 * (1024/1024) * (0.008 / 3600) = 0.000133333...
    assert breakdown.memory_cost_usd == Decimal(
        "0.0001333333333333333333333333333"
    )
    assert breakdown.total_cost_usd == Decimal("0.001710000000000000000000000000")


def test_zero_duration_produces_zero_cost() -> None:
    now = datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC)
    breakdown = compute_modal_sandbox_cost(
        started_at=now,
        ended_at=now,
        cpu_count=4,
        memory_mb=8192,
        pricing=_DEFAULT_PRICING,
    )
    assert breakdown.duration_ms == 0
    assert breakdown.total_cost_usd == Decimal("0E-10")


def test_negative_duration_collapses_to_zero() -> None:
    started_at = datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC)
    ended_at = started_at - timedelta(seconds=5)
    breakdown = compute_modal_sandbox_cost(
        started_at=started_at,
        ended_at=ended_at,
        cpu_count=2,
        memory_mb=1024,
        pricing=_DEFAULT_PRICING,
    )
    assert breakdown.duration_ms == 0
    assert breakdown.total_cost_usd == Decimal("0E-10")


def test_missing_resources_use_modal_defaults() -> None:
    started_at = datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC)
    ended_at = started_at + timedelta(seconds=10)
    breakdown = compute_modal_sandbox_cost(
        started_at=started_at,
        ended_at=ended_at,
        cpu_count=None,
        memory_mb=None,
        pricing=_DEFAULT_PRICING,
    )
    assert breakdown.cpu_count == 1
    assert breakdown.memory_mb == 1024


def test_custom_pricing_rates_are_honored() -> None:
    pricing = ModalPricing(
        vcpu_usd_per_second=Decimal("0.00001"),
        memory_gb_usd_per_second=Decimal("0.000005"),
    )
    started_at = datetime(2026, 4, 23, 12, 0, 0, tzinfo=UTC)
    ended_at = started_at + timedelta(seconds=100)
    breakdown = compute_modal_sandbox_cost(
        started_at=started_at,
        ended_at=ended_at,
        cpu_count=1,
        memory_mb=1024,
        pricing=pricing,
    )
    # 100 * 1 * 0.00001 = 0.001
    assert breakdown.vcpu_cost_usd == Decimal("0.00100")
    # 100 * 1.0 * 0.000005 = 0.0005
    assert breakdown.memory_cost_usd == Decimal("0.000500")
    assert breakdown.total_cost_usd == Decimal("0.001500")

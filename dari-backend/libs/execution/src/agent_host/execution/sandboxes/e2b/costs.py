"""Compute E2B sandbox runtime cost from duration + resource shape."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from agent_host.contracts.helpers.decimals import as_decimal

from .constants import DEFAULT_E2B_MEMORY_MB, DEFAULT_E2B_VCPU, E2BPricing


@dataclass(frozen=True, slots=True)
class E2BSandboxCostBreakdown:
    """One sandbox's runtime cost split across vCPU and memory."""

    duration_ms: int
    cpu_count: int
    memory_mb: int
    vcpu_cost_usd: Decimal
    memory_cost_usd: Decimal
    total_cost_usd: Decimal


def compute_e2b_sandbox_cost(
    *,
    started_at: datetime,
    ended_at: datetime,
    cpu_count: int | None,
    memory_mb: int | None,
    pricing: E2BPricing,
) -> E2BSandboxCostBreakdown:
    """Return a sandbox's runtime cost for one interval.

    Negative intervals collapse to zero — we always persist the resource
    shape even when duration is degenerate, so the row still reflects what
    the sandbox would have cost.
    """
    duration_seconds = (ended_at - started_at).total_seconds()
    if duration_seconds < 0:
        duration_seconds = 0
    duration_ms = int(duration_seconds * 1000)
    resolved_cpu = cpu_count if cpu_count and cpu_count > 0 else DEFAULT_E2B_VCPU
    resolved_memory_mb = (
        memory_mb if memory_mb and memory_mb > 0 else DEFAULT_E2B_MEMORY_MB
    )
    duration_decimal = as_decimal(duration_seconds)

    vcpu_cost = pricing.vcpu_usd_per_second * Decimal(resolved_cpu) * duration_decimal
    memory_cost = (
        pricing.memory_gb_usd_per_second
        * (Decimal(resolved_memory_mb) / Decimal(1024))
        * duration_decimal
    )
    total = vcpu_cost + memory_cost

    return E2BSandboxCostBreakdown(
        duration_ms=duration_ms,
        cpu_count=resolved_cpu,
        memory_mb=resolved_memory_mb,
        vcpu_cost_usd=vcpu_cost,
        memory_cost_usd=memory_cost,
        total_cost_usd=total,
    )

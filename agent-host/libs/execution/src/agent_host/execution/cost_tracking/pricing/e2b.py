"""Compute E2B sandbox runtime cost from duration + resource shape.

E2B bills per-second for vCPU and RAM while a sandbox is running (including
paused/resumable wall-clock until the final kill). Default rates match E2B's
Pro-tier pricing at the time of writing; operators can override via
`DARI_MANAGED_E2B_VCPU_USD_PER_SECOND` /
`DARI_MANAGED_E2B_MEMORY_GB_USD_PER_SECOND` so we can re-tune without a
redeploy if E2B changes pricing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


DEFAULT_E2B_VCPU_USD_PER_SECOND = Decimal("0.000014")
DEFAULT_E2B_MEMORY_GB_USD_PER_SECOND = Decimal("0.0000045")
DEFAULT_E2B_VCPU = 2
DEFAULT_E2B_MEMORY_MB = 512


@dataclass(frozen=True, slots=True)
class E2BPricing:
    """Per-second rates for one sandbox's resource shape."""

    vcpu_usd_per_second: Decimal = DEFAULT_E2B_VCPU_USD_PER_SECOND
    memory_gb_usd_per_second: Decimal = DEFAULT_E2B_MEMORY_GB_USD_PER_SECOND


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
    duration_decimal = Decimal(str(duration_seconds))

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

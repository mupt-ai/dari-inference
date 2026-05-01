"""E2B provider constants used by execution and cost tracking."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


DEFAULT_E2B_VCPU_USD_PER_SECOND = Decimal("0.000014")
DEFAULT_E2B_MEMORY_GB_USD_PER_SECOND = Decimal("0.0000045")
DEFAULT_E2B_VCPU = 2
DEFAULT_E2B_MEMORY_MB = 512


@dataclass(frozen=True, slots=True)
class E2BPricing:
    """Per-second E2B rates for one sandbox's resource shape."""

    vcpu_usd_per_second: Decimal = DEFAULT_E2B_VCPU_USD_PER_SECOND
    memory_gb_usd_per_second: Decimal = DEFAULT_E2B_MEMORY_GB_USD_PER_SECOND


DEFAULT_E2B_PRICING = E2BPricing()

"""Modal provider constants used by execution and cost tracking."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


# Modal container runtime pricing. Keep these defaults in sync with Modal's
# published CPU and memory rates for non-GPU sandboxes:
# https://modal.com/pricing#sandboxes
#
# Modal prices CPU by physical core. The pricing page notes that one physical
# core is equivalent to two vCPUs on AWS or GCP.
DEFAULT_MODAL_VCPU_USD_PER_SECOND = Decimal("0.0473") / Decimal(3600)
DEFAULT_MODAL_MEMORY_GB_USD_PER_SECOND = Decimal("0.008") / Decimal(3600)
# Dari requests and caps this default shape when the manifest leaves resources
# unset. Modal's platform defaults are lower, but explicit limits make cost
# accounting deterministic for managed sandboxes.
DEFAULT_MODAL_VCPU = 1
DEFAULT_MODAL_MEMORY_MB = 1024


@dataclass(frozen=True, slots=True)
class ModalPricing:
    """Per-second Modal rates for one sandbox's resource shape."""

    vcpu_usd_per_second: Decimal = DEFAULT_MODAL_VCPU_USD_PER_SECOND
    memory_gb_usd_per_second: Decimal = DEFAULT_MODAL_MEMORY_GB_USD_PER_SECOND


DEFAULT_MODAL_PRICING = ModalPricing()

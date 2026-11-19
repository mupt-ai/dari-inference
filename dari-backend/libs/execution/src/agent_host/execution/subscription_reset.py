"""A banked limit reset of a ChatGPT or Claude Code subscription."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class SubscriptionReset:
    id: str
    # A short name for the kind of reset, such as "Full reset".
    label: str
    expires_at: datetime | None
    # Whether the provider would honor it now.
    usable: bool
    # How many resets of the same grant were left when it was read, for
    # Claude's grants; None where the provider has no such count.
    remaining: int | None = None

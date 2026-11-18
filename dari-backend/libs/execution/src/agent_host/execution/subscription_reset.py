"""A banked limit reset of a ChatGPT or Claude Code subscription."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class SubscriptionReset:
    id: str
    label: str
    expires_at: datetime | None
    # Whether the provider would honor it now.
    usable: bool

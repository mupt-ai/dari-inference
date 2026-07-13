"""Shared reasoning/thinking-level API contracts."""

from __future__ import annotations

from typing import Literal

ReasoningEffort = Literal[
    "off", "minimal", "low", "medium", "high", "xhigh", "max"
]
RouterDefaultReasoningEffort = ReasoningEffort

REASONING_EFFORT_VALUES: tuple[str, ...] = (
    "off",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)
ROUTER_DEFAULT_REASONING_EFFORT_VALUES = REASONING_EFFORT_VALUES

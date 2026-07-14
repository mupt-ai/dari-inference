"""Shared reasoning/thinking-level API contracts."""

from __future__ import annotations

from typing import Literal

ReasoningEffort = Literal["off", "minimal", "low", "medium", "high", "xhigh", "max"]

REASONING_EFFORT_VALUES: tuple[str, ...] = (
    "off",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)

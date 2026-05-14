"""Agent name normalization helpers."""

from __future__ import annotations


def normalize_agent_name(name: str) -> str:
    """Return the canonical key used for org-scoped agent-name matching."""
    return " ".join(name.strip().split()).casefold()

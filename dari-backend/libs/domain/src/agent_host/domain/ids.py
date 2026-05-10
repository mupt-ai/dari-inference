"""Identifier helpers."""

from __future__ import annotations

from uuid import uuid4


def generate_prefixed_id(prefix: str) -> str:
    """Generate a stable prefixed identifier."""
    normalized_prefix = prefix.strip().strip("_")
    if not normalized_prefix:
        raise ValueError("Identifier prefix must be non-empty.")

    return f"{normalized_prefix}_{uuid4().hex}"

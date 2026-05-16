"""Path validation helpers for boundary payloads."""

from __future__ import annotations


def normalize_non_empty_path_part(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label} must be non-empty.")
    if normalized.startswith("/") or any(
        part in {"", ".", ".."} for part in normalized.split("/")
    ):
        raise ValueError(f"Invalid {label} {value!r}.")
    return normalized

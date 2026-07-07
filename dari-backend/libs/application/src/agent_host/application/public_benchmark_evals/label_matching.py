"""Source-specific upstream model-label matching helpers."""

from __future__ import annotations


def normalize_upstream_label(source_id: str, label: str) -> str:
    """Return the label form used when matching aliases for a benchmark source."""
    value = " ".join(label.replace("\\n", " ").split())
    if source_id == "scale_ai":
        return " ".join(value.lower().replace("-", " ").replace("_", " ").split())
    if source_id == "vals_ai":
        return value.lower()
    return value


def upstream_labels_match(source_id: str, left: str, right: str) -> bool:
    return normalize_upstream_label(source_id, left) == normalize_upstream_label(
        source_id, right
    )

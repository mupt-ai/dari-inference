"""Shared Pi context-compaction payload constants."""

from __future__ import annotations

AUTOMATIC_CONTEXT_COMPACTION_INSTRUCTIONS = (
    "Automatically compact before retrying this LLM call. "
    "The prepared provider context is too large for the model's usable input budget. "
    "Preserve the user's goal, current progress, important file paths, "
    "tool findings, and next steps."
)

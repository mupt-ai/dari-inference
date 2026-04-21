"""Workflow constants that depend only on the stdlib."""

from __future__ import annotations

DEFAULT_IDLE_TIMEOUT_SECONDS = 86_400
DEFAULT_CONTINUE_AS_NEW_AFTER_MESSAGES = 100

_DIRECT_COMMAND_ACTIONS = frozenset(
    {
        "prepare_prompt",
        "run_assistant_turn",
        "prepare_tool_calls",
        "finalize_turn",
        "run_post_turn_effects",
        "prepare_compaction",
    }
)

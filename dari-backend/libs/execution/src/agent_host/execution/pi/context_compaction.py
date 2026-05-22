"""Context compaction policy for Pi steppable execution."""

from __future__ import annotations

import json
from typing import Any

from agent_host.contracts.helpers.pi_compaction import (
    AUTOMATIC_CONTEXT_COMPACTION_INSTRUCTIONS,
)

_COMPACT_COMMAND = "/compact"
_DEFAULT_MANUAL_COMPACTION_INSTRUCTIONS = "Manual compaction requested by the user."


def automatic_context_compaction_input() -> dict[str, object]:
    return {
        "type": "manual_compact",
        "instructions": AUTOMATIC_CONTEXT_COMPACTION_INSTRUCTIONS,
    }


def manual_compaction_input_from_user_message(
    advance_input: dict[str, object],
) -> dict[str, object] | None:
    """Translate a user `/compact` command into the Pi compaction input."""
    if advance_input.get("type") != "user_message":
        return None
    message = advance_input.get("message")
    if not isinstance(message, dict):
        return None
    instructions = _manual_compaction_instructions(message)
    if instructions is None:
        return None
    return {"type": "manual_compact", "instructions": instructions}


def should_compact_before_provider_call(next_action: dict[str, Any]) -> bool:
    """Return whether a Pi call_llm boundary should compact before provider IO."""
    if next_action.get("type") != "call_llm":
        return False
    request = next_action.get("request")
    if not isinstance(request, dict):
        return False
    return _provider_request_exceeds_usable_context(request)


def _manual_compaction_instructions(user_message: dict[str, object]) -> str | None:
    text = _message_text(user_message).strip()
    if text == _COMPACT_COMMAND:
        return _DEFAULT_MANUAL_COMPACTION_INSTRUCTIONS
    if text.startswith(f"{_COMPACT_COMMAND} "):
        return text.removeprefix(_COMPACT_COMMAND).strip()
    return None


def _message_text(user_message: dict[str, object]) -> str:
    content = user_message.get("content")
    if not isinstance(content, list):
        return ""

    text_parts: list[str] = []
    for part in content:
        match part:
            case {"type": "text", "text": str(text)}:
                text_parts.append(text)
    return "\n".join(text_parts)


def _provider_request_exceeds_usable_context(request: dict[str, Any]) -> bool:
    original_bytes = _provider_request_original_bytes(request)
    model = request.get("model")
    if not isinstance(model, dict):
        return original_bytes > 768 * 1024

    context_window = model.get("contextWindow")
    max_tokens = model.get("maxTokens")
    if not isinstance(context_window, (int, float)) or context_window <= 0:
        return original_bytes > 768 * 1024
    output_reserve = max_tokens if isinstance(max_tokens, (int, float)) else 16384
    usable_input_tokens = max(0, int(context_window - output_reserve - 16384))
    estimated_input_tokens = original_bytes // 4
    return estimated_input_tokens > usable_input_tokens


def _provider_request_original_bytes(request: dict[str, Any]) -> int:
    original_bytes = request.get("originalBytes")
    if isinstance(original_bytes, int) and not isinstance(original_bytes, bool):
        return original_bytes
    return len(json.dumps(request, separators=(",", ":")).encode())

"""Parsing helpers for PI steppable next-action payloads."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from agent_host.contracts.payload_helpers import require_string


@dataclass(frozen=True, slots=True)
class CallLlmAction:
    raw: dict[str, object]
    action_type: Literal["call_llm"]


@dataclass(frozen=True, slots=True)
class CallToolAction:
    raw: dict[str, object]
    call_id: str
    tool_call_id: str
    tool_name: str
    arguments: object


@dataclass(frozen=True, slots=True)
class WaitForUserAction:
    raw: dict[str, object]


@dataclass(frozen=True, slots=True)
class ErrorAction:
    raw: dict[str, object]


PiAction = CallLlmAction | CallToolAction | WaitForUserAction | ErrorAction


def parse_pi_action(action: dict[str, object]) -> PiAction:
    """Parse the next PI action enough for the workflow dispatch loop."""
    action_type = action.get("type")
    if action_type == "call_llm":
        return CallLlmAction(raw=action, action_type="call_llm")
    if action_type == "call_tool":
        return CallToolAction(
            raw=action,
            call_id=require_string(action, "callId"),
            tool_call_id=require_string(action, "toolCallId"),
            tool_name=require_string(action, "tool"),
            arguments=action.get("input"),
        )
    if action_type == "wait_for_user":
        return WaitForUserAction(raw=action)
    if action_type == "error":
        return ErrorAction(raw=action)
    raise RuntimeError(f"Unsupported PI steppable action {action_type!r}.")

"""Pi runtime adapter for the Dari runtime protocol."""

from __future__ import annotations

from typing import Protocol

from agent_host.contracts import (
    PreparedSessionExecution,
    RuntimeAdvanceRequest,
    RuntimeAdvanceResult,
)

from ..pi.context_compaction import automatic_context_compaction_input


class RuntimeExecutor(Protocol):
    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: RuntimeAdvanceRequest,
    ) -> RuntimeAdvanceResult: ...


class PiRuntimeAdapter:
    """Adapt the existing sandbox-local Pi RPC to generic runtime actions."""

    def __init__(self, executor: RuntimeExecutor) -> None:
        self._executor = executor

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: RuntimeAdvanceRequest,
    ) -> RuntimeAdvanceResult:
        pi_request = RuntimeAdvanceRequest(
            state=request.state,
            input_json=_runtime_input_to_pi_input(request.input_json),
        )
        result = await self._executor.advance(prepared=prepared, request=pi_request)
        return RuntimeAdvanceResult(
            state=result.state,
            events=result.events,
            next_action_json=_pi_action_to_runtime_action(result.next_action_json),
        )


def _runtime_input_to_pi_input(input_json: dict) -> dict:
    input_type = input_json.get("type")
    if input_type == "compact":
        return automatic_context_compaction_input()
    if input_type == "llm_result" and "call_id" in input_json:
        translated = dict(input_json)
        translated["callId"] = translated.pop("call_id")
        return translated
    if input_type in {"tool_result", "external_tool_result"}:
        translated = dict(input_json)
        if "call_id" in translated:
            translated["callId"] = translated.pop("call_id")
        if "is_error" in translated:
            translated["isError"] = translated.pop("is_error")
        return translated
    return input_json


def _pi_action_to_runtime_action(action: dict) -> dict:
    action_type = action.get("type")
    if action_type == "call_llm":
        return {
            **action,
            "call_id": action.get("callId"),
        }
    if action_type == "call_tool":
        call_id = action.get("callId")
        tool_call_id = action.get("toolCallId")
        return {
            **action,
            "call_id": call_id,
            "tool_call_id": tool_call_id if tool_call_id is not None else call_id,
        }
    return action

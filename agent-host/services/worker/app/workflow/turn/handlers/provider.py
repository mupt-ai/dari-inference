"""PI LLM provider-call handling for the session workflow."""

from __future__ import annotations

from datetime import timedelta

from temporalio.common import RetryPolicy

from agent_host.contracts import PiProviderCallRequest, PiProviderCallResult
from agent_host.contracts.payload_helpers import require_dict, require_string
from app.workflow.activities.client import SessionWorkflowActivityClient


class ProviderCallHandler:
    """Executes one PI ``call_llm`` action and prepares the next PI input."""

    def __init__(self, activities: SessionWorkflowActivityClient) -> None:
        self._activities = activities

    async def handle(
        self,
        *,
        session_id: str,
        message_id: str,
        action: dict[str, object],
        retry_policy: RetryPolicy,
        schedule_to_close_timeout: timedelta,
    ) -> dict[str, object]:
        provider_result = await self._run_provider_call(
            session_id=session_id,
            message_id=message_id,
            action=action,
            retry_policy=retry_policy,
            schedule_to_close_timeout=schedule_to_close_timeout,
        )
        if provider_result.cost_json is not None:
            await self._activities.record_provider_cost(
                session_id=session_id,
                message_id=message_id,
                cost=provider_result.cost_json,
            )
        if provider_result.message_json is None:
            raise RuntimeError("PI provider call returned no assistant message.")
        return {
            "type": "llm_result",
            "callId": require_string(action, "callId"),
            "message": provider_result.message_json,
        }

    async def _run_provider_call(
        self,
        *,
        session_id: str,
        message_id: str,
        action: dict[str, object],
        retry_policy: RetryPolicy,
        schedule_to_close_timeout: timedelta,
    ) -> PiProviderCallResult:
        request = action.get("request")
        if not isinstance(request, dict):
            raise RuntimeError("PI call_llm action is missing request.")
        return await self._activities.run_provider_call(
            session_id=session_id,
            message_id=message_id,
            request=PiProviderCallRequest(
                kind="provider",
                model_json=require_dict(request, "model"),
                context_json=require_dict(request, "context"),
                options_json=require_dict(request, "options"),
            ),
            retry_policy=retry_policy,
            schedule_to_close_timeout=schedule_to_close_timeout,
        )

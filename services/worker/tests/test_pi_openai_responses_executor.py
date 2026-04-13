from __future__ import annotations

import json

import httpx
import pytest

from agent_host.contracts import (
    PiHostRuntimeState,
    PiPreparedProviderRequest,
    PiSessionExecutionState,
    PiTurnResumeState,
)
from agent_host.execution import PiOpenAIResponsesExecutor


class FakeRuntimeEnvironmentResolver:
    def __init__(self, environment: dict[str, str]) -> None:
        self._environment = environment
        self.calls: list[str] = []

    async def build_for_session(self, session_id: str) -> dict[str, str]:
        self.calls.append(session_id)
        return dict(self._environment)


def _build_state(
    provider_request: PiPreparedProviderRequest,
) -> PiSessionExecutionState:
    return PiSessionExecutionState(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        host_runtime_state=PiHostRuntimeState(
            sandbox_id="sandbox_123",
            sandbox_backend_name="e2b",
            execution_backend_id="execb_123",
        ),
        pi_turn_state=PiTurnResumeState(
            pi_loop_state_json={
                "phase": "awaiting_provider_response",
                "terminalStatus": "running",
            },
            pi_next_command_json={"type": "complete_provider_response"},
            pending_provider_request=provider_request,
        ),
    )


@pytest.mark.asyncio
async def test_complete_provider_response_builds_text_events_from_openai_response() -> (
    None
):
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["json"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "resp_123",
                "status": "completed",
                "usage": {
                    "input_tokens": 7,
                    "output_tokens": 5,
                    "total_tokens": 12,
                    "input_tokens_details": {"cached_tokens": 2},
                },
                "output": [
                    {
                        "type": "message",
                        "id": "msg_abc",
                        "phase": "final_answer",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "hello from provider",
                            }
                        ],
                    }
                ],
            },
        )

    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "gpt-4.1-mini",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://api.openai.com/v1",
            "reasoning": False,
            "input": ["text"],
            "headers": {"X-Model-Header": "model-value"},
        },
        context_json={
            "systemPrompt": "You are helpful.",
            "messages": [{"role": "user", "content": "hello"}],
        },
        options_json={
            "sessionId": "sess_cache_123",
            "cacheRetention": "long",
            "temperature": 0.2,
            "headers": {"X-Request-Header": "request-value"},
        },
    )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        resolver = FakeRuntimeEnvironmentResolver({"OPENAI_API_KEY": "test-key"})
        executor = PiOpenAIResponsesExecutor(
            runtime_environment_resolver=resolver,
            http_client=client,
        )

        updated = await executor.complete_provider_response(_build_state(provider_request))
    finally:
        await client.aclose()

    assert resolver.calls == ["sess_123"]
    assert captured["url"] == "https://api.openai.com/v1/responses"
    payload = captured["json"]
    assert payload == {
        "model": "gpt-4.1-mini",
        "input": [
            {"role": "system", "content": "You are helpful."},
            {
                "role": "user",
                "content": [{"type": "input_text", "text": "hello"}],
            },
        ],
        "store": False,
        "prompt_cache_key": "sess_cache_123",
        "prompt_cache_retention": "24h",
        "temperature": 0.2,
    }
    headers = captured["headers"]
    assert headers["authorization"] == "Bearer test-key"
    assert headers["x-model-header"] == "model-value"
    assert headers["x-request-header"] == "request-value"
    assert updated.pi_turn_state.pi_next_command_json == {
        "type": "complete_provider_response"
    }
    assert updated.pi_turn_state.pending_provider_request is None
    assert [event.event_json["type"] for event in updated.pi_turn_state.pending_provider_response_events] == [
        "start",
        "text_start",
        "text_delta",
        "text_end",
        "done",
    ]
    assert updated.pi_turn_state.pending_provider_response_events[-1].event_json == {
        "type": "done",
        "reason": "stop",
        "usage": {
            "input": 5,
            "output": 5,
            "cacheRead": 2,
            "cacheWrite": 0,
            "totalTokens": 12,
            "cost": {
                "input": 0,
                "output": 0,
                "cacheRead": 0,
                "cacheWrite": 0,
                "total": 0,
            },
        },
    }


@pytest.mark.asyncio
async def test_complete_provider_response_builds_tool_use_events() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200,
            json={
                "id": "resp_456",
                "status": "completed",
                "usage": {
                    "input_tokens": 6,
                    "output_tokens": 3,
                    "total_tokens": 9,
                    "input_tokens_details": {"cached_tokens": 0},
                },
                "output": [
                    {
                        "type": "function_call",
                        "id": "fc_123",
                        "call_id": "call_123",
                        "name": "read",
                        "arguments": '{"path":"README.md"}',
                    }
                ],
            },
        )

    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "gpt-4.1-mini",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://api.openai.com/v1",
            "reasoning": False,
            "input": ["text"],
        },
        context_json={
            "systemPrompt": "",
            "messages": [{"role": "user", "content": "read the file"}],
            "tools": [
                {
                    "name": "read",
                    "description": "Read one file",
                    "parameters": {"type": "object"},
                }
            ],
        },
        options_json={},
    )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        executor = PiOpenAIResponsesExecutor(
            runtime_environment_resolver=FakeRuntimeEnvironmentResolver(
                {"OPENAI_API_KEY": "test-key"}
            ),
            http_client=client,
        )

        updated = await executor.complete_provider_response(_build_state(provider_request))
    finally:
        await client.aclose()

    assert [event.event_json["type"] for event in updated.pi_turn_state.pending_provider_response_events] == [
        "start",
        "toolcall_start",
        "toolcall_delta",
        "toolcall_end",
        "done",
    ]
    assert updated.pi_turn_state.pending_provider_response_events[-1].event_json[
        "reason"
    ] == "toolUse"


@pytest.mark.asyncio
async def test_complete_provider_response_returns_error_event_when_provider_fails() -> (
    None
):
    async def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            401,
            json={"error": {"message": "invalid api key"}},
        )

    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "gpt-4.1-mini",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://api.openai.com/v1",
            "reasoning": False,
            "input": ["text"],
        },
        context_json={"systemPrompt": "", "messages": []},
        options_json={},
    )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        executor = PiOpenAIResponsesExecutor(
            runtime_environment_resolver=FakeRuntimeEnvironmentResolver(
                {"OPENAI_API_KEY": "test-key"}
            ),
            http_client=client,
        )

        updated = await executor.complete_provider_response(_build_state(provider_request))
    finally:
        await client.aclose()

    assert updated.pi_turn_state.pending_provider_request is None
    assert len(updated.pi_turn_state.pending_provider_response_events) == 1
    assert updated.pi_turn_state.pending_provider_response_events[0].event_json == {
        "type": "error",
        "reason": "error",
        "errorMessage": (
            "OpenAI Responses request failed with 401: invalid api key"
        ),
        "usage": {
            "input": 0,
            "output": 0,
            "cacheRead": 0,
            "cacheWrite": 0,
            "totalTokens": 0,
            "cost": {
                "input": 0,
                "output": 0,
                "cacheRead": 0,
                "cacheWrite": 0,
                "total": 0,
            },
        },
    }

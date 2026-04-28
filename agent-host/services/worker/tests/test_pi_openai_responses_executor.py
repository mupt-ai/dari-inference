from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
import pytest
from openai import APIStatusError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.contracts import PiPreparedProviderRequest
from agent_host.db import (
    Agent,
    Organization,
    Session as SessionModel,
    User,
    Version,
    metadata,
)
from agent_host.domain import SessionStatus
from agent_host.execution import InMemoryObjectStore, PiOpenAIResponsesExecutor
from agent_host.execution.cost_tracking import CostAttribution


@dataclass(frozen=True, slots=True)
class _FakeResolvedCredential:
    value: str
    managed: bool


class FakeRuntimeEnvironmentResolver:
    def __init__(self, api_key: str, *, managed: bool = False) -> None:
        self._api_key = api_key
        self._managed = managed
        self.calls: list[str] = []

    async def resolve_llm_api_key(self, session_id: str) -> str:
        self.calls.append(session_id)
        return self._api_key

    async def resolve_llm_credential(self, session_id: str) -> _FakeResolvedCredential:
        self.calls.append(session_id)
        return _FakeResolvedCredential(value=self._api_key, managed=self._managed)


class RecordingCostTracker:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def record_openrouter_llm_call(
        self,
        *,
        attribution: CostAttribution,
        response_json: dict[str, Any] | None,
        model_id: str | None,
        managed: bool,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> str | None:
        self.calls.append(
            {
                "attribution": attribution,
                "response_json": response_json,
                "model_id": model_id,
                "managed": managed,
                "started_at": started_at,
                "ended_at": ended_at,
            }
        )
        return "cost_fake"

    async def record_e2b_sandbox_runtime(
        self,
        **kwargs: object,
    ) -> str | None:
        del kwargs
        return None


class FakeOpenAIResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def model_dump(self, *, mode: str) -> dict[str, object]:
        assert mode == "json"
        return self._payload


class FakeResponsesClient:
    def __init__(
        self,
        *,
        response: FakeOpenAIResponse | None = None,
        error: Exception | None = None,
    ) -> None:
        self._response = response
        self._error = error
        self.calls: list[dict[str, object]] = []

    async def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        if self._response is None:
            raise AssertionError(
                "FakeResponsesClient was not configured with a response."
            )
        return self._response


class FakeOpenAIClient:
    def __init__(
        self,
        *,
        response: dict[str, object] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.responses = FakeResponsesClient(
            response=(None if response is None else FakeOpenAIResponse(response)),
            error=error,
        )
        self.close_calls = 0

    async def close(self) -> None:
        self.close_calls += 1


class FakeOpenAIClientFactory:
    def __init__(
        self,
        *,
        response: dict[str, object] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.calls: list[dict[str, object]] = []
        self.client = FakeOpenAIClient(response=response, error=error)

    def __call__(
        self,
        *,
        api_key: str,
        base_url: str | None,
        timeout_seconds: float,
    ) -> FakeOpenAIClient:
        self.calls.append(
            {
                "api_key": api_key,
                "base_url": base_url,
                "timeout_seconds": timeout_seconds,
            }
        )
        return self.client


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_builds_text_events_from_openai_response() -> (
    None
):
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

    resolver = FakeRuntimeEnvironmentResolver("test-key")
    factory = FakeOpenAIClientFactory(
        response={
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
        }
    )
    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=resolver,
        client_factory=factory,
    )

    events = await executor.execute_prepared_provider_request(
        session_id="sess_123",
        provider_request=provider_request,
    )

    assert resolver.calls == ["sess_123"]
    assert factory.calls == [
        {
            "api_key": "test-key",
            "base_url": "https://api.openai.com/v1",
            "timeout_seconds": 1800,
        }
    ]
    assert factory.client.close_calls == 1
    assert factory.client.responses.calls == [
        {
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
            "extra_headers": {
                "X-Model-Header": "model-value",
                "X-Request-Header": "request-value",
            },
            "timeout": 1800,
        }
    ]
    assert [event.event_json["type"] for event in events] == [
        "start",
        "text_start",
        "text_delta",
        "text_end",
        "done",
    ]
    assert events[-1].event_json == {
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
async def test_execute_prepared_provider_request_maps_openrouter_token_names() -> None:
    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "openrouter/model",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://openrouter.ai/api/v1",
            "input": ["text"],
        },
        context_json={"messages": [{"role": "user", "content": "hello"}]},
        options_json={},
    )
    factory = FakeOpenAIClientFactory(
        response={
            "id": "resp_openrouter",
            "status": "completed",
            "usage": {
                "prompt_tokens": 7,
                "completion_tokens": 5,
                "total_tokens": 12,
                "prompt_tokens_details": {"cached_tokens": 2},
            },
            "output": [],
        }
    )
    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver("test-key"),
        client_factory=factory,
    )

    events = await executor.execute_prepared_provider_request(
        session_id="sess_123",
        provider_request=provider_request,
    )

    assert events[-1].event_json["usage"] == {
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
    }


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_builds_tool_use_events() -> None:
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

    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver("test-key"),
        client_factory=FakeOpenAIClientFactory(
            response={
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
            }
        ),
    )

    events = await executor.execute_prepared_provider_request(
        session_id="sess_123",
        provider_request=provider_request,
    )

    assert [event.event_json["type"] for event in events] == [
        "start",
        "toolcall_start",
        "toolcall_delta",
        "toolcall_end",
        "done",
    ]
    assert events[-1].event_json["reason"] == "toolUse"


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_replays_reasoning_without_status_field() -> (
    None
):
    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "gpt-5.4",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://api.openai.com/v1",
            "reasoning": True,
            "input": ["text"],
        },
        context_json={
            "systemPrompt": "You are helpful.",
            "messages": [
                {
                    "role": "user",
                    "content": "create the file",
                },
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "thinking",
                            "thinkingSignature": (
                                '{"content":null,"encrypted_content":"enc_123",'
                                '"id":"rs_123","status":null,'
                                '"summary":[{"text":"Need to create the file.",'
                                '"type":"summary_text"}],"type":"reasoning"}'
                            ),
                        },
                        {
                            "type": "toolCall",
                            "id": "call_123|fc_123",
                            "name": "bash",
                            "arguments": {
                                "command": "cd /workspace && printf hi > hello.py"
                            },
                        },
                    ],
                },
                {
                    "role": "toolResult",
                    "toolCallId": "call_123|fc_123",
                    "content": [{"type": "text", "text": "(no output)"}],
                },
            ],
            "tools": [
                {
                    "name": "bash",
                    "description": "Run one shell command",
                    "parameters": {"type": "object"},
                }
            ],
        },
        options_json={"reasoning": "medium"},
    )

    factory = FakeOpenAIClientFactory(
        response={
            "id": "resp_789",
            "status": "completed",
            "usage": {
                "input_tokens": 10,
                "output_tokens": 4,
                "total_tokens": 14,
                "input_tokens_details": {"cached_tokens": 0},
            },
            "output": [
                {
                    "type": "message",
                    "id": "msg_followup",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Created hello.py.",
                        }
                    ],
                }
            ],
        }
    )
    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver("test-key"),
        client_factory=factory,
    )

    await executor.execute_prepared_provider_request(
        session_id="sess_123",
        provider_request=provider_request,
    )

    assert factory.client.responses.calls == [
        {
            "model": "gpt-5.4",
            "input": [
                {"role": "developer", "content": "You are helpful."},
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": "create the file"}],
                },
                {
                    "type": "reasoning",
                    "id": "rs_123",
                    "encrypted_content": "enc_123",
                    "summary": [
                        {"text": "Need to create the file.", "type": "summary_text"}
                    ],
                },
                {
                    "type": "function_call",
                    "call_id": "call_123",
                    "name": "bash",
                    "arguments": (
                        '{"command":"cd /workspace && printf hi > hello.py"}'
                    ),
                    "id": "fc_123",
                },
                {
                    "type": "function_call_output",
                    "call_id": "call_123",
                    "output": "(no output)",
                },
            ],
            "store": False,
            "tools": [
                {
                    "type": "function",
                    "name": "bash",
                    "description": "Run one shell command",
                    "parameters": {"type": "object"},
                    "strict": False,
                }
            ],
            "reasoning": {
                "effort": "medium",
                "summary": "auto",
            },
            "include": ["reasoning.encrypted_content"],
            "extra_headers": None,
            "timeout": 1800,
        }
    ]


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_replays_empty_reasoning_summary() -> (
    None
):
    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "gpt-5.4",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://api.openai.com/v1",
            "reasoning": True,
            "input": ["text"],
        },
        context_json={
            "systemPrompt": "You are helpful.",
            "messages": [
                {
                    "role": "user",
                    "content": "create the file",
                },
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "thinking",
                            "thinkingSignature": (
                                '{"content":null,"encrypted_content":"enc_123",'
                                '"id":"rs_123","status":"completed",'
                                '"summary":[],"type":"reasoning"}'
                            ),
                        },
                        {
                            "type": "toolCall",
                            "id": "call_123|fc_123",
                            "name": "bash",
                            "arguments": {
                                "command": "cd /workspace && printf hi > hello.py"
                            },
                        },
                    ],
                },
                {
                    "role": "toolResult",
                    "toolCallId": "call_123|fc_123",
                    "content": [{"type": "text", "text": "(no output)"}],
                },
            ],
            "tools": [
                {
                    "name": "bash",
                    "description": "Run one shell command",
                    "parameters": {"type": "object"},
                }
            ],
        },
        options_json={"reasoning": "medium"},
    )

    factory = FakeOpenAIClientFactory(
        response={
            "id": "resp_790",
            "status": "completed",
            "usage": {
                "input_tokens": 10,
                "output_tokens": 4,
                "total_tokens": 14,
                "input_tokens_details": {"cached_tokens": 0},
            },
            "output": [
                {
                    "type": "message",
                    "id": "msg_followup",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Created hello.py.",
                        }
                    ],
                }
            ],
        }
    )
    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver("test-key"),
        client_factory=factory,
    )

    await executor.execute_prepared_provider_request(
        session_id="sess_123",
        provider_request=provider_request,
    )

    assert factory.client.responses.calls[0]["input"][2] == {
        "type": "reasoning",
        "id": "rs_123",
        "encrypted_content": "enc_123",
        "summary": [],
    }


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_returns_error_event_when_provider_fails() -> (
    None
):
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

    request = httpx.Request("POST", "https://api.openai.com/v1/responses")
    response = httpx.Response(
        401,
        request=request,
        json={"error": {"message": "invalid api key"}},
    )
    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver("test-key"),
        client_factory=FakeOpenAIClientFactory(
            error=APIStatusError(
                "ignored by formatter",
                response=response,
                body={"error": {"message": "invalid api key"}},
            )
        ),
    )

    events = await executor.execute_prepared_provider_request(
        session_id="sess_123",
        provider_request=provider_request,
    )

    assert len(events) == 1
    assert events[0].event_json == {
        "type": "error",
        "reason": "error",
        "errorMessage": ("OpenAI Responses request failed with 401: invalid api key"),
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


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_loads_image_inputs_from_object_store() -> (
    None
):
    object_store = InMemoryObjectStore()
    await object_store.write_object(
        bucket="files-bucket",
        object_key="files/file_img",
        content_type="image/png",
        payload=b"fake-png",
    )
    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "gpt-4.1-mini",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://api.openai.com/v1",
            "reasoning": False,
            "input": ["text", "image"],
        },
        context_json={
            "systemPrompt": "",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "inspect the upload"},
                        {
                            "type": "image",
                            "mimeType": "image/png",
                            "bucket": "files-bucket",
                            "storageKey": "files/file_img",
                            "fileId": "file_img",
                        },
                    ],
                }
            ],
        },
        options_json={},
    )

    factory = FakeOpenAIClientFactory(
        response={
            "id": "resp_img",
            "status": "completed",
            "usage": {
                "input_tokens": 9,
                "output_tokens": 4,
                "total_tokens": 13,
                "input_tokens_details": {"cached_tokens": 0},
            },
            "output": [
                {
                    "type": "message",
                    "id": "msg_img",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "Looks good.",
                        }
                    ],
                }
            ],
        }
    )
    executor = PiOpenAIResponsesExecutor(
        object_store=object_store,
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver("test-key"),
        client_factory=factory,
    )

    await executor.execute_prepared_provider_request(
        session_id="sess_123",
        provider_request=provider_request,
    )

    assert factory.client.responses.calls == [
        {
            "model": "gpt-4.1-mini",
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": "inspect the upload"},
                        {
                            "type": "input_image",
                            "detail": "auto",
                            "image_url": "data:image/png;base64,ZmFrZS1wbmc=",
                        },
                    ],
                }
            ],
            "store": False,
            "extra_headers": None,
            "timeout": 1800,
        }
    ]


async def _build_seeded_session_factory() -> async_sessionmaker[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory: async_sessionmaker[AsyncSession] = async_sessionmaker(
        engine,
        expire_on_commit=False,
    )
    async with factory() as session:
        user = User(id="user_1", supabase_user_id="sub_1", email="u@example.com")
        organization = Organization(
            id="org_1",
            name="Example",
            slug="example",
            created_by_user_id=user.id,
        )
        agent = Agent(id="agt_1", name="Agent", organization_id=organization.id)
        version = Version(
            id="ver_1",
            agent=agent,
            manifest_json={},
            source_bundle_key="bundle",
        )
        session_record = SessionModel(
            id="sess_cost_1",
            organization_id=organization.id,
            agent_id=agent.id,
            version_id=version.id,
            status=SessionStatus.IDLE.value,
        )
        session.add_all([user, organization, agent, version, session_record])
        await session.commit()
    return factory


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_records_cost_via_openrouter() -> None:
    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "anthropic/claude-sonnet-4.6",
            "api": "openai-responses",
            "provider": "openrouter",
            "baseUrl": "https://openrouter.ai/api/v1",
            "reasoning": False,
            "input": ["text"],
        },
        context_json={
            "systemPrompt": "hi",
            "messages": [{"role": "user", "content": "ping"}],
        },
        options_json={},
    )
    factory = FakeOpenAIClientFactory(
        response={
            "id": "gen-cost-1",
            "status": "completed",
            "model": "anthropic/claude-sonnet-4.6",
            "usage": {
                "input_tokens": 10,
                "output_tokens": 3,
                "input_tokens_details": {"cached_tokens": 1},
                "cost": 0.00042,
                "cost_details": {
                    "prompt_cost": 0.0003,
                    "completion_cost": 0.00012,
                },
            },
            "output": [
                {
                    "type": "message",
                    "id": "msg_abc",
                    "content": [
                        {
                            "type": "output_text",
                            "text": "pong",
                        }
                    ],
                }
            ],
        }
    )
    tracker = RecordingCostTracker()
    session_factory = await _build_seeded_session_factory()
    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver(
            "managed-or-key",
            managed=True,
        ),
        client_factory=factory,
        cost_tracker=tracker,
        session_factory=session_factory,
    )

    await executor.execute_prepared_provider_request(
        session_id="sess_cost_1",
        provider_request=provider_request,
        message_id="msg_cost_1",
    )

    # The executor injects `extra_body={"usage": {"include": True}}` when
    # routing through OpenRouter. Without it the response omits `usage.cost`.
    assert factory.client.responses.calls[0]["extra_body"] == {
        "usage": {"include": True}
    }
    assert len(tracker.calls) == 1
    call = tracker.calls[0]
    assert call["managed"] is True
    assert call["model_id"] == "anthropic/claude-sonnet-4.6"
    assert call["response_json"]["usage"]["cost"] == 0.00042
    attribution = call["attribution"]
    assert attribution.organization_id == "org_1"
    assert attribution.agent_id == "agt_1"
    assert attribution.version_id == "ver_1"
    assert attribution.session_id == "sess_cost_1"
    assert attribution.message_id == "msg_cost_1"


@pytest.mark.asyncio
async def test_execute_prepared_provider_request_skips_extra_body_for_direct_openai() -> (
    None
):
    provider_request = PiPreparedProviderRequest(
        model_json={
            "id": "gpt-4o",
            "api": "openai-responses",
            "provider": "openai",
            "baseUrl": "https://api.openai.com/v1",
            "reasoning": False,
            "input": ["text"],
        },
        context_json={
            "systemPrompt": "hi",
            "messages": [{"role": "user", "content": "ping"}],
        },
        options_json={},
    )
    factory = FakeOpenAIClientFactory(
        response={
            "id": "resp_1",
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "id": "msg_1",
                    "content": [{"type": "output_text", "text": "pong"}],
                }
            ],
        }
    )
    executor = PiOpenAIResponsesExecutor(
        object_store=InMemoryObjectStore(),
        runtime_environment_resolver=FakeRuntimeEnvironmentResolver("user-key"),
        client_factory=factory,
    )
    await executor.execute_prepared_provider_request(
        session_id="sess_1",
        provider_request=provider_request,
    )
    assert "extra_body" not in factory.client.responses.calls[0]

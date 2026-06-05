"""Routing service app tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json

from fastapi.testclient import TestClient

from app.core.pi_executor import PiExecutionRequest, ProviderExecutionError
from app.main import create_app
from app.settings import Settings


class _FakeExecutor:
    def __init__(self) -> None:
        self.complete_requests: list[PiExecutionRequest] = []
        self.stream_requests: list[PiExecutionRequest] = []

    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        self.complete_requests.append(request)
        return _assistant_message("hello from pi")

    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        self.stream_requests.append(request)
        message = _assistant_message("hello streamed")
        yield {"type": "start", "partial": {**message, "content": []}}
        yield {
            "type": "text_delta",
            "contentIndex": 0,
            "delta": "hello ",
            "partial": message,
        }
        yield {
            "type": "text_delta",
            "contentIndex": 0,
            "delta": "streamed",
            "partial": message,
        }
        yield {"type": "done", "reason": "stop", "message": message}


class _ProviderErrorExecutor:
    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        raise ProviderExecutionError(
            message="Provider returned error",
            code="provider_bad_request",
            status_code=400,
            error_type="invalid_request_error",
            metadata={
                "provider_name": "OpenAI",
                "raw": '{"error":{"message":"Invalid role"}}',
            },
        )

    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        yield {
            "type": "error",
            "error": {
                "message": "Provider returned error",
                "code": "provider_bad_request",
                "metadata": {
                    "provider_name": "OpenAI",
                    "raw": '{"error":{"message":"Invalid role"}}',
                },
            },
        }


def _assistant_message(text: str) -> dict[str, object]:
    return {
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "api": "openai-responses",
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "usage": {
            "input": 3,
            "output": 4,
            "cacheRead": 0,
            "cacheWrite": 0,
            "totalTokens": 7,
            "cost": {
                "input": 0,
                "output": 0,
                "cacheRead": 0,
                "cacheWrite": 0,
                "total": 0,
            },
        },
        "stopReason": "stop",
        "timestamp": 1780500000000,
    }


def _client(
    executor: _FakeExecutor | None = None,
    **settings_overrides: object,
) -> TestClient:
    settings = Settings(
        docs_enabled=False,
        openapi_enabled=False,
        log_level="ERROR",
        routing_auth_required=False,
        **settings_overrides,
    )
    app = create_app(settings)
    if executor is not None:
        app.state.pi_chat_executor = executor
    return TestClient(app)


def test_health_returns_ok_and_request_id() -> None:
    client = _client()

    response = client.get("/health", headers={"X-Request-Id": "req_test"})

    assert response.status_code == 200
    assert response.headers["X-Request-Id"] == "req_test"
    assert response.json() == {"status": "ok"}


def test_models_returns_openai_compatible_list() -> None:
    client = _client()

    response = client.get("/api/v1/models")

    assert response.status_code == 200
    payload = response.json()
    assert payload["object"] == "list"
    models_by_id = {model["id"]: model for model in payload["data"]}
    assert set(models_by_id) >= {
        "openai/gpt-4.1",
        "anthropic/claude-sonnet-4-5",
        "openrouter/x-ai/grok-4.3",
    }
    model = models_by_id["openrouter/x-ai/grok-4.3"]
    assert model["object"] == "model"
    assert "created" not in model
    assert model["owned_by"] == "x-ai"
    assert model["provider"] == "openrouter"
    assert model["model_id"] == "x-ai/grok-4.3"
    assert model["api"] == "openai-completions"
    assert model["input"] == ["text", "image"]
    assert model["reasoning"] is True
    assert model["reasoning_levels"] == ["off", "minimal", "low", "medium", "high"]
    assert model["context_window"] > 0
    assert model["max_tokens"] > 0
    assert set(model["pricing"]) == {
        "input",
        "output",
        "cache_read",
        "cache_write",
    }


def test_v1_routes_remain_available_as_alias() -> None:
    client = _client()

    response = client.get("/v1/models")

    assert response.status_code == 200
    assert response.json()["object"] == "list"


def test_chat_completions_rejects_deferred_field() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "parallel_tool_calls": True,
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_field"
    assert payload["error"]["param"] == "parallel_tool_calls"


def test_chat_completions_rejects_unknown_model() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/not-real",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_model"
    assert payload["error"]["param"] == "model"


def test_chat_completions_rejects_missing_provider_key() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "missing_provider_api_key"
    assert payload["error"]["param"] == "X-Dari-Provider-Api-Key"


def test_chat_completions_rejects_unsupported_reasoning_effort() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "reasoning_effort": "low",
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_reasoning_effort"
    assert payload["error"]["param"] == "reasoning_effort"


def test_chat_completions_rejects_missing_required_reasoning_effort() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "openai/gpt-5-mini",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "missing_required_reasoning_effort"
    assert payload["error"]["param"] == "reasoning_effort"


def test_chat_completions_rejects_remote_image_url() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "describe"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://example.com/image.png"},
                        },
                    ],
                }
            ],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_remote_image_url"
    assert payload["error"]["param"] == "messages[0].content[1].image_url.url"


def test_chat_completions_rejects_audio_content_part() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_audio",
                            "input_audio": {"data": "abc", "format": "wav"},
                        }
                    ],
                }
            ],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_content_type"
    assert payload["error"]["param"] == "messages[0].content[0].type"


def test_chat_completions_rejects_malformed_text_content_part() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text"}],
                }
            ],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "invalid_message_content"
    assert payload["error"]["param"] == "messages[0].content[0].text"


def test_chat_completions_rejects_malformed_assistant_tool_call_arguments() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "search",
                                "arguments": "{not json",
                            },
                        }
                    ],
                }
            ],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "invalid_message_content"
    assert payload["error"]["param"] == "messages[0].tool_calls[0].function.arguments"


def test_chat_completions_rejects_tool_message_without_tool_call_id() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "tool", "content": "result"}],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "invalid_message_content"
    assert payload["error"]["param"] == "messages[0].tool_call_id"


def test_chat_completions_rejects_server_tool() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openrouter/openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "tools": [{"type": "openrouter:web_search", "function": {}}],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_tool_type"
    assert payload["error"]["param"] == "tools[0].type"


def test_chat_completions_rejects_strict_tool_schema() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openrouter/openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "lookup",
                        "parameters": {"type": "object", "properties": {}},
                        "strict": True,
                    },
                }
            ],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_tool_strict"
    assert payload["error"]["param"] == "tools[0].function.strict"


def test_chat_completions_rejects_unsupported_response_format_type() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openrouter/openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "response_format": {"type": "grammar", "grammar": "root ::= 'ok'"},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_response_format"
    assert payload["error"]["param"] == "response_format.type"


def test_chat_completions_rejects_image_for_text_only_model() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openrouter/qwen/qwen3-coder",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "describe"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,aGVsbG8="},
                        },
                    ],
                }
            ],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_model_input"
    assert payload["error"]["param"] == "messages[0].content[1]"


def test_chat_completions_executes_non_streaming_completion() -> None:
    executor = _FakeExecutor()
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "temperature": 0.2,
            "max_tokens": 32,
            "metadata": {"trace": "abc"},
            "user": "user_123",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["object"] == "chat.completion"
    assert payload["model"] == "openai/gpt-4.1-mini"
    assert payload["choices"] == [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "hello from pi"},
            "finish_reason": "stop",
        }
    ]
    assert payload["usage"] == {
        "prompt_tokens": 3,
        "completion_tokens": 4,
        "total_tokens": 7,
    }
    assert len(executor.complete_requests) == 1
    execution_request = executor.complete_requests[0]
    assert execution_request.selected_model.public_id == "openai/gpt-4.1-mini"
    assert execution_request.provider_api_key == "provider-key"
    assert execution_request.request.temperature == 0.2
    assert execution_request.request.max_tokens == 32
    assert execution_request.request.reasoning_effort is None
    assert execution_request.request.metadata == {"trace": "abc"}
    assert execution_request.request.user == "user_123"


def test_chat_completions_returns_structured_provider_error_metadata() -> None:
    client = _client(_ProviderErrorExecutor())

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"] == {
        "message": "Provider returned error",
        "type": "invalid_request_error",
        "param": None,
        "code": "provider_bad_request",
        "request_id": response.headers["X-Request-Id"],
        "metadata": {
            "provider_name": "OpenAI",
            "raw": '{"error":{"message":"Invalid role"}}',
        },
    }
    assert "pi-ai" not in response.text
    assert "@mupt-ai" not in response.text


def test_chat_completions_accepts_supported_openrouter_feature_fields() -> None:
    executor = _FakeExecutor()
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "openrouter/openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "temperature": 0,
            "top_p": 0.8,
            "frequency_penalty": 0.2,
            "stop": ["END"],
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "lookup",
                        "description": "Lookup a value.",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                            "required": ["query"],
                        },
                    },
                }
            ],
            "tool_choice": {
                "type": "function",
                "function": {"name": "lookup"},
            },
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "answer",
                    "schema": {
                        "type": "object",
                        "properties": {"answer": {"type": "string"}},
                        "required": ["answer"],
                    },
                    "strict": True,
                },
            },
        },
    )

    assert response.status_code == 200
    assert len(executor.complete_requests) == 1
    request = executor.complete_requests[0].request
    assert request.top_p == 0.8
    assert request.frequency_penalty == 0.2
    assert request.stop == ("END",)
    assert request.tools == (
        {
            "name": "lookup",
            "description": "Lookup a value.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    )
    assert request.tool_choice == {
        "type": "function",
        "function": {"name": "lookup"},
    }
    assert request.response_format == {
        "type": "json_schema",
        "jsonSchema": {
            "name": "answer",
            "schema": {
                "type": "object",
                "properties": {"answer": {"type": "string"}},
                "required": ["answer"],
            },
            "strict": True,
        },
    }


def test_chat_completions_accepts_openai_responses_json_schema() -> None:
    executor = _FakeExecutor()
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "answer",
                    "schema": {"type": "object", "properties": {}},
                },
            },
        },
    )

    assert response.status_code == 200
    assert executor.complete_requests[0].request.response_format == {
        "type": "json_schema",
        "jsonSchema": {
            "name": "answer",
            "schema": {"type": "object", "properties": {}},
        },
    }


def test_chat_completions_rejects_stop_for_openai_responses() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "stop": "END",
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_field_for_model"
    assert payload["error"]["param"] == "stop"
    assert "openai-responses" in payload["error"]["message"]


def test_chat_completions_rejects_frequency_penalty_for_openai_responses() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "frequency_penalty": 0.2,
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_field_for_model"
    assert payload["error"]["param"] == "frequency_penalty"
    assert "openai-responses" in payload["error"]["message"]


def test_chat_completions_rejects_top_p_for_anthropic() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "anthropic/claude-sonnet-4-5",
            "messages": [{"role": "user", "content": "hello"}],
            "top_p": 0.8,
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_field_for_model"
    assert payload["error"]["param"] == "top_p"
    assert "anthropic-messages" in payload["error"]["message"]


def test_chat_completions_rejects_json_object_for_anthropic() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "anthropic/claude-sonnet-4-5",
            "messages": [{"role": "user", "content": "hello"}],
            "response_format": {"type": "json_object"},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_field_for_model"
    assert payload["error"]["param"] == "response_format"
    assert "json_object" in payload["error"]["message"]


def test_chat_completions_accepts_routing_extension_shape() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "dari/router",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {
                "router_model": "openai/gpt-4.1-mini",
                "candidate_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-5",
                ],
                "evals": [{"name": "task_family_accuracy"}],
            },
        },
    )

    assert response.status_code == 501
    payload = response.json()
    assert payload["error"]["code"] == "routing_model_not_configured"


def test_chat_completions_rejects_router_without_candidates() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "dari/router",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {"router_model": "openai/gpt-4.1-mini"},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "invalid_routing_request"
    assert payload["error"]["param"] == "routing.candidate_models"


def test_chat_completions_rejects_unknown_candidate_model() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "dari/router",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {"candidate_models": ["openai/not-real"]},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_model"
    assert payload["error"]["param"] == "routing.candidate_models[0]"


def test_chat_completions_validation_errors_use_openai_envelope() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {"unexpected": True},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["type"] == "invalid_request_error"
    assert payload["error"]["code"] == "invalid_request"
    assert payload["error"]["param"] == "routing.unexpected"


def test_chat_completions_streams_openai_compatible_chunks() -> None:
    executor = _FakeExecutor()
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "anthropic/claude-sonnet-4-5",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _sse_payloads(response.text)
    assert events[0]["object"] == "chat.completion.chunk"
    assert events[0]["choices"][0]["delta"] == {"role": "assistant"}
    assert events[1]["choices"][0]["delta"] == {"content": "hello "}
    assert events[2]["choices"][0]["delta"] == {"content": "streamed"}
    assert events[3]["choices"][0]["finish_reason"] == "stop"
    assert events[4]["choices"] == []
    assert events[4]["usage"] == {
        "prompt_tokens": 3,
        "completion_tokens": 4,
        "total_tokens": 7,
    }
    assert response.text.rstrip().endswith("data: [DONE]")
    assert len(executor.stream_requests) == 1
    assert (
        executor.stream_requests[0].selected_model.public_id
        == "anthropic/claude-sonnet-4-5"
    )


def _sse_payloads(text: str) -> list[dict[str, object]]:
    payloads: list[dict[str, object]] = []
    for frame in text.split("\n\n"):
        if not frame.startswith("data: "):
            continue
        data = frame.removeprefix("data: ")
        if data == "[DONE]":
            continue
        decoded = json.loads(data)
        assert isinstance(decoded, dict)
        payloads.append(decoded)
    return payloads

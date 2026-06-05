"""Virtual routing model selection tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
import json

from fastapi.testclient import TestClient

from app.core.pi_executor import PiExecutionRequest
from app.main import create_app
from app.settings import Settings


class _FakeExecutor:
    def __init__(self) -> None:
        self.complete_requests: list[PiExecutionRequest] = []
        self.routing_ranked_models: list[str] = ["openrouter/openai/gpt-4o-mini"]
        self.routing_response_text: str | None = None
        self.routing_stop_reason = "stop"

    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        self.complete_requests.append(request)
        if (
            request.request.metadata
            and request.request.metadata.get("purpose") == "routing_selection"
        ):
            text = self.routing_response_text or json.dumps(
                {"ranked_models": self.routing_ranked_models}
            )
            return _assistant_message(text, stop_reason=self.routing_stop_reason)
        return _assistant_message("hello from pi")

    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        raise AssertionError("Routing selection tests use non-streaming requests.")


def _assistant_message(
    text: str,
    *,
    stop_reason: str = "stop",
) -> dict[str, object]:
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
        "stopReason": stop_reason,
        "timestamp": 1780500000000,
    }


def _client(executor: _FakeExecutor | None = None) -> TestClient:
    settings = Settings(
        docs_enabled=False,
        openapi_enabled=False,
        log_level="ERROR",
        routing_auth_required=False,
        routing_selector_provider_api_key="selector-key",
    )
    app = create_app(settings)
    if executor is not None:
        app.state.pi_chat_executor = executor
    return TestClient(app)


def test_chat_completions_executes_virtual_router_selection() -> None:
    executor = _FakeExecutor()
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {
                "candidate_models": [
                    "anthropic/claude-sonnet-4-5",
                    "openrouter/openai/gpt-4o-mini",
                ],
                "instructions": "Prefer the cheaper compatible model.",
            },
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["model"] == "openrouter/openai/gpt-4o-mini"
    assert len(executor.complete_requests) == 2
    selector_request = executor.complete_requests[0]
    final_request = executor.complete_requests[1]
    assert selector_request.selected_model.public_id == "openai/gpt-5.4-nano"
    assert selector_request.provider_api_key == "selector-key"
    assert selector_request.request.response_format == {
        "type": "json_schema",
        "jsonSchema": {
            "name": "dari_routing_selection",
            "strict": True,
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "ranked_models": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": [
                                "anthropic/claude-sonnet-4-5",
                                "openrouter/openai/gpt-4o-mini",
                            ],
                        },
                        "minItems": 1,
                        "maxItems": 2,
                    }
                },
                "required": ["ranked_models"],
            },
        },
    }
    selector_prompt = str(selector_request.request.messages[1].content)
    assert "<routing_instructions>" in selector_prompt
    assert "Prefer the cheaper compatible model." in selector_prompt
    assert "user: hello" in selector_prompt
    assert final_request.selected_model.public_id == "openrouter/openai/gpt-4o-mini"
    assert final_request.provider_api_key == "provider-key"


def test_chat_completions_rejects_router_without_candidates() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {},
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
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {"candidate_models": ["openai/not-real"]},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_model"
    assert payload["error"]["param"] == "routing.candidate_models[0]"


def test_chat_completions_rejects_routing_options_for_concrete_model() -> None:
    client = _client()

    for routing in ({}, {"candidate_models": ["openai/gpt-4.1-mini"]}):
        response = client.post(
            "/api/v1/chat/completions",
            json={
                "model": "openai/gpt-4.1-mini",
                "messages": [{"role": "user", "content": "hello"}],
                "routing": routing,
            },
        )

        assert response.status_code == 400
        payload = response.json()
        assert payload["error"]["code"] == "invalid_routing_request"
        assert payload["error"]["param"] == "routing"


def test_chat_completions_filters_routing_candidates_by_feature_support() -> None:
    executor = _FakeExecutor()
    executor.routing_ranked_models = ["openrouter/openai/gpt-4o-mini"]
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "top_p": 0.8,
            "routing": {
                "candidate_models": [
                    "anthropic/claude-sonnet-4-5",
                    "openrouter/openai/gpt-4o-mini",
                ]
            },
        },
    )

    assert response.status_code == 200
    selector_request = executor.complete_requests[0].request
    response_format = selector_request.response_format or {}
    json_schema = response_format["jsonSchema"]
    schema = json_schema["schema"]
    ranked_models = schema["properties"]["ranked_models"]
    assert ranked_models["items"]["enum"] == ["openrouter/openai/gpt-4o-mini"]


def test_chat_completions_uses_deterministic_recent_conversation_window() -> None:
    executor = _FakeExecutor()
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "dari/routing",
            "messages": [
                {"role": "user", "content": "older user"},
                {"role": "assistant", "content": "older assistant"},
                {"role": "user", "content": "previous user"},
                {"role": "assistant", "content": "previous assistant"},
                {"role": "user", "content": "current user"},
            ],
            "routing": {
                "candidate_models": [
                    "openrouter/openai/gpt-4o-mini",
                    "anthropic/claude-sonnet-4-5",
                ]
            },
        },
    )

    assert response.status_code == 200
    selector_prompt = str(executor.complete_requests[0].request.messages[1].content)
    assert "user: previous user" in selector_prompt
    assert "assistant: previous assistant" in selector_prompt
    assert "user: current user" in selector_prompt
    assert "older user" not in selector_prompt
    assert "older assistant" not in selector_prompt


def test_chat_completions_rejects_router_when_no_candidates_are_compatible() -> None:
    client = _client()

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "top_p": 0.8,
            "routing": {"candidate_models": ["anthropic/claude-sonnet-4-5"]},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "no_compatible_candidate_models"
    assert payload["error"]["param"] == "routing.candidate_models"


def test_chat_completions_rejects_invalid_selector_json() -> None:
    executor = _FakeExecutor()
    executor.routing_response_text = "not json"
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {"candidate_models": ["openrouter/openai/gpt-4o-mini"]},
        },
    )

    assert response.status_code == 502
    payload = response.json()
    assert payload["error"]["code"] == "routing_selector_invalid_output"


def test_chat_completions_rejects_selector_error_stop() -> None:
    executor = _FakeExecutor()
    executor.routing_response_text = json.dumps(
        {"ranked_models": ["openrouter/openai/gpt-4o-mini"]}
    )
    executor.routing_stop_reason = "error"
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {"candidate_models": ["openrouter/openai/gpt-4o-mini"]},
        },
    )

    assert response.status_code == 502
    payload = response.json()
    assert payload["error"]["code"] == "routing_selector_failed"


def test_chat_completions_rejects_selector_choice_outside_candidates() -> None:
    executor = _FakeExecutor()
    executor.routing_ranked_models = ["openai/gpt-4.1-mini"]
    client = _client(executor)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": "provider-key"},
        json={
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {"candidate_models": ["openrouter/openai/gpt-4o-mini"]},
        },
    )

    assert response.status_code == 502
    payload = response.json()
    assert payload["error"]["code"] == "routing_selector_invalid_choice"

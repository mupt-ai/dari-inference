"""Routing service app tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings


def _client() -> TestClient:
    settings = Settings(
        docs_enabled=False,
        openapi_enabled=False,
        log_level="ERROR",
    )
    return TestClient(create_app(settings))


def test_health_returns_ok_and_request_id() -> None:
    client = _client()

    response = client.get("/health", headers={"X-Request-Id": "req_test"})

    assert response.status_code == 200
    assert response.headers["X-Request-Id"] == "req_test"
    assert response.json() == {"status": "ok"}


def test_models_returns_openai_compatible_list() -> None:
    client = _client()

    response = client.get("/v1/models")

    assert response.status_code == 200
    payload = response.json()
    assert payload["object"] == "list"
    assert {model["id"] for model in payload["data"]} >= {
        "openai/gpt-4.1",
        "anthropic/claude-sonnet-4-5",
    }


def test_chat_completions_rejects_deferred_field() -> None:
    client = _client()

    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "response_format": {"type": "json_object"},
        },
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "unsupported_field"
    assert payload["error"]["param"] == "response_format"


def test_chat_completions_fails_loudly_until_execution_is_wired() -> None:
    client = _client()

    response = client.post(
        "/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert response.status_code == 501
    payload = response.json()
    assert payload["error"]["code"] == "execution_not_configured"


def test_chat_completions_accepts_routing_extension_shape() -> None:
    client = _client()

    response = client.post(
        "/v1/chat/completions",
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
    assert payload["error"]["code"] == "execution_not_configured"


def test_chat_completions_rejects_router_without_candidates() -> None:
    client = _client()

    response = client.post(
        "/v1/chat/completions",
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


def test_chat_completions_validation_errors_use_openai_envelope() -> None:
    client = _client()

    response = client.post(
        "/v1/chat/completions",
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

"""Routing request size limit tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings


def _client(**settings_overrides: object) -> TestClient:
    settings = Settings(
        docs_enabled=False,
        openapi_enabled=False,
        log_level="ERROR",
        routing_auth_required=False,
        **settings_overrides,
    )
    return TestClient(create_app(settings))


def test_chat_completions_rejects_request_body_over_limit() -> None:
    client = _client(max_request_body_bytes=128)

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Request-Id": "req_body_limit"},
        content=b'{"model":"openai/gpt-4.1-mini","messages":[' + (b'"x"' * 128),
    )

    assert response.status_code == 413
    assert response.headers["X-Request-Id"] == "req_body_limit"
    payload = response.json()
    assert payload["error"]["code"] == "request_too_large"
    assert payload["error"]["param"] is None


def test_chat_completions_rejects_total_text_over_limit() -> None:
    client = _client(max_total_text_bytes=5)

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "too long"}],
        },
    )

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"]["code"] == "request_too_large"
    assert payload["error"]["param"] == "messages"


def test_chat_completions_rejects_data_url_image_over_limit() -> None:
    client = _client(max_data_url_image_bytes=4)

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64,aGVsbG8="
                            },
                        },
                    ],
                }
            ],
        },
    )

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"]["code"] == "request_too_large"
    assert payload["error"]["param"] == "messages[0].content[0].image_url.url"


def test_chat_completions_rejects_tools_over_limit() -> None:
    client = _client(max_tools_bytes=128)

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
                        "description": "x" * 256,
                        "parameters": {"type": "object", "properties": {}},
                    },
                }
            ],
        },
    )

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"]["code"] == "request_too_large"
    assert payload["error"]["param"] == "tools"


def test_chat_completions_rejects_metadata_over_limit() -> None:
    client = _client(max_metadata_value_chars=3)

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "openai/gpt-4.1-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "metadata": {"trace": "abcd"},
        },
    )

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"]["code"] == "request_too_large"
    assert payload["error"]["param"] == "metadata.trace"


def test_chat_completions_rejects_routing_options_over_limit() -> None:
    client = _client(max_routing_bytes=64)

    response = client.post(
        "/api/v1/chat/completions",
        json={
            "model": "dari/router",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {
                "router_model": "openai/gpt-4.1-mini",
                "candidate_models": ["openai/gpt-4.1-mini"],
                "evals": [{"rubric": "x" * 256}],
            },
        },
    )

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"]["code"] == "request_too_large"
    assert payload["error"]["param"] == "routing"

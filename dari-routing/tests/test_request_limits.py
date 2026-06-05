"""Routing request size limit tests."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from fastapi.testclient import TestClient
from starlette.types import Message, Scope, Send

from app.main import create_app
from app.middleware.request_body_limit import RequestBodyLimitMiddleware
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


def test_body_limit_middleware_replays_buffer_before_disconnect() -> None:
    receive_app: Callable[[], Awaitable[Message]]

    async def app(
        scope: Scope, receive: Callable[[], Awaitable[Message]], send: Send
    ) -> None:
        del scope, send
        nonlocal receive_app
        receive_app = receive
        observed.append(await receive())
        observed.append(await receive())

    receive_app = _missing_receive
    observed: list[Message] = []
    received: list[Message] = [
        {"type": "http.request", "body": b'{"model"', "more_body": True},
        {"type": "http.disconnect"},
    ]

    async def receive() -> Message:
        return received.pop(0)

    async def send(message: Message) -> None:
        del message

    middleware = RequestBodyLimitMiddleware(app, max_body_bytes=128)
    scope: Scope = {"type": "http", "headers": []}

    asyncio.run(middleware(scope, receive, send))

    assert observed == [
        {"type": "http.request", "body": b'{"model"', "more_body": True},
        {"type": "http.disconnect"},
    ]
    assert receive_app is not _missing_receive


async def _missing_receive() -> Message:
    raise AssertionError("receive was not assigned")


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
                            "image_url": {"url": "data:image/png;base64,aGVsbG8="},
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
            "model": "dari/routing",
            "messages": [{"role": "user", "content": "hello"}],
            "routing": {
                "candidate_models": ["openai/gpt-4.1-mini"],
                "instructions": "x" * 256,
            },
        },
    )

    assert response.status_code == 413
    payload = response.json()
    assert payload["error"]["code"] == "request_too_large"
    assert payload["error"]["param"] == "routing"

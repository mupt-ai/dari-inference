"""Opt-in live provider tests for routing core.

These tests make paid provider calls. They run only when provider keys are
available in the process environment and pi-ai can be imported by Node.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings


_LIVE_CASES = [
    ("openai", "OPENAI_API_KEY", "openai/gpt-4o-mini"),
    ("anthropic", "ANTHROPIC_API_KEY", "anthropic/claude-haiku-4-5-20251001"),
    ("openrouter", "OPENROUTER_API_KEY", "openrouter/openai/gpt-4o-mini"),
]

_SMOKE_MAX_TOKENS = 32


@pytest.mark.parametrize(("provider", "env_name", "model"), _LIVE_CASES)
def test_live_provider_non_streaming_completion(
    provider: str,
    env_name: str,
    model: str,
) -> None:
    _require_live_provider(provider, env_name)
    client = _live_client()

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": os.environ[env_name]},
        json={
            "model": model,
            "messages": [{"role": "user", "content": "Reply exactly: pong"}],
            "max_tokens": _SMOKE_MAX_TOKENS,
            "temperature": 0,
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["object"] == "chat.completion"
    assert payload["choices"][0]["message"]["role"] == "assistant"
    assert "pong" in payload["choices"][0]["message"]["content"].lower()
    assert payload["usage"]["total_tokens"] >= 0


@pytest.mark.parametrize(("provider", "env_name", "model"), _LIVE_CASES)
def test_live_provider_supported_options_non_streaming(
    provider: str,
    env_name: str,
    model: str,
) -> None:
    _require_live_provider(provider, env_name)
    client = _live_client()
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Reply with only the requested word."},
            {"role": "user", "content": "Reply exactly: pong"},
        ],
        "max_completion_tokens": _SMOKE_MAX_TOKENS,
        "temperature": 0,
        "metadata": {"live_test": provider},
        "user": f"live_test_{provider}",
    }
    if provider == "anthropic":
        body["reasoning_effort"] = "low"

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": os.environ[env_name]},
        json=body,
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["object"] == "chat.completion"
    assert payload["model"] == model
    assert "pong" in payload["choices"][0]["message"]["content"].lower()


@pytest.mark.parametrize(
    ("provider", "env_name", "model", "extra_fields"),
    [
        (
            "openai",
            "OPENAI_API_KEY",
            "openai/gpt-4o-mini",
            {"top_p": 0.9},
        ),
        (
            "anthropic",
            "ANTHROPIC_API_KEY",
            "anthropic/claude-haiku-4-5-20251001",
            {"stop": ["STOP_HERE"]},
        ),
        (
            "openrouter",
            "OPENROUTER_API_KEY",
            "openrouter/openai/gpt-4o-mini",
            {
                "top_p": 0.9,
                "frequency_penalty": 0,
                "stop": ["STOP_HERE"],
            },
        ),
    ],
)
def test_live_provider_structured_output_options(
    provider: str,
    env_name: str,
    model: str,
    extra_fields: dict[str, object],
) -> None:
    _require_live_provider(provider, env_name)
    client = _live_client()

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": os.environ[env_name]},
        json={
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": "Return JSON with answer set to pong. Do not add prose.",
                }
            ],
            "max_completion_tokens": _SMOKE_MAX_TOKENS,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "live_smoke",
                    "schema": {
                        "type": "object",
                        "properties": {"answer": {"type": "string"}},
                        "required": ["answer"],
                        "additionalProperties": False,
                    },
                },
            },
            **extra_fields,
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    content = payload["choices"][0]["message"]["content"]
    decoded = json.loads(content)
    assert decoded["answer"].lower() == "pong"


@pytest.mark.parametrize(("provider", "env_name", "model"), _LIVE_CASES)
def test_live_provider_forced_tool_choice(
    provider: str,
    env_name: str,
    model: str,
) -> None:
    _require_live_provider(provider, env_name)
    client = _live_client()

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": os.environ[env_name]},
        json={
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": "Use the lookup tool for the word pong.",
                }
            ],
            "max_completion_tokens": _SMOKE_MAX_TOKENS,
            "temperature": 0,
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "lookup",
                        "description": "Look up a requested word.",
                        "parameters": {
                            "type": "object",
                            "properties": {"word": {"type": "string"}},
                            "required": ["word"],
                        },
                    },
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": "lookup"}},
        },
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    choice = payload["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    tool_calls = choice["message"]["tool_calls"]
    assert tool_calls[0]["type"] == "function"
    assert tool_calls[0]["function"]["name"] == "lookup"
    assert isinstance(json.loads(tool_calls[0]["function"]["arguments"]), dict)


@pytest.mark.parametrize(("provider", "env_name", "model"), _LIVE_CASES)
def test_live_provider_streaming_completion(
    provider: str,
    env_name: str,
    model: str,
) -> None:
    _require_live_provider(provider, env_name)
    client = _live_client()

    response = client.post(
        "/api/v1/chat/completions",
        headers={"X-Dari-Provider-Api-Key": os.environ[env_name]},
        json={
            "model": model,
            "messages": [{"role": "user", "content": "Reply exactly: pong"}],
            "max_tokens": _SMOKE_MAX_TOKENS,
            "temperature": 0,
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    )

    assert response.status_code == 200, response.text
    payloads = _sse_payloads(response.text)
    text = "".join(
        choice["delta"].get("content", "")
        for payload in payloads
        for choice in payload.get("choices", [])
        if isinstance(choice.get("delta"), dict)
    )
    assert "pong" in text.lower()
    assert payloads[-1]["choices"] == []
    assert payloads[-1]["usage"]["total_tokens"] >= 0
    assert response.text.rstrip().endswith("data: [DONE]")


def _live_client() -> TestClient:
    return TestClient(
        create_app(
            Settings(
                docs_enabled=False,
                openapi_enabled=False,
                log_level="ERROR",
                pi_ai_import=os.environ.get(
                    "DARI_PI_AI_IMPORT",
                    "@mupt-ai/pi-ai",
                ),
            )
        )
    )


def _require_live_provider(provider: str, env_name: str) -> None:
    if os.environ.get(env_name) is None:
        pytest.skip(f"{env_name} is not set; skipping live {provider} test")
    if shutil.which("node") is None:
        pytest.skip("node is required for live pi-ai provider tests")
    if not _node_can_import_pi_ai():
        pytest.skip("DARI_PI_AI_IMPORT/@mupt-ai/pi-ai is not importable by Node")


def _node_can_import_pi_ai() -> bool:
    spec = os.environ.get("DARI_PI_AI_IMPORT", "@mupt-ai/pi-ai")
    script = """
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const spec = process.argv[1];
let importSpec = spec;
if (spec.startsWith('/') || spec.startsWith('.')) {
  const resolved = path.resolve(spec);
  const distPath = path.join(resolved, 'dist', 'index.js');
  importSpec = pathToFileURL(fs.existsSync(distPath) ? distPath : resolved).href;
}
import(importSpec);
"""
    completed = subprocess.run(
        ["node", "-e", script, spec],
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode == 0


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

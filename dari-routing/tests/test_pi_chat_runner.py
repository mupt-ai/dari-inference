"""Tests for the Node pi-ai chat runner."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

_RUNNER_PATH = (
    Path(__file__).parents[1] / "app" / "runtime_assets" / "pi_chat_runner.cjs"
)


def test_pi_chat_runner_completes_with_fake_pi_ai(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_runner(
        fake_pi_ai,
        {
            "mode": "complete",
            "model": {"id": "openai/gpt-4.1-mini"},
            "context": {"messages": [{"role": "user", "content": "hello"}]},
            "options": {"temperature": 0.2, "apiKey": "provider-key"},
            "settings": {"timeout_seconds": 30},
        },
    )

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["message"]["content"][0]["text"] == json.dumps(
        {
            "method": "completeSimple",
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "temperature": 0.2,
            "apiKey": "provider-key",
            "messageCount": 1,
        },
        separators=(",", ":"),
    )


def test_pi_chat_runner_streams_with_fake_pi_ai(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_runner(
        fake_pi_ai,
        {
            "mode": "stream",
            "model": {"id": "openrouter/x-ai/grok-4.3"},
            "context": {"messages": [{"role": "user", "content": "hello"}]},
            "options": {"apiKey": "provider-key"},
            "settings": {"timeout_seconds": 30},
        },
    )

    assert result.returncode == 0, result.stderr
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert [line["event"]["type"] for line in lines] == [
        "start",
        "text_delta",
        "done",
    ]
    done_message = lines[-1]["event"]["message"]
    assert done_message["provider"] == "openrouter"
    assert done_message["model"] == "x-ai/grok-4.3"


def test_pi_chat_runner_outputs_structured_provider_errors(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_runner(
        fake_pi_ai,
        {
            "mode": "complete",
            "model": {"id": "openai/gpt-4.1-mini"},
            "context": {"messages": [{"role": "user", "content": "fail"}]},
            "options": {
                "apiKey": "provider-key",
                "metadata": {"fakeFailure": "upstream"},
            },
            "settings": {"timeout_seconds": 30},
        },
    )

    assert result.returncode == 1
    assert result.stderr == ""
    payload = json.loads(result.stdout)
    assert payload["error"]["message"] == "Provider returned error"
    assert payload["error"]["code"] == "provider_bad_request"
    assert payload["error"]["metadata"] == {
        "provider_name": "OpenAI",
        "raw": '{"error":{"message":"Invalid role","code":"invalid_value"}}',
    }
    assert "pi-ai" not in result.stdout
    assert "@mupt-ai" not in result.stdout


def test_pi_chat_runner_streams_structured_provider_errors(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_runner(
        fake_pi_ai,
        {
            "mode": "stream",
            "model": {"id": "openai/gpt-4.1-mini"},
            "context": {"messages": [{"role": "user", "content": "fail"}]},
            "options": {
                "apiKey": "provider-key",
                "metadata": {"fakeFailure": "stream"},
            },
            "settings": {"timeout_seconds": 30},
        },
    )

    assert result.returncode == 0
    assert result.stderr == ""
    lines = [json.loads(line) for line in result.stdout.splitlines()]
    assert lines == [
        {
            "event": {
                "type": "error",
                "error": {
                    "message": "Provider returned error",
                    "type": "invalid_request_error",
                    "code": "provider_bad_request",
                    "status": 400,
                    "provider": "openai",
                    "api": "openai-responses",
                    "model": "gpt-4.1-mini",
                    "metadata": {
                        "raw": '{\n  "error": {\n    "message": "Invalid stream role"\n  }\n}'
                    },
                },
            }
        }
    ]


def _run_runner(
    fake_pi_ai: Path,
    payload: dict[str, object],
) -> subprocess.CompletedProcess[str]:
    if shutil.which("node") is None:
        pytest.skip("node is required to run the pi chat runner")
    return subprocess.run(
        ["node", str(_RUNNER_PATH)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
        env={
            **os.environ,
            "DARI_PI_AI_IMPORT": str(fake_pi_ai),
        },
    )


def _write_fake_pi_ai(package_root: Path) -> Path:
    (package_root / "dist").mkdir(parents=True)
    (package_root / "package.json").write_text('{"type":"module"}\n', encoding="utf-8")
    (package_root / "dist" / "index.js").write_text(
        """
import { setTimeout as delay } from 'node:timers/promises';

export function getModel(provider, id) {
  return {
    id,
    name: id,
    provider,
    api: provider === 'anthropic' ? 'anthropic-messages' : provider === 'openai' ? 'openai-responses' : 'openai-completions',
    baseUrl: provider === 'anthropic' ? 'https://api.anthropic.com' : provider === 'openai' ? 'https://api.openai.com/v1' : 'https://openrouter.ai/api/v1',
    input: ['text'],
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
    contextWindow: 128000,
    maxTokens: 16384,
  };
}

export async function completeSimple(model, context, options) {
  if (options.metadata && options.metadata.fakeFailure === 'upstream') {
    const error = new Error('Provider returned error');
    error.status = 400;
    error.error = {
      metadata: {
        provider_name: 'OpenAI',
        raw: '{"error":{"message":"Invalid role","code":"invalid_value"}}',
      },
    };
    throw error;
  }
  return message(model, JSON.stringify({
    method: 'completeSimple',
    provider: model.provider,
    model: model.id,
    temperature: options.temperature,
    apiKey: options.apiKey,
    messageCount: context.messages.length,
  }));
}

export function streamSimple(model, _context, _options) {
  if (_options.metadata && _options.metadata.fakeFailure === 'stream') {
    const events = [
      {
        type: 'error',
        error: {
          errorMessage: 'Provider returned error\\n{"error":{"message":"Invalid stream role"}}',
          status: 400,
        },
      },
    ];
    return {
      async *[Symbol.asyncIterator]() {
        for (const event of events) {
          await delay(1);
          yield event;
        }
      }
    };
  }
  const events = [
    { type: 'start', partial: message(model, '') },
    { type: 'text_delta', contentIndex: 0, delta: 'hello', partial: message(model, 'hello') },
    { type: 'done', reason: 'stop', message: message(model, 'hello') },
  ];
  return {
    async *[Symbol.asyncIterator]() {
      for (const event of events) {
        await delay(1);
        yield event;
      }
    }
  };
}

function message(model, text) {
  return {
    role: 'assistant',
    content: [{ type: 'text', text }],
    api: model.api,
    provider: model.provider,
    model: model.id,
    usage: { input: 1, output: 1, cacheRead: 0, cacheWrite: 0, totalTokens: 2, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
    stopReason: 'stop',
    timestamp: 1780500000000,
  };
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return package_root

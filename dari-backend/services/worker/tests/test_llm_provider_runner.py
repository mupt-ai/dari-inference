from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any


_RUNNER_PATH = (
    Path(__file__).parents[1] / "app" / "runtime_assets" / "llm_provider_runner.cjs"
)


def _write_fake_pi_ai(package_root: Path) -> Path:
    (package_root / "dist").mkdir(parents=True)
    (package_root / "package.json").write_text('{"type":"module"}\n')
    (package_root / "dist" / "index.js").write_text(
        """
export function getModel(provider, id) {
  if (provider === 'anthropic' && id === 'claude-sonnet-4-6') {
    return {
      id,
      name: id,
      provider: 'anthropic',
      api: 'anthropic-messages',
      baseUrl: 'https://api.anthropic.com',
      input: ['text'],
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      contextWindow: 128000,
      maxTokens: 16384,
    };
  }
  if (provider === 'openrouter' && id === 'x-ai/grok-code-fast-1') {
    return {
      id,
      name: id,
      provider: 'openrouter',
      api: 'openai-completions',
      baseUrl: 'https://openrouter.ai/api/v1',
      input: ['text'],
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      contextWindow: 128000,
      maxTokens: 16384,
    };
  }
  return undefined;
}

export async function complete(model, _context, options) {
  return {
    role: 'assistant',
    content: [{
      type: 'text',
      text: JSON.stringify({ apiKey: options.apiKey, provider: model.provider, api: model.api }),
    }],
    usage: { input: 1, output: 1, cacheRead: 0, cacheWrite: 0 },
    stopReason: 'stop',
  };
}
""".strip()
        + "\n"
    )
    return package_root


def _run_provider_runner(
    fake_pi_ai: Path,
    payload: dict[str, Any],
    *,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    result = subprocess.run(
        ["node", str(_RUNNER_PATH)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
        env={
            **os.environ,
            "DARI_PI_AI_IMPORT": str(fake_pi_ai),
            **(env or {}),
        },
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _payload(
    settings: dict[str, Any],
    *,
    model_id: str = "anthropic/claude-sonnet-4.6",
    provider: str | None = "anthropic",
) -> dict[str, Any]:
    model_json = {"id": model_id}
    if provider is not None:
        model_json["provider"] = provider
    return {
        "request": {
            "kind": "provider",
            "model_json": model_json,
            "context_json": {"messages": []},
            "options_json": {},
        },
        "settings": settings,
    }


def _assistant_payload(result: dict[str, Any]) -> dict[str, Any]:
    message = result["message_json"]
    return json.loads(message["content"][0]["text"])


def test_anthropic_prefixed_model_uses_direct_anthropic_provider(
    tmp_path: Path,
) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        _payload(
            {
                "llm_api_key": "managed-anthropic-key",
                "llm_api_key_name": "ANTHROPIC_API_KEY",
                "llm_api_key_managed": True,
            }
        ),
        env={"ANTHROPIC_API_KEY": "managed-anthropic-key"},
    )

    assistant_payload = _assistant_payload(result)
    assert assistant_payload == {
        "apiKey": "managed-anthropic-key",
        "provider": "anthropic",
        "api": "anthropic-messages",
    }


def test_byok_provider_key_mismatch_still_uses_supplied_secret(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        _payload(
            {
                "llm_api_key": "user-supplied-compatible-key",
                "llm_api_key_name": "MY_COMPATIBLE_LLM_KEY",
                "llm_api_key_managed": False,
            }
        ),
        env={"OPENROUTER_API_KEY": "managed-openrouter-key"},
    )

    assert _assistant_payload(result)["apiKey"] == "user-supplied-compatible-key"


def test_other_provider_prefixed_model_uses_openrouter(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        _payload(
            {
                "llm_api_key": "managed-openrouter-key",
                "llm_api_key_name": "OPENROUTER_API_KEY",
                "llm_api_key_managed": True,
            },
            model_id="x-ai/grok-code-fast-1",
            provider="openrouter",
        ),
        env={"OPENROUTER_API_KEY": "managed-openrouter-key"},
    )

    assistant_payload = _assistant_payload(result)
    assert assistant_payload == {
        "apiKey": "managed-openrouter-key",
        "provider": "openrouter",
        "api": "openai-completions",
    }

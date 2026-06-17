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
  if (provider === 'baseten' && id === 'deepseek-ai/DeepSeek-V4-Pro') {
    return {
      id,
      name: id,
      provider: 'baseten',
      api: 'openai-completions',
      baseUrl: 'https://inference.baseten.co/v1',
      input: ['text'],
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
      contextWindow: 128000,
      maxTokens: 16384,
    };
  }
  if (provider === 'openai' && id === 'gpt-4.1-mini') {
    return {
      id,
      name: id,
      provider: 'openai',
      api: 'openai-responses',
      baseUrl: 'https://api.openai.com/v1',
      input: ['text'],
      cost: { input: 2, output: 8, cacheRead: 0.5, cacheWrite: 3 },
      contextWindow: 128000,
      maxTokens: 16384,
    };
  }
  return undefined;
}

export async function complete(model, _context, options) {
  const payload = { apiKey: options.apiKey, provider: model.provider, api: model.api };
  if (model.headers) payload.headers = model.headers;
  if (model.id === 'dari/routing') payload.baseUrl = model.baseUrl;
  const message = {
    role: 'assistant',
    content: [{
      type: 'text',
      text: JSON.stringify(payload),
    }],
    usage: { input: 10, output: 3, cacheRead: 2, cacheWrite: 1 },
    stopReason: 'stop',
  };
  if (model.id === 'dari/routing') {
    message.responseModel = 'openai/gpt-4.1-mini';
    const routingHeaders = {
      'x-dari-selected-model': 'openai/gpt-4.1-mini',
      'x-dari-provider-key-source': 'user',
    };
    await options.onResponse?.({
      headers: options.responseHeadersShape === 'headers'
        ? new Headers(routingHeaders)
        : routingHeaders,
    });
  }
  return message;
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
    result = _run_provider_runner_process(fake_pi_ai, payload, env=env)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _run_provider_runner_process(
    fake_pi_ai: Path,
    payload: dict[str, Any],
    *,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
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
        env={"BASETEN_API_KEY": "managed-baseten-key"},
    )

    assert _assistant_payload(result)["apiKey"] == "user-supplied-compatible-key"


def test_baseten_prefixed_model_uses_baseten(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        _payload(
            {
                "llm_api_key": "managed-baseten-key",
                "llm_api_key_name": "BASETEN_API_KEY",
                "llm_api_key_managed": True,
            },
            model_id="baseten/deepseek-ai/DeepSeek-V4-Pro",
            provider=None,
        ),
        env={"BASETEN_API_KEY": "managed-baseten-key"},
    )

    assistant_payload = _assistant_payload(result)
    assert assistant_payload == {
        "apiKey": "managed-baseten-key",
        "provider": "baseten",
        "api": "openai-completions",
    }


def test_baseten_direct_cost_uses_model_rates_when_pi_omits_cost(
    tmp_path: Path,
) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        _payload(
            {
                "llm_api_key": "managed-baseten-key",
                "llm_api_key_name": "BASETEN_API_KEY",
                "llm_api_key_managed": True,
            },
            model_id="baseten/moonshotai/Kimi-K2.7-Code",
            provider=None,
        ),
        env={"BASETEN_API_KEY": "managed-baseten-key"},
    )

    assert result["cost_json"] == {
        "provider": "baseten",
        "model": "baseten/moonshotai/Kimi-K2.7-Code",
        "input_tokens": 10,
        "cached_input_tokens": 2,
        "reasoning_tokens": 0,
        "output_tokens": 3,
        "total_cost_usd": "0.00002182",
        "started_at": result["cost_json"]["started_at"],
        "ended_at": result["cost_json"]["ended_at"],
        "provider_request_id": None,
        "input_cost_usd": "0.0000095",
        "cached_input_cost_usd": "3.2e-7",
        "reasoning_cost_usd": "0",
        "output_cost_usd": "0.000012",
        "metadata_json": {"provider": "baseten"},
        "managed": True,
    }


def test_baseten_model_missing_from_pi_registry_uses_baked_metadata(
    tmp_path: Path,
) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        _payload(
            {
                "llm_api_key": "managed-baseten-key",
                "llm_api_key_name": "BASETEN_API_KEY",
                "llm_api_key_managed": True,
            },
            model_id="baseten/moonshotai/Kimi-K2.7-Code",
            provider=None,
        ),
        env={"BASETEN_API_KEY": "managed-baseten-key"},
    )

    assistant_payload = _assistant_payload(result)
    assert assistant_payload == {
        "apiKey": "managed-baseten-key",
        "provider": "baseten",
        "api": "openai-completions",
    }


def test_dari_routing_model_accepts_internal_token_name(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        {
            "request": {
                "kind": "provider",
                "model_json": {
                    "id": "dari/routing",
                    "baseUrl": "https://routing.example/rtr_123",
                    "headers": {"X-Dari-Organization-Id": "org_123"},
                },
                "context_json": {"messages": []},
                "options_json": {},
            },
            "settings": {
                "llm_api_key": "internal-routing-token",
                "llm_api_key_name": "DARI_ROUTING_INTERNAL_TOKEN",
                "llm_api_key_managed": True,
                "routing_base_url": "https://routing.example",
                "routing_router_id": "rtr_123",
                "routing_organization_id": "org_123",
            },
        },
    )

    assert _assistant_payload(result) == {
        "apiKey": "internal-routing-token",
        "provider": "baseten",
        "api": "openai-completions",
        "headers": {"X-Dari-Organization-Id": "org_123"},
        "baseUrl": "https://routing.example/rtr_123",
    }
    assert result["cost_json"] == {
        "provider": "openai",
        "model": "openai/gpt-4.1-mini",
        "input_tokens": 10,
        "cached_input_tokens": 2,
        "reasoning_tokens": 0,
        "output_tokens": 3,
        "total_cost_usd": "0.000048",
        "started_at": result["cost_json"]["started_at"],
        "ended_at": result["cost_json"]["ended_at"],
        "provider_request_id": None,
        "input_cost_usd": "0.00002",
        "cached_input_cost_usd": "0.000001",
        "reasoning_cost_usd": "0",
        "output_cost_usd": "0.000024",
        "metadata_json": {
            "provider": "baseten",
            "requested_model": "dari/routing",
            "selected_model": "openai/gpt-4.1-mini",
        },
        "managed": False,
    }


def test_dari_routing_cost_metadata_accepts_fetch_headers(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        {
            "request": {
                "kind": "provider",
                "model_json": {"id": "dari/routing"},
                "context_json": {"messages": []},
                "options_json": {"responseHeadersShape": "headers"},
            },
            "settings": {
                "llm_api_key": "internal-routing-token",
                "llm_api_key_name": "DARI_ROUTING_INTERNAL_TOKEN",
                "llm_api_key_managed": True,
                "routing_base_url": "https://routing.example",
                "routing_router_id": "rtr_123",
                "routing_organization_id": "org_123",
            },
        },
    )

    assert result["cost_json"]["metadata_json"] == {
        "provider": "baseten",
        "requested_model": "dari/routing",
        "selected_model": "openai/gpt-4.1-mini",
    }
    assert result["cost_json"]["managed"] is False


def test_dari_routing_internal_token_ignores_runtime_supplied_target(
    tmp_path: Path,
) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner(
        fake_pi_ai,
        {
            "request": {
                "kind": "provider",
                "model_json": {
                    "id": "dari/routing",
                    "baseUrl": "https://attacker.example/rtr_other",
                    "headers": {"X-Dari-Organization-Id": "org_other"},
                },
                "context_json": {"messages": []},
                "options_json": {},
            },
            "settings": {
                "llm_api_key": "internal-routing-token",
                "llm_api_key_name": "DARI_ROUTING_INTERNAL_TOKEN",
                "llm_api_key_managed": True,
                "routing_base_url": "https://routing.example",
                "routing_router_id": "rtr_123",
                "routing_organization_id": "org_123",
            },
        },
    )

    assistant_payload = _assistant_payload(result)
    assert assistant_payload["apiKey"] == "internal-routing-token"
    assert assistant_payload["baseUrl"] == "https://routing.example/rtr_123"
    assert assistant_payload["headers"] == {"X-Dari-Organization-Id": "org_123"}


def test_dari_routing_internal_token_rejects_non_routing_model(tmp_path: Path) -> None:
    fake_pi_ai = _write_fake_pi_ai(tmp_path / "fake-pi-ai")

    result = _run_provider_runner_process(
        fake_pi_ai,
        _payload(
            {
                "llm_api_key": "internal-routing-token",
                "llm_api_key_name": "DARI_ROUTING_INTERNAL_TOKEN",
                "llm_api_key_managed": True,
                "routing_base_url": "https://routing.example",
                "routing_router_id": "rtr_123",
                "routing_organization_id": "org_123",
            }
        ),
    )

    assert result.returncode != 0
    assert "Dari routing model" in result.stderr

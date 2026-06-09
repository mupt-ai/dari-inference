from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agent_host.contracts import RuntimeLlmCallRequest
from agent_host.execution.llm import provider_executor as module
from agent_host.execution.llm.provider_executor import (
    LlmProviderExecutor,
    default_provider_runner_path,
    parse_provider_cost,
    provider_failure_from_assistant_message,
)


class _FakeProcess:
    def __init__(
        self,
        *,
        returncode: int,
        stdout: bytes = b"",
        stderr: bytes = b"",
    ) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.stdin_payloads: list[bytes] = []
        self.killed = False

    async def communicate(self, stdin: bytes | None = None):
        if stdin is not None:
            self.stdin_payloads.append(stdin)
        return self.stdout, self.stderr

    def kill(self) -> None:
        self.killed = True


class _FakeRuntimeEnvironmentResolver:
    def __init__(self, credential: object | None) -> None:
        self.credential = credential
        self.session_ids: list[str] = []

    async def resolve_llm_credential(self, session_id: str):
        self.session_ids.append(session_id)
        return self.credential


def _provider_request() -> RuntimeLlmCallRequest:
    return RuntimeLlmCallRequest(
        kind="provider",
        model_json={"id": "openai/gpt-5.5"},
        context_json={"messages": []},
        options_json={},
    )


def _cost_json() -> dict[str, object]:
    return {
        "provider": "openai",
        "model": "gpt-5.5",
        "input_tokens": 10,
        "cached_input_tokens": 3,
        "reasoning_tokens": 1,
        "output_tokens": 5,
        "total_cost_usd": "0.001",
        "started_at": "2026-05-17T00:00:00Z",
        "ended_at": "2026-05-17T00:00:01Z",
        "provider_request_id": "req_123",
        "input_cost_usd": "0.0004",
        "cached_input_cost_usd": "0.0001",
        "reasoning_cost_usd": "0.0002",
        "output_cost_usd": "0.0004",
        "metadata_json": {"cache": "hit"},
        "managed": False,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message_json", "expected_error"),
    [
        (
            {
                "role": "assistant",
                "content": [],
                "stopReason": "error",
                "errorMessage": "404 Item with id 'rs_123' not found.",
            },
            "404 Item with id 'rs_123' not found.",
        ),
        (
            {"role": "assistant", "content": []},
            "assistant message had empty content",
        ),
    ],
)
async def test_provider_executor_raises_for_unusable_assistant_message(
    monkeypatch,
    message_json: dict,
    expected_error: str,
) -> None:
    class FakeProcess:
        returncode = 0

        async def communicate(self, stdin: bytes):
            del stdin
            return (
                json.dumps(
                    {
                        "kind": "assistant_message",
                        "message_json": message_json,
                    }
                ).encode("utf-8"),
                b"",
            )

    async def fake_create_subprocess_exec(*args, **kwargs):
        del args, kwargs
        return FakeProcess()

    monkeypatch.setattr(
        "agent_host.execution.llm.provider_executor.asyncio.create_subprocess_exec",
        fake_create_subprocess_exec,
    )

    executor = LlmProviderExecutor(runner_path="runner.cjs", timeout_seconds=30)

    with pytest.raises(RuntimeError) as exc_info:
        await executor.run_provider_call(
            RuntimeLlmCallRequest(
                kind="provider",
                model_json={"id": "openai/gpt-5.5"},
                context_json={"messages": []},
                options_json={},
            ),
            session_id="sess_123",
        )

    assert str(exc_info.value) == (
        f"pi-ai provider runner returned unusable assistant message: {expected_error}"
    )


@pytest.mark.asyncio
async def test_provider_executor_returns_context_overflow_assistant_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message_json = {
        "role": "assistant",
        "content": [],
        "stopReason": "error",
        "errorMessage": "Your input exceeds the context window of this model.",
    }
    process = _FakeProcess(
        returncode=0,
        stdout=json.dumps(
            {
                "kind": "assistant_message",
                "message_json": message_json,
                "context_overflow": True,
            }
        ).encode("utf-8"),
    )

    async def fake_create_subprocess_exec(*args, **kwargs):
        del args, kwargs
        return process

    monkeypatch.setattr(
        "agent_host.execution.llm.provider_executor.asyncio.create_subprocess_exec",
        fake_create_subprocess_exec,
    )

    executor = LlmProviderExecutor(runner_path="runner.cjs", timeout_seconds=30)

    result = await executor.run_provider_call(
        RuntimeLlmCallRequest(
            kind="provider",
            model_json={"id": "openai/gpt-5.5"},
            context_json={"messages": []},
            options_json={},
        ),
        session_id="sess_123",
    )

    assert result.message_json == message_json
    assert result.context_overflow is True


@pytest.mark.asyncio
async def test_provider_executor_sends_payload_and_parses_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(
        returncode=0,
        stdout=json.dumps(
            {
                "kind": "assistant_message",
                "message_json": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "hello"}],
                },
                "result_json": {"ok": True},
                "cost_json": _cost_json(),
            }
        ).encode("utf-8"),
    )
    subprocess_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    async def fake_create_subprocess_exec(*args, **kwargs):
        subprocess_calls.append((args, kwargs))
        return process

    monkeypatch.setattr(
        module.asyncio,
        "create_subprocess_exec",
        fake_create_subprocess_exec,
    )
    resolver = _FakeRuntimeEnvironmentResolver(
        SimpleNamespace(name="OPENAI_API_KEY", value="sk-test", managed=False)
    )
    executor = LlmProviderExecutor(
        runner_path="runner.cjs",
        timeout_seconds=30,
        runtime_environment_resolver=resolver,  # type: ignore[arg-type]
        object_store_bucket="bucket",
        object_store_filesystem_root="/tmp/store",
        pi_ai_import="@mupt-ai/pi-ai",
    )

    result = await executor.run_provider_call(
        _provider_request(), session_id="sess_123"
    )

    assert resolver.session_ids == ["sess_123"]
    assert result.kind == "assistant_message"
    assert result.message_json == {
        "role": "assistant",
        "content": [{"type": "text", "text": "hello"}],
    }
    assert result.result_json == {"ok": True}
    assert result.cost_json is not None
    assert result.cost_json.provider == "openai"
    assert result.cost_json.managed is False
    payload = json.loads(process.stdin_payloads[0].decode("utf-8"))
    assert payload["settings"] == {
        "llm_api_key": "sk-test",
        "llm_api_key_name": "OPENAI_API_KEY",
        "llm_api_key_managed": False,
        "timeout_seconds": 30,
        "object_store_bucket": "bucket",
        "object_store_filesystem_root": "/tmp/store",
    }
    assert payload["request"]["kind"] == "provider"
    assert subprocess_calls[0][0][:2] == ("node", "runner.cjs")
    assert subprocess_calls[0][1]["env"]["DARI_PI_AI_IMPORT"] == "@mupt-ai/pi-ai"


@pytest.mark.asyncio
async def test_provider_executor_passes_expected_routing_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(
        returncode=0,
        stdout=json.dumps(
            {
                "kind": "assistant_message",
                "message_json": {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "hello"}],
                },
            }
        ).encode("utf-8"),
    )

    async def fake_create_subprocess_exec(*args, **kwargs):
        del args, kwargs
        return process

    monkeypatch.setattr(
        module.asyncio,
        "create_subprocess_exec",
        fake_create_subprocess_exec,
    )
    resolver = _FakeRuntimeEnvironmentResolver(
        SimpleNamespace(
            name="DARI_ROUTING_INTERNAL_TOKEN",
            value="routing-token",
            managed=True,
            routing_router_id="rtr_123",
            routing_organization_id="org_123",
        )
    )
    executor = LlmProviderExecutor(
        runner_path="runner.cjs",
        timeout_seconds=30,
        runtime_environment_resolver=resolver,  # type: ignore[arg-type]
        routing_base_url=" https://routing.example/ ",
    )

    await executor.run_provider_call(_provider_request(), session_id="sess_123")

    payload = json.loads(process.stdin_payloads[0].decode("utf-8"))
    assert payload["settings"] == {
        "llm_api_key": "routing-token",
        "llm_api_key_name": "DARI_ROUTING_INTERNAL_TOKEN",
        "llm_api_key_managed": True,
        "timeout_seconds": 30,
        "object_store_bucket": None,
        "object_store_filesystem_root": None,
        "routing_base_url": "https://routing.example",
        "routing_router_id": "rtr_123",
        "routing_organization_id": "org_123",
    }


@pytest.mark.asyncio
async def test_provider_executor_maps_runner_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run_with_process(process: _FakeProcess) -> None:
        async def fake_create_subprocess_exec(*args, **kwargs):
            del args, kwargs
            return process

        monkeypatch.setattr(
            module.asyncio,
            "create_subprocess_exec",
            fake_create_subprocess_exec,
        )
        executor = LlmProviderExecutor(runner_path="runner.cjs", timeout_seconds=30)
        await executor.run_provider_call(_provider_request(), session_id="sess_123")

    with pytest.raises(RuntimeError, match="runner failed: boom"):
        await run_with_process(_FakeProcess(returncode=1, stderr=b"boom"))

    with pytest.raises(RuntimeError, match="invalid JSON"):
        await run_with_process(_FakeProcess(returncode=0, stdout=b"not-json"))

    with pytest.raises(RuntimeError, match="response must be an object"):
        await run_with_process(_FakeProcess(returncode=0, stdout=b"[]"))


@pytest.mark.asyncio
async def test_provider_executor_times_out_and_kills_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(returncode=0, stderr=b"still running")

    async def fake_create_subprocess_exec(*args, **kwargs):
        del args, kwargs
        return process

    async def fake_wait_for(coro, *, timeout: int):
        del timeout
        coro.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(
        module.asyncio,
        "create_subprocess_exec",
        fake_create_subprocess_exec,
    )
    monkeypatch.setattr(module.asyncio, "wait_for", fake_wait_for)
    executor = LlmProviderExecutor(runner_path="runner.cjs", timeout_seconds=4)

    with pytest.raises(RuntimeError, match="timed out after 4s: still running"):
        await executor.run_provider_call(_provider_request(), session_id="sess_123")
    assert process.killed is True


@pytest.mark.asyncio
async def test_provider_executor_cancellation_kills_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    process = _FakeProcess(returncode=0)

    async def fake_create_subprocess_exec(*args, **kwargs):
        del args, kwargs
        return process

    async def fake_wait_for(coro, *, timeout: int):
        del timeout
        coro.close()
        raise asyncio.CancelledError

    monkeypatch.setattr(
        module.asyncio,
        "create_subprocess_exec",
        fake_create_subprocess_exec,
    )
    monkeypatch.setattr(module.asyncio, "wait_for", fake_wait_for)
    executor = LlmProviderExecutor(runner_path="runner.cjs", timeout_seconds=4)

    with pytest.raises(asyncio.CancelledError):
        await executor.run_provider_call(_provider_request(), session_id="sess_123")
    assert process.killed is True


def test_provider_failure_and_cost_helpers_cover_edge_cases() -> None:
    assert provider_failure_from_assistant_message(None) == (
        "provider call returned no assistant message"
    )
    assert (
        provider_failure_from_assistant_message(
            {"stopReason": "error", "content": [{"type": "text", "text": "ignored"}]}
        )
        == "assistant message had stopReason=error"
    )
    assert (
        provider_failure_from_assistant_message({"content": [{"type": "toolCall"}]})
        is None
    )
    assert (
        provider_failure_from_assistant_message(
            {"content": [{"type": "text", "text": " hello "}]}
        )
        is None
    )
    assert provider_failure_from_assistant_message({"content": ["bad"]}) == (
        "assistant message had empty content"
    )
    assert parse_provider_cost(None) is None
    with pytest.raises(RuntimeError, match="cost_json to be an object"):
        parse_provider_cost("bad")
    with pytest.raises(RuntimeError, match="Unsupported provider cost provider"):
        parse_provider_cost({**_cost_json(), "provider": "other"})

    parsed = parse_provider_cost(_cost_json())
    assert parsed is not None
    assert parsed.provider_request_id == "req_123"
    assert parsed.metadata_json == {"cache": "hit"}
    assert default_provider_runner_path().endswith(
        "services/worker/app/runtime_assets/llm_provider_runner.cjs"
    )

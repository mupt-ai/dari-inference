from __future__ import annotations

import json

import pytest

from agent_host.contracts import PiProviderCallRequest
from agent_host.execution.pi.provider_executor import PiAiProviderExecutor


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
        "agent_host.execution.pi.provider_executor.asyncio.create_subprocess_exec",
        fake_create_subprocess_exec,
    )

    executor = PiAiProviderExecutor(runner_path="runner.cjs", timeout_seconds=30)

    with pytest.raises(RuntimeError) as exc_info:
        await executor.run_provider_call(
            PiProviderCallRequest(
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

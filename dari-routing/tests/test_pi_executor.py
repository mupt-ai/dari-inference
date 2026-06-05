"""Tests for the Python pi-ai executor wrapper."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.core.model_registry import resolve_public_model
from app.core.pi_executor import (
    PiChatExecutor,
    PiExecutionRequest,
    ProviderExecutionError,
)
from app.schemas.routing import NormalizedMessage, NormalizedRoutingRequest


def test_stream_events_rejects_zero_exit_stream_without_terminal_event(
    tmp_path: Path,
) -> None:
    runner = tmp_path / "incomplete-stream.cjs"
    runner.write_text(
        """
let input = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
  input += chunk;
});
process.stdin.on("end", () => {
  JSON.parse(input);
  process.stdout.write(JSON.stringify({ event: { type: "start", partial: {} } }) + "\\n");
});
""",
        encoding="utf-8",
    )
    executor = PiChatExecutor(
        runner_path=str(runner),
        pi_ai_import="@mupt-ai/pi-ai",
        timeout_seconds=5,
    )
    request = PiExecutionRequest(
        request=NormalizedRoutingRequest(
            request_id="req_incomplete_stream",
            requested_model="openai/gpt-4.1-mini",
            messages=(NormalizedMessage(role="user", content="hello"),),
            response_mode="stream",
        ),
        selected_model=resolve_public_model("openai/gpt-4.1-mini"),
        provider_api_key="provider-key",
    )

    async def collect_events() -> list[dict[str, object]]:
        events: list[dict[str, object]] = []
        with pytest.raises(ProviderExecutionError) as exc_info:
            async for event in executor.stream_events(request):
                events.append(event)
        assert exc_info.value.code == "stream_interrupted"
        return events

    assert asyncio.run(collect_events()) == [{"type": "start", "partial": {}}]

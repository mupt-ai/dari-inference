from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from agent_host.contracts import (
    RuntimeLlmCost,
    RuntimeAdvanceRequest,
    RuntimeAdvanceState,
)
from app.activity_names import (
    RUNTIME_ADVANCE_ACTIVITY_NAME,
    RECORD_PROVIDER_COST_ACTIVITY_NAME,
    RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME,
)
from app.workflow.activities.client import SessionWorkflowActivityClient


@pytest.mark.asyncio
async def test_activity_client_records_webhook_failure_and_provider_cost() -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    async def execute_activity(name: str, **kwargs: object) -> None:
        calls.append((name, kwargs))

    cost = RuntimeLlmCost(
        provider="openrouter",
        model="openai/gpt-5.5",
        input_tokens=10,
        cached_input_tokens=2,
        reasoning_tokens=0,
        output_tokens=20,
        total_cost_usd="0.001",
        started_at=datetime.now(tz=UTC).isoformat(),
        ended_at=datetime.now(tz=UTC).isoformat(),
    )

    with patch(
        "app.workflow.activities.client.workflow.execute_activity",
        AsyncMock(side_effect=execute_activity),
    ):
        client = SessionWorkflowActivityClient()
        await client.record_webhook_delivery_failed(
            session_id="sess_123",
            message_id="msg_123",
            tool_call_id="tool_123",
            error="delivery failed",
        )
        await client.record_provider_cost(
            session_id="sess_123",
            message_id="msg_123",
            cost=cost,
        )

    assert calls[0][0] == RECORD_WEBHOOK_DELIVERY_FAILED_ACTIVITY_NAME
    assert calls[0][1]["args"] == [
        "sess_123",
        "msg_123",
        "tool_123",
        "delivery failed",
    ]
    assert calls[1][0] == RECORD_PROVIDER_COST_ACTIVITY_NAME
    assert calls[1][1]["args"] == ["sess_123", "msg_123", cost]


@pytest.mark.asyncio
async def test_activity_client_sets_runtime_advance_heartbeat_timeout() -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    async def execute_activity(name: str, *args: object, **kwargs: object) -> None:
        calls.append((name, {"positional_args": args, **kwargs}))

    request = RuntimeAdvanceRequest(
        state=RuntimeAdvanceState(
            session_id="sess_123", message_id="msg_123", attempt=1
        ),
        input_json={"type": "start"},
    )

    with patch(
        "app.workflow.activities.client.workflow.execute_activity",
        AsyncMock(side_effect=execute_activity),
    ):
        client = SessionWorkflowActivityClient()
        await client.runtime_advance(request)

    assert calls[0][0] == RUNTIME_ADVANCE_ACTIVITY_NAME
    assert calls[0][1]["heartbeat_timeout"] == timedelta(seconds=30)
    assert calls[0][1]["schedule_to_close_timeout"] == timedelta(minutes=15)
    assert calls[0][1]["start_to_close_timeout"] == timedelta(minutes=3)

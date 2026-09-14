from __future__ import annotations

from datetime import timedelta

import pytest
from agent_host.db import RoutingRequest
from routing_logs_test_support import (
    LogEnv,
    log_env as log_env,  # noqa: F401
    routing_log_payload,
)
from sqlalchemy import select


@pytest.mark.asyncio
async def test_ingest_marks_a_step_whose_model_differs_from_the_previous_one(
    log_env: LogEnv,
) -> None:
    base = routing_log_payload(
        organization_id=log_env.organization_id,
        router_id=log_env.router_id,
        api_key_id=log_env.api_key_id,
        attributed_user_id=log_env.user_id,
        source_protocol="openai_chat",
    )
    steps = [
        ("first", "openai/gpt-5.6-sol", 0),
        ("second", "anthropic/claude-fable-5", 1),
        ("third", "anthropic/claude-fable-5", 2),
        ("unresolved", None, 3),
        ("fifth", "openai/gpt-5.6-sol", 4),
    ]
    for name, model, seconds in steps:
        delta = timedelta(seconds=seconds)
        report = base.model_copy(
            update={
                "request_id": f"req-{name}",
                "selected_model": model,
                "received_at": base.received_at + delta,
                "completed_at": (
                    base.completed_at + delta if base.completed_at else None
                ),
            }
        )
        await log_env.service.record_request(log_env.session, report)
    # A different conversation starts its own chain.
    other = base.model_copy(
        update={
            "request_id": "req-other",
            "conversation_id": "c-other",
            "selected_model": "anthropic/claude-fable-5",
            "received_at": base.received_at + timedelta(seconds=5),
            "completed_at": (
                base.completed_at + timedelta(seconds=5) if base.completed_at else None
            ),
        }
    )
    await log_env.service.record_request(log_env.session, other)

    rows = (
        await log_env.session.execute(
            select(RoutingRequest.request_id, RoutingRequest.model_switched).order_by(
                RoutingRequest.received_at
            )
        )
    ).all()
    assert [(row.request_id, row.model_switched) for row in rows] == [
        ("req-first", False),
        ("req-second", True),
        ("req-third", False),
        ("req-unresolved", False),
        ("req-fifth", True),
        ("req-other", False),
    ]

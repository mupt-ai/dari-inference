from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agent_host.application import RoutingToolExchangeQuery

from routing_activity_test_support import (
    ActivityEnv,
    activity_env as activity_env,
    make_request,
)
from routing_tool_exchange_test_support import (
    make_result as _result,
    persist_exchange_rows as _persist,
    read_tool_exchanges as _read,
)


@pytest.mark.asyncio
async def test_orphan_results_inherit_filters_from_the_result_request(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 7, tzinfo=UTC)
    await _persist(
        activity_env,
        requests=[
            make_request(
                activity_env,
                suffix="orphan-filter",
                received_at=start,
                source_protocol="anthropic_messages",
                request_kind="tool_continuation",
                model="anthropic/claude-sonnet-4-6",
                provider="anthropic",
                status="provider_error",
                provider_key_source="byok",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
            )
        ],
        results=[
            _result(
                suffix="orphan-filter",
                request_suffix="orphan-filter",
                ordinal=0,
                call_id="call_orphan_filter",
                exchange_hash="8" * 64,
            )
        ],
    )
    query = RoutingToolExchangeQuery(states=("orphan_result",))
    shared = {
        "start": start - timedelta(seconds=1),
        "end": start + timedelta(minutes=1),
        "source_protocols": ("anthropic_messages",),
        "query": query,
    }

    for filters in (
        {"provider": "anthropic"},
        {"models": ("anthropic/claude-sonnet-4-6",)},
        {"status": "provider_error"},
        {"key_source": "byok"},
        {"user_ids": (activity_env.user_id,)},
        {"api_key_ids": (activity_env.assigned_key_id,)},
    ):
        page = await _read(activity_env, **shared, **filters)
        assert [item.tool_call_id for item in page.items] == ["call_orphan_filter"]

    for filters in (
        {"provider": "openai"},
        {"models": ("openai/gpt-5.6-sol",)},
        {"status": "completed"},
        {"key_source": "managed"},
        {"user_ids": (activity_env.other_user_id,)},
        {"api_key_ids": (activity_env.shared_key_id,)},
    ):
        page = await _read(activity_env, **shared, **filters)
        assert page.items == ()

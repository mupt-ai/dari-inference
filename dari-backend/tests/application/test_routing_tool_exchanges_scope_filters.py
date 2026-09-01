from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from routing_activity_test_support import (
    ActivityEnv,
    activity_env as activity_env,
    make_request,
)
from routing_tool_exchange_test_support import (
    make_call as _call,
    make_result as _result,
    persist_exchange_rows as _persist,
    read_tool_exchanges as _read,
)


@pytest.mark.asyncio
async def test_tool_exchanges_enforce_protocol_router_key_and_organization_scope(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 3, tzinfo=UTC)
    second_router = await activity_env.router_service.create_router(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        name="Second Activity Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_keys={"openai": "sk-openai"},
    )
    exchange_hash = "d" * 64
    foreign_call = make_request(
        activity_env,
        suffix="foreign-call",
        received_at=start,
        organization_id=activity_env.other_organization_id,
        source_protocol="openai_responses",
        api_key_id=None,
    )
    # Deliberately reuse the main organization's router ID so organization scope is
    # the only reason this malformed historical row cannot match.
    foreign_call.router_id = activity_env.router_id
    requests = [
        make_request(
            activity_env,
            suffix="scope-call",
            received_at=start,
            source_protocol="openai_responses",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="scope-good",
            received_at=start + timedelta(seconds=3),
            source_protocol="openai_responses",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="scope-protocol",
            received_at=start + timedelta(seconds=4),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="scope-key",
            received_at=start + timedelta(seconds=5),
            source_protocol="openai_responses",
            request_kind="tool_continuation",
            api_key_id=activity_env.shared_key_id,
        ),
        make_request(
            activity_env,
            suffix="scope-router",
            received_at=start + timedelta(seconds=6),
            router_id=second_router.id,
            source_protocol="openai_responses",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="null-key-call",
            received_at=start,
            source_protocol="anthropic_messages",
            api_key_id=None,
        ),
        make_request(
            activity_env,
            suffix="null-key-result",
            received_at=start + timedelta(seconds=3),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=None,
        ),
        foreign_call,
        make_request(
            activity_env,
            suffix="foreign-result-in-main",
            received_at=start + timedelta(seconds=7),
            source_protocol="openai_responses",
            request_kind="tool_continuation",
            api_key_id=None,
        ),
    ]
    calls = [
        _call(
            suffix="scope-call",
            request_suffix="scope-call",
            ordinal=0,
            call_id="call_scope",
            exchange_hash=exchange_hash,
        ),
        _call(
            suffix="null-key-call",
            request_suffix="null-key-call",
            ordinal=0,
            call_id="call_null_key",
            exchange_hash="e" * 64,
        ),
        _call(
            suffix="foreign-call",
            request_suffix="foreign-call",
            ordinal=0,
            call_id="call_foreign",
            exchange_hash="f" * 64,
        ),
    ]
    results = [
        _result(
            suffix=suffix,
            request_suffix=f"scope-{suffix}",
            ordinal=0,
            call_id="call_scope",
            exchange_hash=exchange_hash,
        )
        for suffix in ("good", "protocol", "key", "router")
    ]
    results.extend(
        [
            _result(
                suffix="null-key-result",
                request_suffix="null-key-result",
                ordinal=0,
                call_id="call_null_key",
                exchange_hash="e" * 64,
            ),
            _result(
                suffix="foreign-result-in-main",
                request_suffix="foreign-result-in-main",
                ordinal=0,
                call_id="call_foreign",
                exchange_hash="f" * 64,
            ),
        ]
    )
    await _persist(activity_env, requests=requests, calls=calls, results=results)

    page = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
    )
    assert {item.tool_call_id for item in page.items if item.state == "matched"} == {
        "call_scope",
        "call_null_key",
    }
    assert {
        item.result_request_id for item in page.items if item.state == "orphan_result"
    } == {
        "rr_scope-protocol",
        "rr_scope-key",
        "rr_scope-router",
        "rr_foreign-result-in-main",
    }
    assert "rr_foreign-call" not in {
        item.call_request_id for item in page.items if item.state != "orphan_result"
    }


@pytest.mark.asyncio
async def test_tool_exchange_filters_do_not_rematch_results_to_older_calls(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 4, tzinfo=UTC)
    exchange_hash = "1" * 64
    requests = [
        make_request(
            activity_env,
            suffix="filtered-old",
            received_at=start,
            model="openai/gpt-4.1-mini",
            provider="openai",
        ),
        make_request(
            activity_env,
            suffix="filtered-new",
            received_at=start + timedelta(seconds=2),
            model="anthropic/claude-sonnet-4-6",
            provider="anthropic",
        ),
        make_request(
            activity_env,
            suffix="filtered-result",
            received_at=start + timedelta(seconds=5),
            request_kind="tool_continuation",
        ),
    ]
    calls = [
        _call(
            suffix=suffix,
            request_suffix=f"filtered-{suffix}",
            ordinal=0,
            call_id="call_filtered",
            exchange_hash=exchange_hash,
        )
        for suffix in ("old", "new")
    ]
    results = [
        _result(
            suffix="filtered-result",
            request_suffix="filtered-result",
            ordinal=0,
            call_id="call_filtered",
            exchange_hash=exchange_hash,
        )
    ]
    await _persist(activity_env, requests=requests, calls=calls, results=results)

    old_model = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
        models=("openai/gpt-4.1-mini",),
    )
    assert [(item.state, item.call_request_id) for item in old_model.items] == [
        ("unmatched_call", "rr_filtered-old")
    ]

    new_model = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
        models=("anthropic/claude-sonnet-4-6",),
    )
    assert [(item.state, item.call_request_id) for item in new_model.items] == [
        ("matched", "rr_filtered-new")
    ]


@pytest.mark.asyncio
async def test_tool_exchange_filters_use_selected_call_dimensions(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 4, 1, tzinfo=UTC)
    exchange_hash = "9" * 64
    await _persist(
        activity_env,
        requests=[
            make_request(
                activity_env,
                suffix="dimension-call",
                received_at=start,
                source_protocol="anthropic_messages",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=activity_env.user_id,
                status="completed",
                model="anthropic/claude-sonnet-4-6",
                provider="anthropic",
                provider_key_source="byok",
            ),
            make_request(
                activity_env,
                suffix="dimension-result",
                received_at=start + timedelta(seconds=3),
                source_protocol="anthropic_messages",
                request_kind="tool_continuation",
                api_key_id=activity_env.assigned_key_id,
                attributed_user_id=None,
                status="provider_error",
                model="openai/gpt-4.1-mini",
                provider="openai",
                provider_key_source="managed",
            ),
        ],
        calls=[
            _call(
                suffix="dimension-call",
                request_suffix="dimension-call",
                ordinal=0,
                call_id="call_dimensions",
                exchange_hash=exchange_hash,
            )
        ],
        results=[
            _result(
                suffix="dimension-result",
                request_suffix="dimension-result",
                ordinal=0,
                call_id="call_dimensions",
                exchange_hash=exchange_hash,
            )
        ],
    )

    shared = {
        "start": start - timedelta(seconds=1),
        "end": start + timedelta(minutes=1),
        "source_protocols": ("anthropic_messages",),
    }
    for filters in (
        {"provider": "anthropic"},
        {"status": "completed"},
        {"key_source": "byok"},
        {"user_ids": (activity_env.user_id,)},
        {"api_key_ids": (activity_env.assigned_key_id,)},
    ):
        page = await _read(activity_env, **shared, **filters)
        assert [(item.state, item.tool_call_id) for item in page.items] == [
            ("matched", "call_dimensions")
        ]

    for filters in (
        {"provider": "openai"},
        {"status": "provider_error"},
        {"key_source": "managed"},
        {"user_ids": (activity_env.other_user_id,)},
        {"api_key_ids": (activity_env.shared_key_id,)},
    ):
        page = await _read(activity_env, **shared, **filters)
        assert page.items == ()

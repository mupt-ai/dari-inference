from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from agent_host.application import (
    SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    OrganizationAccessError,
    OrganizationPermissionError,
    RoutingActivityModelsFilters,
    RoutingToolExchangeQuery,
)
from agent_host.db import OrganizationMembership
from agent_host.domain import OrganizationRole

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
async def test_tool_exchanges_classify_parallel_chained_repeated_and_unknown_rows(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 1, tzinfo=UTC)
    exchange_hash = "a" * 64
    requests = [
        make_request(
            activity_env,
            suffix="parallel-calls",
            received_at=start,
            source_protocol="anthropic_messages",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="parallel-results-and-chain",
            received_at=start + timedelta(seconds=3),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="chain-result",
            received_at=start + timedelta(seconds=6),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
        make_request(
            activity_env,
            suffix="repeated-result",
            received_at=start + timedelta(seconds=7),
            source_protocol="anthropic_messages",
            request_kind="tool_continuation",
            api_key_id=activity_env.assigned_key_id,
        ),
    ]
    calls = [
        _call(
            suffix="parallel-a",
            request_suffix="parallel-calls",
            ordinal=0,
            call_id="call_a",
            exchange_hash=exchange_hash,
        ),
        _call(
            suffix="parallel-b",
            request_suffix="parallel-calls",
            ordinal=1,
            call_id="call_b",
            exchange_hash=exchange_hash,
            capability_id="write_file",
        ),
        _call(
            suffix="missing-evidence",
            request_suffix="parallel-calls",
            ordinal=2,
            call_id=None,
            exchange_hash=None,
            capability_id="legacy_tool",
        ),
        _call(
            suffix="missing-hash",
            request_suffix="parallel-calls",
            ordinal=3,
            call_id="call_missing_hash",
            exchange_hash=None,
            capability_id="legacy_named_tool",
        ),
        _call(
            suffix="chain-c",
            request_suffix="parallel-results-and-chain",
            ordinal=0,
            call_id="call_c",
            exchange_hash="b" * 64,
            capability_id="shell",
        ),
    ]
    results = [
        _result(
            suffix="parallel-a",
            request_suffix="parallel-results-and-chain",
            ordinal=0,
            call_id="call_a",
            exchange_hash=exchange_hash,
        ),
        _result(
            suffix="parallel-b",
            request_suffix="parallel-results-and-chain",
            ordinal=1,
            call_id="call_b",
            exchange_hash=exchange_hash,
        ),
        _result(
            suffix="unknown",
            request_suffix="parallel-results-and-chain",
            ordinal=2,
            call_id="call_unknown",
            exchange_hash=exchange_hash,
        ),
        _result(
            suffix="missing-hash",
            request_suffix="parallel-results-and-chain",
            ordinal=3,
            call_id="call_missing_hash",
            exchange_hash=None,
        ),
        _result(
            suffix="chain-c",
            request_suffix="chain-result",
            ordinal=0,
            call_id="call_c",
            exchange_hash="b" * 64,
        ),
        _result(
            suffix="repeated-a",
            request_suffix="repeated-result",
            ordinal=0,
            call_id="call_a",
            exchange_hash=exchange_hash,
        ),
    ]
    await _persist(activity_env, requests=requests, calls=calls, results=results)

    page = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
    )

    assert page.total_items == 8
    assert [item.state for item in page.items].count("matched") == 4
    assert [item.tool_call_id for item in page.items if item.state == "matched"].count(
        "call_a"
    ) == 2
    unmatched = [item for item in page.items if item.state == "unmatched_call"]
    assert {(item.tool_call_id, item.observed_name) for item in unmatched} == {
        (None, "legacy_tool"),
        ("call_missing_hash", "legacy_named_tool"),
    }
    orphan = [item for item in page.items if item.state == "orphan_result"]
    assert {item.tool_call_id for item in orphan} == {
        "call_unknown",
        "call_missing_hash",
    }
    call_a_latencies = {
        item.observed_latency_ms
        for item in page.items
        if item.state == "matched" and item.tool_call_id == "call_a"
    }
    assert call_a_latencies == {2000, 6000}
    chain = next(item for item in page.items if item.tool_call_id == "call_c")
    assert chain.observed_latency_ms == 2000


@pytest.mark.asyncio
async def test_tool_exchanges_choose_latest_eligible_call_independent_of_arrival_order(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 2, tzinfo=UTC)
    exchange_hash = "c" * 64
    result_request = make_request(
        activity_env,
        suffix="duplicate-result",
        received_at=start + timedelta(seconds=10),
        request_kind="tool_continuation",
        api_key_id=None,
        status="provider_error",
    )
    await _persist(
        activity_env,
        requests=[result_request],
        results=[
            _result(
                suffix="duplicate-result",
                request_suffix="duplicate-result",
                ordinal=0,
                call_id="call_reused",
                exchange_hash=exchange_hash,
            )
        ],
    )
    call_requests = [
        make_request(
            activity_env,
            suffix="duplicate-late",
            received_at=start + timedelta(seconds=12),
            api_key_id=None,
        ),
        make_request(
            activity_env,
            suffix="duplicate-new",
            received_at=start + timedelta(seconds=5),
            api_key_id=None,
        ),
        make_request(
            activity_env,
            suffix="duplicate-new-z",
            received_at=start + timedelta(seconds=5),
            api_key_id=None,
        ),
        make_request(
            activity_env,
            suffix="duplicate-old",
            received_at=start,
            api_key_id=None,
        ),
    ]
    await _persist(
        activity_env,
        requests=call_requests,
        calls=[
            _call(
                suffix=suffix,
                request_suffix=f"duplicate-{suffix}",
                ordinal=0,
                call_id="call_reused",
                exchange_hash=exchange_hash,
            )
            for suffix in ("late", "new", "new-z", "old")
        ],
    )

    page = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
    )
    matched = next(item for item in page.items if item.state == "matched")
    assert matched.call_request_id == "rr_duplicate-new-z"
    assert {
        item.call_request_id for item in page.items if item.state == "unmatched_call"
    } == {"rr_duplicate-old", "rr_duplicate-new", "rr_duplicate-late"}
    assert all(item.state != "orphan_result" for item in page.items)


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
        enabled_models=["openai/gpt-4.1-mini"],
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
    assert "rr_foreign-call" not in {item.call_request_id for item in page.items}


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


@pytest.mark.asyncio
async def test_tool_exchange_windows_match_prior_calls_and_suppress_zdr_rows(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 5, tzinfo=UTC)
    end = start + timedelta(seconds=10)
    requests = [
        make_request(
            activity_env,
            suffix="prior-call",
            received_at=start - timedelta(seconds=10),
        ),
        make_request(
            activity_env,
            suffix="prior-result",
            received_at=start,
            request_kind="tool_continuation",
        ),
        make_request(
            activity_env,
            suffix="result-after-window-call",
            received_at=start + timedelta(seconds=4),
        ),
        make_request(
            activity_env,
            suffix="result-after-window-result",
            received_at=end,
            request_kind="tool_continuation",
        ),
        make_request(
            activity_env,
            suffix="end-boundary-call",
            received_at=end,
        ),
        make_request(
            activity_env,
            suffix="zdr-call",
            received_at=start + timedelta(seconds=1),
            zdr=True,
        ),
        make_request(
            activity_env,
            suffix="zdr-result",
            received_at=start + timedelta(seconds=3),
            request_kind="tool_continuation",
            zdr=True,
        ),
        make_request(
            activity_env,
            suffix="retained-call-zdr-result",
            received_at=start + timedelta(seconds=2),
        ),
        make_request(
            activity_env,
            suffix="mixed-zdr-result",
            received_at=start + timedelta(seconds=5),
            request_kind="tool_continuation",
            zdr=True,
        ),
        make_request(
            activity_env,
            suffix="zdr-call-retained-result",
            received_at=start + timedelta(seconds=2),
            zdr=True,
        ),
        make_request(
            activity_env,
            suffix="mixed-retained-result",
            received_at=start + timedelta(seconds=5),
            request_kind="tool_continuation",
        ),
        make_request(
            activity_env,
            suffix="incomplete-call",
            received_at=start + timedelta(seconds=6),
        ),
        make_request(
            activity_env,
            suffix="incomplete-result",
            received_at=start + timedelta(seconds=8),
            request_kind="tool_continuation",
        ),
    ]
    calls = [
        _call(
            suffix=suffix,
            request_suffix=suffix,
            ordinal=0,
            call_id=f"call_{suffix}",
            exchange_hash=hash_value * 64,
        )
        for suffix, hash_value in (
            ("prior-call", "2"),
            ("result-after-window-call", "3"),
            ("end-boundary-call", "4"),
            ("zdr-call", "5"),
            ("retained-call-zdr-result", "6"),
            ("zdr-call-retained-result", "7"),
            ("incomplete-call", "8"),
        )
    ]
    results = [
        _result(
            suffix="prior-result",
            request_suffix="prior-result",
            ordinal=0,
            call_id="call_prior-call",
            exchange_hash="2" * 64,
        ),
        _result(
            suffix="result-after-window-result",
            request_suffix="result-after-window-result",
            ordinal=0,
            call_id="call_result-after-window-call",
            exchange_hash="3" * 64,
        ),
        _result(
            suffix="zdr-result",
            request_suffix="zdr-result",
            ordinal=0,
            call_id="call_zdr-call",
            exchange_hash="5" * 64,
        ),
        _result(
            suffix="mixed-zdr-result",
            request_suffix="mixed-zdr-result",
            ordinal=0,
            call_id="call_retained-call-zdr-result",
            exchange_hash="6" * 64,
        ),
        _result(
            suffix="mixed-retained-result",
            request_suffix="mixed-retained-result",
            ordinal=0,
            call_id="call_zdr-call-retained-result",
            exchange_hash="7" * 64,
        ),
        _result(
            suffix="incomplete-result",
            request_suffix="incomplete-result",
            ordinal=0,
            call_id="call_incomplete-call",
            exchange_hash="8" * 64,
        ),
    ]
    incomplete_call = next(
        request for request in requests if request.id == "rr_incomplete-call"
    )
    incomplete_call.completed_at = None
    await _persist(activity_env, requests=requests, calls=calls, results=results)

    page = await _read(activity_env, start=start, end=end)
    assert {(item.state, item.tool_call_id) for item in page.items} == {
        ("matched", "call_prior-call"),
        ("unmatched_call", "call_result-after-window-call"),
        ("unmatched_call", "call_retained-call-zdr-result"),
        ("unmatched_call", "call_incomplete-call"),
        ("orphan_result", "call_zdr-call-retained-result"),
        ("orphan_result", "call_incomplete-call"),
    }


@pytest.mark.asyncio
async def test_tool_exchange_pagination_state_filtering_and_authorization(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 6, tzinfo=UTC)
    requests = [
        make_request(
            activity_env,
            suffix=f"page-{index}",
            received_at=start + timedelta(seconds=index),
        )
        for index in range(3)
    ]
    calls = [
        _call(
            suffix=f"page-{index}",
            request_suffix=f"page-{index}",
            ordinal=0,
            call_id=f"call_page_{index}",
            exchange_hash=str(index) * 64,
        )
        for index in range(3)
    ]
    await _persist(activity_env, requests=requests, calls=calls)

    first = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
        query=RoutingToolExchangeQuery(states=("unmatched_call",), limit=2),
    )
    assert first.total_items == 3
    assert [item.tool_call_id for item in first.items] == [
        "call_page_2",
        "call_page_1",
    ]
    assert first.next_offset == 2
    second = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
        query=RoutingToolExchangeQuery(
            states=("unmatched_call",),
            limit=2,
            offset=2,
        ),
    )
    assert [item.tool_call_id for item in second.items] == ["call_page_0"]
    assert second.next_offset is None

    filters = RoutingActivityModelsFilters(
        start=start,
        end=start + timedelta(minutes=1),
        source_protocols=SUPPORTED_ACTIVITY_SOURCE_PROTOCOLS,
    )
    with pytest.raises(OrganizationAccessError):
        await activity_env.service.tool_exchanges(
            activity_env.session,
            activity_env.organization_id,
            user_id="usr_not_a_member",
            filters=filters,
            query=RoutingToolExchangeQuery(),
        )
    membership = (
        await activity_env.session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == activity_env.organization_id,
                OrganizationMembership.user_id == activity_env.user_id,
            )
        )
    ).scalar_one()
    membership.role = OrganizationRole.MEMBER
    await activity_env.session.commit()
    with pytest.raises(OrganizationPermissionError):
        await activity_env.service.tool_exchanges(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=filters,
            query=RoutingToolExchangeQuery(),
        )

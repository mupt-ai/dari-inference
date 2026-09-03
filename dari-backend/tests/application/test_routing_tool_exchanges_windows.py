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
    beyond_end = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
        query=RoutingToolExchangeQuery(
            states=("unmatched_call",),
            limit=2,
            offset=4,
        ),
    )
    assert beyond_end.total_items == 3
    assert beyond_end.items == ()
    assert beyond_end.next_offset is None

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


@pytest.mark.asyncio
async def test_tool_exchange_pagination_is_stable_across_equal_timestamps(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 6, 1, tzinfo=UTC)
    call_ids = ("call_same_b", "call_same_a", "call_same_c")
    await _persist(
        activity_env,
        requests=[
            make_request(
                activity_env,
                suffix=f"same-{index}",
                received_at=start,
            )
            for index in range(3)
        ],
        calls=[
            _call(
                suffix=f"same-{index}",
                request_suffix=f"same-{index}",
                ordinal=0,
                call_id=call_id,
                exchange_hash=str(index) * 64,
            )
            for index, call_id in enumerate(call_ids)
        ],
    )

    first = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(seconds=1),
        query=RoutingToolExchangeQuery(states=("unmatched_call",), limit=2),
    )
    second = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(seconds=1),
        query=RoutingToolExchangeQuery(
            states=("unmatched_call",),
            limit=2,
            offset=2,
        ),
    )

    assert [item.tool_call_id for item in first.items] == [
        "call_same_a",
        "call_same_b",
    ]
    assert [item.tool_call_id for item in second.items] == ["call_same_c"]


@pytest.mark.asyncio
async def test_tool_exchange_capability_scope_skips_totals_and_other_tools(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 6, 2, tzinfo=UTC)
    await _persist(
        activity_env,
        requests=[
            make_request(
                activity_env,
                suffix=f"tool-{index}",
                received_at=start + timedelta(seconds=index),
            )
            for index in range(2)
        ],
        calls=[
            _call(
                suffix="tool-read",
                request_suffix="tool-0",
                ordinal=0,
                call_id="call_read",
                exchange_hash="a" * 64,
                capability_id="read_file",
            ),
            _call(
                suffix="tool-bash",
                request_suffix="tool-1",
                ordinal=0,
                call_id="call_bash",
                exchange_hash="b" * 64,
                capability_id="bash",
            ),
        ],
    )

    page = await _read(
        activity_env,
        start=start - timedelta(seconds=1),
        end=start + timedelta(minutes=1),
        query=RoutingToolExchangeQuery(
            states=("unmatched_call",),
            capability_id="read_file",
            include_total=False,
            limit=20,
        ),
    )

    assert page.total_items is None
    assert [item.tool_call_id for item in page.items] == ["call_read"]


@pytest.mark.asyncio
async def test_tool_exchange_request_scope_correlates_across_page_boundaries(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 8, 6, 3, tzinfo=UTC)
    await _persist(
        activity_env,
        requests=[
            make_request(activity_env, suffix="scoped-call", received_at=start),
            make_request(
                activity_env,
                suffix="scoped-result",
                received_at=start + timedelta(hours=2),
                request_kind="tool_continuation",
            ),
        ],
        calls=[
            _call(
                suffix="scoped-call",
                request_suffix="scoped-call",
                ordinal=0,
                call_id="call_scoped",
                exchange_hash="c" * 64,
            )
        ],
        results=[
            _result(
                suffix="scoped-result",
                request_suffix="scoped-result",
                ordinal=0,
                call_id="call_scoped",
                exchange_hash="c" * 64,
            )
        ],
    )

    call_page = await _read(
        activity_env,
        start=start,
        end=start + timedelta(seconds=1),
        query=RoutingToolExchangeQuery(
            request_ids=("rr_scoped-call",),
            include_total=False,
        ),
    )
    result_page = await _read(
        activity_env,
        start=start,
        end=start + timedelta(seconds=1),
        query=RoutingToolExchangeQuery(
            request_ids=("rr_scoped-result",),
            include_total=False,
        ),
    )

    assert [(item.state, item.tool_call_id) for item in call_page.items] == [
        ("matched", "call_scoped")
    ]
    assert [(item.state, item.tool_call_id) for item in result_page.items] == [
        ("matched", "call_scoped")
    ]

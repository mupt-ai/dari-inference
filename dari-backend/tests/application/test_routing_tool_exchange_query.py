from __future__ import annotations

import pytest

from agent_host.application import RoutingToolExchangeQuery
from agent_host.application.routing_activity.tool_exchanges import (
    validated_tool_exchange_query,
)


def test_tool_exchange_query_deduplicates_states_in_caller_order() -> None:
    query = validated_tool_exchange_query(
        RoutingToolExchangeQuery(
            states=("orphan_result", "matched", "orphan_result"),
            limit=25,
            offset=10,
        )
    )

    assert query == RoutingToolExchangeQuery(
        states=("orphan_result", "matched"),
        limit=25,
        offset=10,
    )


@pytest.mark.parametrize(
    ("query", "message"),
    (
        (RoutingToolExchangeQuery(states=()), "Select at least one"),
        (
            RoutingToolExchangeQuery(states=("executed",)),  # type: ignore[arg-type]
            "Unsupported tool exchange state: executed",
        ),
        (RoutingToolExchangeQuery(limit=0), "page limit must be between"),
        (RoutingToolExchangeQuery(limit=201), "page limit must be between"),
        (RoutingToolExchangeQuery(offset=-1), "offset must be non-negative"),
        (
            RoutingToolExchangeQuery(
                capability_id="read_file",
                states=("orphan_result",),
            ),
            "cannot include orphan results",
        ),
        (
            RoutingToolExchangeQuery(request_ids=tuple(f"rr_{i}" for i in range(101))),
            "at most 100 routing request IDs",
        ),
    ),
)
def test_tool_exchange_query_rejects_invalid_values(
    query: RoutingToolExchangeQuery,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        validated_tool_exchange_query(query)

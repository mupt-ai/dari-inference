from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

import pytest

from agent_host.contracts import RoutingRequestIngestPayload
from agent_host.contracts.routing_observability_api import (
    sanitize_routing_request_metadata,
)


def metadata() -> dict[str, object]:
    return {
        "schema_version": 1,
        "item_counts": {
            "total": 4,
            "message": 1,
            "reasoning": 1,
            "tool_call": 1,
            "tool_result": 1,
            "hosted_tool_call": 0,
            "hosted_tool_result": 0,
        },
        "message_role_counts": {
            "system": 0,
            "developer": 0,
            "user": 1,
            "assistant": 0,
        },
        "tool_call_counts": {"function": 1, "custom": 0, "hosted": 0},
        "declared_tool_counts": {
            "total": 1,
            "function": 1,
            "custom": 0,
            "hosted": 0,
        },
        "item_content_modality_counts": {"text": 2, "image": 0},
        "continuation_state_counts": {
            "total": 1,
            "openai_reasoning": 1,
            "anthropic_thinking": 0,
            "anthropic_redacted_thinking": 0,
            "google_thought_signatures": 0,
        },
        "instructions_present": True,
        "reasoning_history_present": True,
        "prompt_cache_key_present": True,
        "user_present": False,
        "controls": {
            "reasoning_effort": "medium",
            "reasoning_enabled": True,
            "response_format": "json_schema",
            "tool_choice": "function",
            "parallel_tool_calls": False,
        },
    }


def ingest_payload(request_metadata: object) -> dict[str, object]:
    return {
        "request_id": "request_1",
        "organization_id": "org_1",
        "router_id": "router_1",
        "api_key_id": None,
        "attributed_user_id": None,
        "received_at": datetime.now(tz=UTC),
        "stream": False,
        "zdr": False,
        "status": "completed",
        "message_count": 1,
        "has_tools": True,
        "request_metadata": request_metadata,
    }


def test_retains_allowlisted_agent_headers_even_under_zdr() -> None:
    value = metadata()
    value["agent_context"] = {
        "requestClass": "workflow",
        "agentId": "agent-a",
        "parentAgentId": "parent",
        "agentType": "Explore",
    }
    payload = ingest_payload(value)
    payload["zdr"] = True
    assert RoutingRequestIngestPayload.model_validate(payload).request_metadata == value
    value["agent_context"] = {"requestClass": "workflow", "authorization": "secret"}
    assert sanitize_routing_request_metadata(value) is None


def test_keeps_the_name_of_the_plan_that_served_the_request() -> None:
    value = metadata()
    value["subscription_account"] = "me@example.com"
    assert sanitize_routing_request_metadata(value) == value


def test_accepts_only_the_fixed_content_free_schema() -> None:
    value = metadata()

    assert sanitize_routing_request_metadata(value) == value
    assert (
        RoutingRequestIngestPayload.model_validate(
            ingest_payload(value)
        ).request_metadata
        == value
    )


@pytest.mark.parametrize(
    "malformed",
    [
        "metadata",
        ["not", "an", "object"],
        7,
        {"prompt": "customer secret"},
        {"schema_version": 1},
    ],
)
def test_discards_malformed_metadata(malformed: object) -> None:
    assert sanitize_routing_request_metadata(malformed) is None
    assert (
        RoutingRequestIngestPayload.model_validate(
            ingest_payload(malformed)
        ).request_metadata
        is None
    )


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("item_counts", "message"), -1),
        (("item_counts", "message"), 2_147_483_648),
        (("item_counts", "total"), 5),
        (("message_role_counts", "user"), 0),
        (("tool_call_counts", "function"), 0),
        (("declared_tool_counts", "total"), 2),
        (("continuation_state_counts", "total"), 2),
        (("item_counts", "reasoning"), 0),
        (("message_role_counts", "user"), "1"),
        (("controls", "reasoning_effort"), "extreme"),
        (("controls", "prompt"), "customer secret"),
    ],
)
def test_discards_invalid_nested_values(
    path: tuple[str, str],
    value: object,
) -> None:
    candidate = deepcopy(metadata())
    nested = candidate[path[0]]
    assert isinstance(nested, dict)
    nested[path[1]] = value

    assert sanitize_routing_request_metadata(candidate) is None


def test_discards_inconsistent_reasoning_presence() -> None:
    candidate = metadata()
    candidate["reasoning_history_present"] = False

    assert sanitize_routing_request_metadata(candidate) is None


def test_discards_missing_instruction_presence_for_instruction_messages() -> None:
    candidate = metadata()
    role_counts = candidate["message_role_counts"]
    item_counts = candidate["item_counts"]
    assert isinstance(role_counts, dict)
    assert isinstance(item_counts, dict)
    role_counts["system"] = 1
    role_counts["user"] = 0
    candidate["instructions_present"] = False

    assert sanitize_routing_request_metadata(candidate) is None


def test_hosted_tool_results_do_not_inflate_hosted_call_counts() -> None:
    candidate = metadata()
    item_counts = candidate["item_counts"]
    tool_call_counts = candidate["tool_call_counts"]
    assert isinstance(item_counts, dict)
    assert isinstance(tool_call_counts, dict)
    item_counts.update(
        tool_call=0,
        tool_result=0,
        hosted_tool_call=1,
        hosted_tool_result=1,
    )
    tool_call_counts.update(function=0, hosted=1)

    assert sanitize_routing_request_metadata(candidate) == candidate


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("message_count", 2),
        ("has_tools", False),
    ],
)
def test_discards_metadata_that_conflicts_with_top_level_projections(
    field: str,
    value: object,
) -> None:
    payload = ingest_payload(metadata())
    payload[field] = value

    assert RoutingRequestIngestPayload.model_validate(payload).request_metadata is None

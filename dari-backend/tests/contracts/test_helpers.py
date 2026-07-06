from __future__ import annotations

from decimal import Decimal

import pytest

from agent_host.contracts.external_custom_tools import (
    external_tool_by_name,
    external_tool_error_result,
    normalize_external_tool_result,
    render_external_tool_result,
    validate_external_tool_arguments,
)
from agent_host.contracts.helpers.decimals import as_decimal, optional_decimal
from agent_host.contracts.helpers.event_payloads import _truncate_event_value
from agent_host.contracts.helpers.numbers import (
    normalize_nonnegative_float,
    normalize_optional_nonnegative_float,
    normalize_optional_positive_int,
)
from agent_host.contracts.helpers.payload_fields import (
    optional_bool,
    optional_dict,
    optional_string,
    require_dict,
    require_int,
    require_string,
)
from agent_host.contracts.helpers.strings import (
    normalize_optional_string,
    normalize_required_string,
)
from agent_host.contracts.temporal import RuntimeExternalCustomTool, RuntimeTurnPrepared


def test_event_payload_truncation_leaves_scalar_values_unchanged() -> None:
    assert _truncate_event_value(42) == 42


def test_payload_field_helpers_accept_valid_values() -> None:
    payload = {
        "name": "agent",
        "empty": "",
        "count": 3,
        "enabled": False,
        "metadata": {"a": 1},
    }

    assert require_string(payload, "name") == "agent"
    assert require_string(payload, "empty", allow_empty=True) == ""
    assert optional_string(payload, "missing") is None
    assert optional_string(payload, "empty") == ""
    assert require_int(payload, "count") == 3
    assert optional_bool(payload, "enabled") is False
    assert optional_bool(payload, "missing", default=True) is True
    assert require_dict(payload, "metadata") == {"a": 1}
    assert optional_dict(None) is None
    assert optional_dict({"ok": True}) == {"ok": True}


@pytest.mark.parametrize(
    ("func", "args", "match"),
    [
        (require_string, ({}, "name"), "non-empty string"),
        (require_string, ({"name": ""}, "name"), "non-empty string"),
        (optional_string, ({"name": 1}, "name"), "optional non-empty string"),
        (optional_string, ({"name": ""}, "name"), "optional non-empty string"),
        (require_int, ({"count": True}, "count"), "integer"),
        (optional_bool, ({"enabled": "true"}, "enabled"), "optional boolean"),
        (require_dict, ({"metadata": []}, "metadata"), "object"),
        (optional_dict, ([],), "optional object"),
    ],
)
def test_payload_field_helpers_reject_invalid_values(
    func: object,
    args: tuple[object, ...],
    match: str,
) -> None:
    kwargs = {"allow_empty": False} if func is optional_string else {}
    with pytest.raises(RuntimeError, match=match):
        func(*args, **kwargs)


def test_string_normalization_helpers_trim_and_validate_values() -> None:
    assert (
        normalize_required_string("  router  ", label="Name", max_chars=10) == "router"
    )
    assert normalize_optional_string(None, label="Description", max_chars=10) is None
    assert normalize_optional_string("   ", label="Description", max_chars=10) is None
    assert (
        normalize_optional_string("  notes  ", label="Description", max_chars=10)
        == "notes"
    )

    with pytest.raises(ValueError, match="Name must be a string"):
        normalize_required_string(1, label="Name", max_chars=10)
    with pytest.raises(ValueError, match="Name must be non-empty"):
        normalize_required_string(" ", label="Name", max_chars=10)
    with pytest.raises(ValueError, match="Name must be at most 3 characters"):
        normalize_required_string("abcd", label="Name", max_chars=3)
    with pytest.raises(ValueError, match="Description must be a string"):
        normalize_optional_string(1, label="Description", max_chars=10)


def test_number_normalization_helpers_validate_values() -> None:
    assert normalize_nonnegative_float(1, label="Cost") == 1.0
    assert normalize_nonnegative_float(1.25, label="Cost") == 1.25
    assert normalize_optional_nonnegative_float(None, label="Cost") is None
    assert normalize_optional_nonnegative_float(0, label="Cost") == 0.0
    assert normalize_optional_positive_int(None, label="Context window") is None
    assert normalize_optional_positive_int(1, label="Context window") == 1

    for value in (True, "1", -1, float("inf"), float("nan")):
        with pytest.raises(ValueError, match="Cost must be a non-negative number"):
            normalize_nonnegative_float(value, label="Cost")

    for value in (False, "1", 0, -1, 1.5):
        with pytest.raises(
            ValueError, match="Context window must be a positive integer"
        ):
            normalize_optional_positive_int(value, label="Context window")


def test_decimal_helpers_coerce_and_default_values() -> None:
    default = Decimal("1.25")

    assert as_decimal(None, default=default) == default
    assert as_decimal(Decimal("2.5")) == Decimal("2.5")
    assert as_decimal("3.75") == Decimal("3.75")
    assert optional_decimal(None) is None
    assert optional_decimal(False) is None
    assert optional_decimal("4.5") == Decimal("4.5")
    assert optional_decimal("not-a-decimal") is None

    with pytest.raises(ValueError, match="without a default"):
        as_decimal(None)


def test_external_custom_tool_helpers_render_results() -> None:
    tool = RuntimeExternalCustomTool(
        name="search",
        description="Search",
        input_schema_json={"type": "object"},
    )
    prepared = RuntimeTurnPrepared(
        session_id="sess_123",
        message_id="msg_123",
        attempt=1,
        harness_kind="pi",
        harness_protocol="dari-runtime-v1",
        message_parts=[],
        version_runtime_metadata_json=None,
        external_custom_tools=(tool,),
    )

    assert external_tool_by_name(prepared, "search") == tool
    assert external_tool_by_name(prepared, "missing") is None
    assert validate_external_tool_arguments({"type": "string"}, 1) == (
        "arguments must be a string"
    )
    assert external_tool_error_result("failed") == {
        "content": [{"type": "text", "text": "failed"}],
        "details": {"message": "failed"},
    }
    assert normalize_external_tool_result({"b": 2, "a": 1}) == {
        "content": [{"type": "text", "text": '{"a":1,"b":2}'}],
        "details": {"b": 2, "a": 1},
    }
    assert render_external_tool_result("plain") == "plain"

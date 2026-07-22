from __future__ import annotations

from decimal import Decimal

import pytest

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
    clip_optional_display_string,
    normalize_optional_string,
    normalize_required_string,
)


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


def test_display_string_clipping_removes_unsafe_controls_and_truncates() -> None:
    assert (
        clip_optional_display_string(
            "  Review\nRouting\u202e Cache  ",
            max_chars=80,
        )
        == "Review Routing Cache"
    )
    assert clip_optional_display_string("\n\t", max_chars=80) is None
    assert clip_optional_display_string("abcdefgh", max_chars=5) == "abcd…"
    with pytest.raises(ValueError, match="max_chars must be at least 1"):
        clip_optional_display_string("title", max_chars=0)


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

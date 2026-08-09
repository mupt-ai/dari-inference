from __future__ import annotations

import pytest

from agent_host.contracts.environment_variables import (
    normalize_environment_variable_name,
)
from agent_host.contracts.helpers.datetimes import parse_datetime
from agent_host.contracts.helpers.diagnostic_fields import (
    coerce_environment_variable_name_field,
    coerce_optional_bool,
    coerce_optional_string,
    optional_positive_int_field,
)
from agent_host.contracts.helpers.json_payloads import truncate_utf8
from agent_host.contracts.helpers.paths import normalize_non_empty_path_part


def test_environment_variable_name_normalization_branches() -> None:
    kwargs = {"non_string_error": "bad", "invalid_error": "invalid"}
    assert normalize_environment_variable_name(" API_KEY ", **kwargs) == "API_KEY"
    with pytest.raises(ValueError, match="bad"):
        normalize_environment_variable_name(None, **kwargs)
    with pytest.raises(ValueError, match="empty"):
        normalize_environment_variable_name(" ", empty_error="empty", **kwargs)
    with pytest.raises(ValueError, match="invalid"):
        normalize_environment_variable_name("1_BAD", **kwargs)


def test_small_helper_edge_branches() -> None:
    issues: list[str] = []
    assert optional_positive_int_field("count", None, issues) is None
    assert optional_positive_int_field("count", 0, issues) is None
    assert coerce_environment_variable_name_field(" API_KEY ", "secret", issues) == (
        "API_KEY"
    )
    assert coerce_environment_variable_name_field("1_BAD", "secret", issues) == ""
    assert coerce_optional_string(123) is None
    assert coerce_optional_string(" value ", strip=True) == "value"
    assert coerce_optional_bool("true") is None
    assert issues

    assert parse_datetime(None) is None
    with pytest.raises(RuntimeError, match="ISO datetime"):
        parse_datetime("not-a-date")
    with pytest.raises(ValueError, match="max_bytes"):
        truncate_utf8("hello", -1)
    with pytest.raises(ValueError, match="Invalid part"):
        normalize_non_empty_path_part("../secret", "part")

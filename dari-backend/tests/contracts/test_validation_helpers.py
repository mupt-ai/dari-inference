from __future__ import annotations

import pytest

from agent_host.contracts.environment_variables import (
    normalize_environment_variable_name,
)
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


def test_path_part_normalization_rejects_traversal() -> None:
    with pytest.raises(ValueError, match="Invalid part"):
        normalize_non_empty_path_part("../secret", "part")

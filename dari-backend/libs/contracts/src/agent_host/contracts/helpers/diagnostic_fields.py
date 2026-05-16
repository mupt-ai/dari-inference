"""Issue-collecting field coercion helpers for diagnostics."""

from __future__ import annotations

from collections.abc import Mapping

from agent_host.contracts.environment_variables import (
    normalize_environment_variable_name,
)


def optional_positive_int_field(
    field_name: str,
    value: object,
    issues: list[str],
) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        issues.append(f"{field_name}: expected a positive integer")
        return None
    return value


def optional_bool_field(
    value: object,
    *,
    field_name: str,
    issues: list[str],
) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        issues.append(f"{field_name}: expected a boolean")
        return None
    return value


def coerce_non_empty_string(
    value: object,
    field_name: str,
    issues: list[str],
) -> str:
    if not isinstance(value, str) or not value.strip():
        issues.append(f"{field_name}: expected a non-empty string")
        return ""
    return value.strip()


def coerce_optional_non_empty_string(
    value: object,
    field_name: str,
    issues: list[str],
) -> str | None:
    if value is None:
        return None
    coerced = coerce_non_empty_string(value, field_name, issues)
    return coerced or None


def require_non_empty_string_field(
    mapping: Mapping[str, object],
    field_name: str,
    issues: list[str],
) -> str:
    value = mapping.get(field_name)
    if value is None:
        issues.append(f"{field_name}: field is required")
        return ""
    return coerce_non_empty_string(value, field_name, issues)


def coerce_environment_variable_name_field(
    value: object,
    field_name: str,
    issues: list[str],
    *,
    expected_label: str = "name",
) -> str:
    return (
        coerce_optional_environment_variable_name_field(
            value,
            field_name,
            issues,
            expected_label=expected_label,
        )
        or ""
    )


def coerce_optional_environment_variable_name_field(
    value: object,
    field_name: str,
    issues: list[str],
    *,
    expected_label: str = "name",
) -> str | None:
    if value is None:
        return None
    try:
        return normalize_environment_variable_name(
            value,
            non_string_error=f"{field_name}: expected a non-empty string",
            empty_error=f"{field_name}: expected a non-empty string",
            invalid_error=(
                f"{field_name}: expected a {expected_label} matching ^[A-Z_][A-Z0-9_]*$"
            ),
        )
    except ValueError as exc:
        issues.append(str(exc))
        return None


def coerce_optional_string(value: object, *, strip: bool = False) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip() if strip else value
    return normalized or None


def coerce_optional_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None

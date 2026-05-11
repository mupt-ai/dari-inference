"""Shared helpers for validating untyped payload dictionaries."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import json
from typing import Any, TypeVar

from .environment_variables import normalize_environment_variable_name

_ExceptionT = TypeVar("_ExceptionT", bound=Exception)
ErrorFactory = Callable[[str], _ExceptionT]


def runtime_error(message: str) -> RuntimeError:
    return RuntimeError(message)


def value_error(message: str) -> ValueError:
    return ValueError(message)


def require_string(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
    allow_empty: bool = False,
    error: ErrorFactory[_ExceptionT] = runtime_error,
) -> str:
    value = payload.get(key)
    if isinstance(value, str) and (allow_empty or value):
        return value
    empty = "" if allow_empty else " non-empty"
    raise error(f"Expected{empty} string {label} {key!r}.")


def optional_string(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
    allow_empty: bool = True,
    error: ErrorFactory[_ExceptionT] = runtime_error,
) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, str) and (allow_empty or value):
        return value
    empty = "" if allow_empty else " non-empty"
    raise error(f"Expected optional{empty} string {label} {key!r}.")


def require_int(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
    error: ErrorFactory[_ExceptionT] = runtime_error,
) -> int:
    value = payload.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise error(f"Expected integer {label} {key!r}.")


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


def optional_bool(
    payload: Mapping[str, object],
    key: str,
    *,
    default: bool | None = None,
    label: str = "field",
    error: ErrorFactory[_ExceptionT] = runtime_error,
) -> bool | None:
    value = payload.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise error(f"Expected optional boolean {label} {key!r}.")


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


def require_dict(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
    error: ErrorFactory[_ExceptionT] = runtime_error,
) -> dict[str, Any]:
    value = payload.get(key)
    if isinstance(value, dict):
        return value
    raise error(f"Expected object {label} {key!r}.")


def optional_dict(
    value: object,
    *,
    label: str = "value",
    error: ErrorFactory[_ExceptionT] = runtime_error,
) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    raise error(f"Expected optional object {label}.")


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


def normalize_non_empty_path_part(value: str, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{label} must be non-empty.")
    if normalized.startswith("/") or any(
        part in {"", ".", ".."} for part in normalized.split("/")
    ):
        raise ValueError(f"Invalid {label} {value!r}.")
    return normalized


def utf8_size(value: str) -> int:
    """Return the UTF-8 byte length of a string."""
    return len(value.encode("utf-8"))


def truncate_utf8(value: str, max_bytes: int) -> tuple[str, int]:
    """Return a UTF-8-safe prefix and omitted byte count."""
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative.")
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, 0
    prefix = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return prefix, len(encoded) - utf8_size(prefix)


def minified_json_dumps(value: object, *, sort_keys: bool = False) -> str:
    """Serialize a JSON-compatible value without whitespace for payload sizing."""
    return json.dumps(
        value,
        ensure_ascii=False,
        default=str,
        separators=(",", ":"),
        sort_keys=sort_keys,
    )


def parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(
            f"Expected ISO datetime provider cost field, got {value!r}."
        ) from exc

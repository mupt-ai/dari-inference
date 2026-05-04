"""Shared helpers for validating untyped payload dictionaries."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, TypeVar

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


def coerce_optional_string(value: object, *, strip: bool = False) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip() if strip else value
    return normalized or None


def coerce_optional_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def parse_datetime(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RuntimeError(
            f"Expected ISO datetime provider cost field, got {value!r}."
        ) from exc

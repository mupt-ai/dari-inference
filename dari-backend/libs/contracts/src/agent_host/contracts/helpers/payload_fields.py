"""Strict field readers for untyped payload dictionaries."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def require_string(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
    allow_empty: bool = False,
) -> str:
    value = payload.get(key)
    if isinstance(value, str) and (allow_empty or value):
        return value
    empty = "" if allow_empty else " non-empty"
    raise RuntimeError(f"Expected{empty} string {label} {key!r}.")


def optional_string(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
    allow_empty: bool = True,
) -> str | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, str) and (allow_empty or value):
        return value
    empty = "" if allow_empty else " non-empty"
    raise RuntimeError(f"Expected optional{empty} string {label} {key!r}.")


def require_int(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
) -> int:
    value = payload.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise RuntimeError(f"Expected integer {label} {key!r}.")


def optional_bool(
    payload: Mapping[str, object],
    key: str,
    *,
    default: bool | None = None,
    label: str = "field",
) -> bool | None:
    value = payload.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise RuntimeError(f"Expected optional boolean {label} {key!r}.")


def require_dict(
    payload: Mapping[str, object],
    key: str,
    *,
    label: str = "field",
) -> dict[str, Any]:
    value = payload.get(key)
    if isinstance(value, dict):
        return value
    raise RuntimeError(f"Expected object {label} {key!r}.")


def optional_dict(
    value: object,
    *,
    label: str = "value",
) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    raise RuntimeError(f"Expected optional object {label}.")

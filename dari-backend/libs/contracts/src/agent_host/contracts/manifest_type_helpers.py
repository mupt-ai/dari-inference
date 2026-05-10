"""Small manifest value coercion and validation helpers."""

from __future__ import annotations

from collections.abc import Mapping
import math
from pathlib import PurePosixPath
from typing import Any

from .environment_variables import normalize_environment_variable_name


def reject_unknown_keys(
    value: Mapping[str, Any],
    known_fields: set[str],
    *,
    context: str,
) -> None:
    unsupported = sorted(key for key in value if key not in known_fields)
    if unsupported:
        quoted = ", ".join(repr(key) for key in unsupported)
        raise ValueError(f"Manifest {context} contains unsupported fields: {quoted}.")


def require_non_empty_string(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Manifest {label} must be a non-empty string.")
    return value.strip()


def optional_non_empty_string(value: Any, *, label: str) -> str | None:
    if value is None:
        return None
    return require_non_empty_string(value, label=label)


def require_environment_variable_name(value: Any, *, label: str) -> str:
    normalized = optional_environment_variable_name(value, label=label)
    if normalized is None:
        raise ValueError(f"Manifest {label} must be a string.")
    return normalized


def optional_environment_variable_name(value: Any, *, label: str) -> str | None:
    if value is None:
        return None
    return normalize_environment_variable_name(
        value,
        non_string_error=f"Manifest {label} must be a string.",
        invalid_error=lambda invalid_value: (
            f"Manifest {label} {invalid_value!r} must match ^[A-Z_][A-Z0-9_]*$."
        ),
    )


def optional_positive_int(value: Any, *, label: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"Manifest {label} must be a positive integer.")
    return value


def optional_bounded_int(
    value: Any,
    *,
    label: str,
    minimum: int,
    maximum: int,
) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Manifest {label} must be an integer.")
    if value < minimum or value > maximum:
        raise ValueError(f"Manifest {label} must be between {minimum} and {maximum}.")
    return value


def optional_bounded_float(
    value: Any,
    *,
    label: str,
    minimum: float,
    maximum: float,
) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"Manifest {label} must be a number.")
    resolved = float(value)
    if not math.isfinite(resolved) or resolved < minimum or resolved > maximum:
        raise ValueError(
            f"Manifest {label} must be between {minimum:g} and {maximum:g}."
        )
    return resolved


def optional_bool(value: Any, *, label: str) -> bool | None:
    if value is None:
        return None
    if not isinstance(value, bool):
        raise ValueError(f"Manifest {label} must be a boolean.")
    return value


def parse_sandbox_dockerfile(value: Any) -> str | None:
    if value is None:
        return None
    raw = require_non_empty_string(value, label="sandbox.dockerfile")
    return normalize_relative_path(raw, label="sandbox.dockerfile")


def parse_sandbox_env(value: Any) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("Manifest sandbox.env must be a mapping of string values.")

    resolved: dict[str, str] = {}
    for raw_name, raw_value in value.items():
        if not isinstance(raw_name, str):
            raise ValueError("Manifest sandbox.env keys must be strings.")
        name = normalize_environment_variable_name(
            raw_name,
            non_string_error="Manifest sandbox.env keys must be strings.",
            invalid_error=lambda invalid_value: (
                f"Manifest sandbox.env key {invalid_value!r} must match ^[A-Z_][A-Z0-9_]*$."
            ),
        )
        if not isinstance(raw_value, str):
            raise ValueError(
                f"Manifest sandbox.env value for {name!r} must be a string."
            )
        if name in resolved:
            raise ValueError(f"Manifest sandbox.env declares duplicate key {name!r}.")
        resolved[name] = raw_value
    return resolved


def parse_sandbox_secrets(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(
            "Manifest sandbox.secrets must be a list of env-var-safe names."
        )

    resolved: list[str] = []
    seen: set[str] = set()
    for raw_name in value:
        name = normalize_environment_variable_name(
            raw_name,
            non_string_error="Manifest sandbox.secrets entries must be strings.",
            invalid_error=lambda invalid_value: (
                f"Manifest sandbox.secrets entry {invalid_value!r} must match ^[A-Z_][A-Z0-9_]*$."
            ),
        )
        if name in seen:
            raise ValueError(
                f"Manifest sandbox.secrets declares duplicate entry {name!r}."
            )
        seen.add(name)
        resolved.append(name)
    return tuple(resolved)


def normalize_relative_path(value: str, *, label: str) -> str:
    candidate = PurePosixPath(value)
    if candidate.is_absolute():
        raise ValueError(f"Manifest {label} must be a relative path.")
    if not candidate.parts or any(part in {"", ".", ".."} for part in candidate.parts):
        raise ValueError(
            f"Manifest {label} must not contain '.', '..', or empty path segments."
        )
    return candidate.as_posix()

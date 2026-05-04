"""JSON Schema validation helpers for agent-authored tool schemas."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from jsonschema import Draft202012Validator, SchemaError, ValidationError


def check_json_schema(schema: object, *, label: str) -> str | None:
    """Return a human-readable error if ``schema`` is not a JSON Schema object."""
    if not isinstance(schema, dict):
        return f"{label}: referenced file must contain a JSON object"
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        return f"{label}: invalid JSON Schema: {exc.message}"
    except Exception as exc:
        return f"{label}: invalid JSON Schema: {_schema_exception_message(exc)}"
    return None


def validate_json_schema_value(
    schema: object,
    value: object,
    *,
    path: str = "value",
) -> str | None:
    """Validate ``value`` against ``schema`` and return one compact error string."""
    if not isinstance(schema, dict):
        return None
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        return f"{path} schema is invalid: {exc.message}"
    except Exception as exc:
        return f"{path} schema is invalid: {_schema_exception_message(exc)}"

    validator = Draft202012Validator(schema)
    try:
        error = next(validator.iter_errors(value), None)
    except Exception as exc:
        return f"{path} schema is invalid: {_schema_exception_message(exc)}"
    if error is None:
        return None
    return _format_validation_error(error, root_path=path)


def _schema_exception_message(exc: Exception) -> str:
    message = getattr(exc, "message", None)
    if isinstance(message, str) and message:
        return message
    rendered = str(exc)
    return rendered if rendered else exc.__class__.__name__


def _format_validation_error(error: ValidationError, *, root_path: str) -> str:
    path = _join_error_path(root_path, error.absolute_path)
    if error.validator == "required" and isinstance(error.instance, dict):
        missing = _first_missing_required_property(error)
        if missing is not None:
            return f"{path} missing required property {missing!r}"
    if error.validator == "type":
        expected = _expected_type_label(error.validator_value)
        if expected is not None:
            return f"{path} must be {expected}"
    return f"{path}: {error.message}"


def _join_error_path(root_path: str, parts: Iterable[object]) -> str:
    rendered = root_path
    for part in parts:
        if isinstance(part, int):
            rendered += f"[{part}]"
        else:
            rendered += f".{part}"
    return rendered


def _first_missing_required_property(error: ValidationError) -> str | None:
    required = error.validator_value
    if not isinstance(required, list):
        return None
    for key in required:
        if isinstance(key, str) and key not in error.instance:
            return key
    return None


def _expected_type_label(expected: Any) -> str | None:
    if isinstance(expected, list):
        labels = [_expected_type_label(item) for item in expected]
        compact = [label for label in labels if label is not None]
        return " or ".join(compact) if compact else None
    return {
        "array": "an array",
        "boolean": "a boolean",
        "integer": "an integer",
        "number": "a number",
        "object": "an object",
        "string": "a string",
        "null": "null",
    }.get(expected)

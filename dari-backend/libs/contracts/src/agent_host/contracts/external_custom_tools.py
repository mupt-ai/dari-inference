"""Helpers for external custom-tool workflow payloads."""

from __future__ import annotations

import json

from .json_schema_validation import validate_json_schema_value
from .runtime import RuntimeExternalCustomTool, RuntimeTurnPrepared


def external_tool_by_name(
    prepared: RuntimeTurnPrepared,
    tool_name: str,
) -> RuntimeExternalCustomTool | None:
    for tool in prepared.external_custom_tools:
        if tool.name == tool_name:
            return tool
    return None


def validate_external_tool_arguments(schema: dict, value: object) -> str | None:
    return validate_json_schema_value(schema, value, path="arguments")


def external_tool_error_result(message: str) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": message}],
        "details": {"message": message},
    }


def normalize_external_tool_result(value: object) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": render_external_tool_result(value)}],
        "details": value,
    }


def render_external_tool_result(value: object) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

from __future__ import annotations

from agent_host.contracts.json_schema_validation import validate_json_schema_value


def test_validate_json_schema_value_rejects_invalid_schema() -> None:
    error = validate_json_schema_value(
        {"type": "definitely-not-a-json-schema-type"},
        "value",
        path="result",
    )

    assert error is not None
    assert error.startswith("result schema is invalid:")


def test_validate_json_schema_value_handles_unresolved_refs() -> None:
    error = validate_json_schema_value(
        {"$ref": "#/$defs/missing"},
        {},
        path="result",
    )

    assert error is not None
    assert error.startswith("result schema is invalid:")


def test_validate_json_schema_value_formats_validation_error() -> None:
    error = validate_json_schema_value(
        {
            "type": "object",
            "required": ["answer"],
            "properties": {"answer": {"type": "string"}},
        },
        {},
        path="result",
    )

    assert error == "result missing required property 'answer'"

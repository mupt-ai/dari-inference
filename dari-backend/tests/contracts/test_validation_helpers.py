from __future__ import annotations

import math
from typing import get_args

from pydantic import ValidationError
import pytest

from agent_host.contracts.agents_api import (
    AGENT_WEBHOOK_DEFAULT_EVENT_TYPES,
    AGENT_WEBHOOK_EVENT_TYPE_OPTIONS,
    AgentWebhookConfigPayload,
    AgentWebhookEventType,
)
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
from agent_host.contracts.json_schema_validation import (
    _expected_type_label,
    _schema_exception_message,
    check_json_schema,
    validate_json_schema_value,
)
from agent_host.contracts.manifest_type_helpers import (
    normalize_relative_path,
    optional_bool,
    optional_bounded_float,
    optional_bounded_int,
    optional_environment_variable_name,
    optional_non_empty_string,
    optional_positive_int,
    parse_sandbox_env,
    parse_sandbox_secrets,
    parse_sandbox_dockerfile,
    reject_unknown_keys,
    require_environment_variable_name,
    require_non_empty_string,
)
from agent_host.contracts.sessions_api import (
    SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
    CreateSessionPayload,
)
from agent_host.contracts.storage_bindings import CreateStorageBindingRequest
from agent_host.domain import StorageBindingProvider


def test_json_schema_helpers_validate_schema_shapes_and_values(monkeypatch) -> None:
    assert check_json_schema([], label="tool input") == (
        "tool input: referenced file must contain a JSON object"
    )
    assert "invalid JSON Schema" in check_json_schema(
        {"type": "definitely-not-a-type"},
        label="tool input",
    )
    assert "value missing required property 'name'" == validate_json_schema_value(
        {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        },
        {},
    )
    assert "value.count must be an integer" == validate_json_schema_value(
        {"type": "object", "properties": {"count": {"type": "integer"}}},
        {"count": "1"},
    )
    assert "value[0] must be a string" == validate_json_schema_value(
        {"type": "array", "items": {"type": "string"}},
        [1],
    )
    assert "an array or a string" in (_expected_type_label(["array", "string"]) or "")

    class BrokenValidator:
        @staticmethod
        def check_schema(schema: object) -> None:
            raise RuntimeError()

    monkeypatch.setattr(
        "agent_host.contracts.json_schema_validation.Draft202012Validator",
        BrokenValidator,
    )
    assert "RuntimeError" in check_json_schema({"type": "object"}, label="tool input")

    class CustomError(Exception):
        message = "custom"

    assert _schema_exception_message(CustomError()) == "custom"


def test_manifest_type_helpers_accept_valid_values() -> None:
    assert reject_unknown_keys({"known": 1}, {"known"}, context="ctx") is None
    assert require_non_empty_string(" value ", label="name") == "value"
    assert optional_non_empty_string(None, label="name") is None
    assert optional_non_empty_string(" value ", label="name") == "value"
    assert require_environment_variable_name("API_KEY", label="secret") == "API_KEY"
    assert optional_environment_variable_name(None, label="secret") is None
    assert optional_positive_int(3, label="count") == 3
    assert optional_bounded_int(2, label="count", minimum=1, maximum=3) == 2
    assert optional_bounded_float(2, label="ratio", minimum=1, maximum=3) == 2.0
    assert optional_bool(True, label="enabled") is True
    assert parse_sandbox_dockerfile(" docker/Dockerfile ") == "docker/Dockerfile"
    assert parse_sandbox_env({" API_KEY ": "secret"}) == {"API_KEY": "secret"}
    assert parse_sandbox_secrets(["API_KEY"]) == ("API_KEY",)
    assert normalize_relative_path("tools/main.py", label="path") == "tools/main.py"


@pytest.mark.parametrize(
    ("func", "args", "message"),
    [
        (reject_unknown_keys, ({"bad": 1}, {"known"}), "unsupported fields"),
        (require_non_empty_string, (" ",), "non-empty string"),
        (require_environment_variable_name, (None,), "must be a string"),
        (optional_positive_int, (True,), "positive integer"),
        (optional_bounded_int, (True,), "integer"),
        (optional_bounded_int, (4,), "between 1 and 3"),
        (optional_bounded_float, (True,), "number"),
        (optional_bounded_float, (math.inf,), "between 1 and 3"),
        (optional_bool, ("true",), "boolean"),
        (parse_sandbox_env, ([],), "mapping"),
        (parse_sandbox_env, ({1: "x"},), "keys must be strings"),
        (parse_sandbox_env, ({"ONE": 1},), "value"),
        (parse_sandbox_env, ({"ONE": "a", " ONE ": "b"},), "duplicate"),
        (parse_sandbox_secrets, ("ONE",), "must be a list"),
        (parse_sandbox_secrets, (["ONE", " ONE "],), "duplicate"),
        (normalize_relative_path, ("/abs",), "relative path"),
        (normalize_relative_path, ("a/../b",), "must not contain"),
    ],
)
def test_manifest_type_helpers_reject_invalid_values(
    func: object,
    args: tuple[object, ...],
    message: str,
) -> None:
    kwargs = {"context": "ctx"} if func is reject_unknown_keys else {"label": "field"}
    if func is optional_bounded_int:
        kwargs |= {"minimum": 1, "maximum": 3}
    if func is optional_bounded_float:
        kwargs |= {"minimum": 1, "maximum": 3}
    if func in {parse_sandbox_env, parse_sandbox_secrets, parse_sandbox_dockerfile}:
        kwargs = {}

    with pytest.raises(ValueError, match=message):
        func(*args, **kwargs)


def test_environment_variable_name_normalization_branches() -> None:
    kwargs = {"non_string_error": "bad", "invalid_error": "invalid"}
    assert normalize_environment_variable_name(" API_KEY ", **kwargs) == "API_KEY"
    with pytest.raises(ValueError, match="bad"):
        normalize_environment_variable_name(None, **kwargs)
    with pytest.raises(ValueError, match="empty"):
        normalize_environment_variable_name(" ", empty_error="empty", **kwargs)
    with pytest.raises(ValueError, match="invalid"):
        normalize_environment_variable_name("1_BAD", **kwargs)


def test_create_session_payload_validators_normalize_and_reject_values() -> None:
    payload = CreateSessionPayload(
        name=" Session ",
        secrets={" API_KEY ": "secret"},
        llm_id=" default ",
        llm_api_key="sk-test",
    )

    assert payload.name == "Session"
    assert payload.secrets == {"API_KEY": "secret"}
    assert payload.llm_id == "default"

    invalid_payloads = [
        {"name": " "},
        {"secrets": {SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME: "secret"}},
        {"secrets": {"ONE": ""}},
        {"secrets": {"ONE": "a", " ONE ": "b"}},
        {"llm_id": " "},
        {"llm_id": "bad/id"},
        {"llm_api_key": ""},
    ]
    for invalid in invalid_payloads:
        with pytest.raises(ValidationError):
            CreateSessionPayload(**invalid)


def test_webhook_event_type_options_cover_supported_event_types() -> None:
    supported_event_types = set(get_args(AgentWebhookEventType))

    assert {option.value for option in AGENT_WEBHOOK_EVENT_TYPE_OPTIONS} == (
        supported_event_types
    )
    assert set(AGENT_WEBHOOK_DEFAULT_EVENT_TYPES) <= supported_event_types


def test_boundary_contract_validators_cover_edge_branches() -> None:
    with pytest.raises(ValidationError, match="non-empty"):
        AgentWebhookConfigPayload(webhook_url=" ")
    with pytest.raises(ValidationError, match="absolute"):
        AgentWebhookConfigPayload(webhook_url="ftp://example.test")
    with pytest.raises(ValidationError, match="userinfo"):
        AgentWebhookConfigPayload(webhook_url="https://user:pass@example.test/hook")
    with pytest.raises(ValidationError, match="invalid port"):
        AgentWebhookConfigPayload(webhook_url="https://example.test:bad/hook")
    with pytest.raises(ValidationError, match="at least one"):
        AgentWebhookConfigPayload(
            webhook_url="https://example.test/hook",
            event_types=[],
        )
    assert AgentWebhookConfigPayload(
        webhook_url="https://example.test/hook",
        event_types=["session.completed", "session.completed"],
    ).event_types == ["session.completed"]

    payload = CreateSessionPayload(
        name=None, secrets=None, llm_id=None, llm_api_key=None
    )
    assert payload.name is None
    assert payload.secrets is None
    assert payload.llm_id is None
    assert payload.llm_api_key is None

    assert CreateSessionPayload.validate_llm_api_key(None) is None
    with pytest.raises(ValueError, match="non-empty"):
        CreateSessionPayload.validate_llm_api_key(123)  # type: ignore[arg-type]

    request = CreateStorageBindingRequest(
        provider=StorageBindingProvider.GCS,
        name=" Data ",
        bucket=" bucket ",
        base_prefix=" snapshots ",
        service_account_key_credential_name=" SERVICE_KEY ",
    )
    assert request.name == "data"
    assert request.bucket == "bucket"
    assert request.service_account_key_credential_name == "SERVICE_KEY"
    with pytest.raises(ValueError, match="bucket"):
        CreateStorageBindingRequest(
            provider=StorageBindingProvider.GCS,
            name="Data",
            bucket=" ",
            base_prefix="snapshots",
            service_account_key_credential_name="SERVICE_KEY",
        )
    with pytest.raises(ValueError, match="not supported"):
        CreateStorageBindingRequest(
            provider=type("FakeProvider", (), {"value": "s3"})(),  # type: ignore[arg-type]
            name="Data",
            bucket="bucket",
            base_prefix="snapshots",
            service_account_key_credential_name="SERVICE_KEY",
        )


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

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from agent_host.contracts import (
    CreateRouterPayload,
    ResolveRouterPayload,
    ResolveRouterResponseBody,
    RecordRoutingUsagePayload,
    ROUTING_PREFIX_HASHES_MAX_COUNT,
    RouterResponseBody,
    RoutingPrefixEntryIngest,
    RoutingSessionPinLookupPayload,
    RoutingSessionPinUpsertPayload,
    RoutingRequestIngestPayload,
    RoutingToolResultObservationIngest,
    UpdateRouterPayload,
)


def _prefix_entry_payload() -> dict[str, object]:
    return {
        "prefix_hash": "a" * 64,
        "conversation_id": "conv_1",
        "model": "openai/gpt-5.5",
        "message_depth": 4,
        "provider_block_depth": 5,
        "prompt_anchor_depth": 3,
        "input_tokens": 10,
        "cache_read_tokens": 20,
        "cache_write_tokens": 0,
        "prompt_tokens": 30,
        "tool_choice_fp": "t" * 64,
        "response_format_fp": "r" * 64,
    }


def test_prefix_entry_accepts_lease_depth() -> None:
    payload = _prefix_entry_payload()

    current = RoutingPrefixEntryIngest.model_validate({**payload, "lease_depth": 3})

    assert current.lease_depth == 3


def test_prefix_entry_rejects_retired_block_depth() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RoutingPrefixEntryIngest.model_validate(
            {
                **_prefix_entry_payload(),
                "lease_depth": 3,
                "block_depth": 2,
            }
        )


def test_router_client_key_is_create_only_and_machine_readable() -> None:
    payload = CreateRouterPayload(
        name="Claude Code",
        client_key="dari-cli:claude-code",
        enabled_models=["openai/gpt-5.5"],
    )
    assert payload.client_key == "dari-cli:claude-code"

    with pytest.raises(ValidationError):
        CreateRouterPayload(
            name="Router",
            client_key="Human readable key",
            enabled_models=["openai/gpt-5.5"],
        )
    with pytest.raises(ValidationError):
        UpdateRouterPayload(
            name="Router",
            client_key="dari-cli:claude-code",
            enabled_models=["openai/gpt-5.5"],
        )


def test_router_payload_accepts_bedrock_sigv4_authentication() -> None:
    payload = CreateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_auth={
            "amazon-bedrock": {
                "type": "aws_sigv4",
                "access_key_id": "  AKIAEXAMPLE  ",
                "secret_access_key": "  secret-example  ",
                "session_token": "  session-example  ",
                "region": "  us-east-1  ",
            }
        },
        provider_key_sources={"amazon-bedrock": "user"},
    )

    auth = payload.provider_auth["amazon-bedrock"]
    assert auth.access_key_id == "AKIAEXAMPLE"
    assert auth.secret_access_key == "secret-example"
    assert auth.session_token == "session-example"
    assert auth.region == "us-east-1"

    region_update = UpdateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_auth={
            "amazon-bedrock": {
                "type": "aws_sigv4",
                "access_key_id": "",
                "secret_access_key": "",
                "region": "us-west-2",
            }
        },
        provider_key_sources={"amazon-bedrock": "user"},
    )
    assert region_update.provider_auth["amazon-bedrock"].region == "us-west-2"

    with pytest.raises(ValidationError, match="at least 1 character"):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.6-sol"],
            provider_auth={
                "amazon-bedrock": {
                    "type": "aws_sigv4",
                    "access_key_id": "",
                    "secret_access_key": "",
                    "region": "us-west-2",
                }
            },
        )

    with pytest.raises(ValidationError, match="Input should be 'aws_sigv4'"):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.6-sol"],
            provider_auth={
                "amazon-bedrock": {
                    "type": "api_key",
                    "access_key_id": "AKIAEXAMPLE",
                    "secret_access_key": "secret-example",
                    "region": "us-east-1",
                }
            },
        )
    with pytest.raises(
        ValidationError,
        match="Structured provider authentication is not supported for openai",
    ):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.6-sol"],
            provider_auth={
                "openai": {
                    "type": "aws_sigv4",
                    "access_key_id": "AKIAEXAMPLE",
                    "secret_access_key": "secret-example",
                    "region": "us-east-1",
                }
            },
        )


def test_router_payload_rejects_ambiguous_provider_credential_updates() -> None:
    payloads = (CreateRouterPayload, UpdateRouterPayload)

    for payload_type in payloads:
        with pytest.raises(
            ValidationError,
            match="Choose an existing credential or enter a new key for openai, not both",
        ):
            payload_type(
                name="Router",
                enabled_models=["openai/gpt-5.5"],
                provider_keys={"OpenAI": "sk-openai"},
                provider_credential_ids={"openai": "cred_openai"},
            )


def test_router_payloads_accept_and_ignore_legacy_eval_ids() -> None:
    # Released CLIs still send eval_ids; Dari now picks evals per request.
    for payload_type in (CreateRouterPayload, UpdateRouterPayload):
        payload = payload_type(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            eval_ids=[f"evl_{index}" for index in range(20)],
        )
        assert payload.eval_ids is not None
        assert payload_type(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            eval_ids=None,
        ).eval_ids is None


def test_router_payloads_accept_routing_strategy_options() -> None:
    default_strategy = CreateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.5"],
        provider_keys={"openai": "sk-openai"},
    )
    described = CreateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.5"],
        provider_keys={"openai": "sk-openai"},
        routing_strategy="custom",
        custom_config={
            "rules": [
                {
                    "when": "planning and architecture",
                    "use": "openai/gpt-5.5",
                }
            ]
        },
    )
    update_default = UpdateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.5"],
        provider_keys={"openai": "sk-openai"},
    )
    speculative_routing_disabled = CreateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.5"],
        provider_keys={"openai": "sk-openai"},
        speculative_routing=False,
        subscription_providers=["openai"],
        subscription_api_fallback_models=["openai/gpt-5.5"],
    )
    released_cli = CreateRouterPayload.model_validate(
        {
            "name": "Router",
            "enabled_models": ["openai/gpt-5.5"],
            "personal_oauth_enabled": True,
            "personal_oauth_fallback_enabled": False,
            "subscription_fallback_models": {"openai/gpt-5.5": None},
        }
    )

    assert default_strategy.routing_strategy == "dari"
    assert default_strategy.speculative_routing is True
    assert default_strategy.session_pinning is False
    assert default_strategy.native_compaction is False
    assert default_strategy.primary_retries == 1
    assert default_strategy.subscription_providers is None
    assert default_strategy.subscription_api_fallback_models is None
    assert default_strategy.personal_oauth_enabled is None
    assert default_strategy.personal_oauth_fallback_enabled is None
    assert default_strategy.eval_score_imputation is True
    assert default_strategy.image_capability_filtering is True
    assert default_strategy.lease_context_enabled is True
    assert default_strategy.selector_image_input_enabled is True
    assert speculative_routing_disabled.speculative_routing is False
    assert speculative_routing_disabled.subscription_providers == ["openai"]
    assert speculative_routing_disabled.subscription_api_fallback_models == [
        "openai/gpt-5.5"
    ]
    assert released_cli.personal_oauth_enabled is True
    assert released_cli.personal_oauth_fallback_enabled is False
    assert released_cli.subscription_providers is None
    assert speculative_routing_disabled.eval_score_imputation is True
    assert described.routing_strategy == "custom"
    assert described.custom_config is not None
    assert described.custom_config.rules[0].when == "planning and architecture"
    assert update_default.routing_strategy is None
    assert update_default.speculative_routing is None
    assert update_default.session_pinning is None
    assert update_default.native_compaction is None
    assert update_default.primary_retries is None
    assert update_default.subscription_providers is None
    assert update_default.subscription_api_fallback_models is None
    assert update_default.personal_oauth_enabled is None
    assert update_default.personal_oauth_fallback_enabled is None
    assert update_default.image_capability_filtering is None
    assert update_default.lease_context_enabled is None
    assert update_default.selector_image_input_enabled is None

    with pytest.raises(ValidationError):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            routing_strategy="random",
        )
    with pytest.raises(ValidationError):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            primary_retries=6,
        )
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            retired_config={},
        )


def test_router_payloads_accept_removed_model_fallback_fields() -> None:
    # Released CLIs still send the router-wide model fallback switches. Both
    # payloads accept them; neither response carries them any more.
    for payload_type in (CreateRouterPayload, UpdateRouterPayload):
        payload_type.model_validate(
            {
                "name": "Router",
                "enabled_models": ["openai/gpt-5.5"],
                "provider_keys": {"openai": "sk-openai"},
                "model_fallback_enabled": False,
                "fallback_requires_different_provider": False,
            }
        )
    for response_type in (RouterResponseBody, ResolveRouterResponseBody):
        assert "model_fallback_enabled" not in response_type.model_fields
        assert "fallback_requires_different_provider" not in response_type.model_fields


def test_resolve_router_response_defaults_to_dari_routing() -> None:
    response = ResolveRouterResponseBody(
        router_id="rtr_1",
        organization_id="org_1",
        api_key_id=None,
        attributed_user_id=None,
        enabled_models=["openai/gpt-5.5"],
        provider_keys={"openai": "sk-openai"},
        provider_key_sources={"openai": "user"},
        evals=[],
    )

    assert response.routing_strategy == "dari"
    assert response.api_key_id is None
    assert response.attributed_user_id is None
    assert response.speculative_routing is True
    assert response.session_pinning is False
    assert response.native_compaction is False
    assert response.primary_retries == 1
    assert response.model_prices == {}
    assert response.public_eval_catalog is None
    assert "public_eval_catalog" not in response.model_dump()


def test_session_pin_payloads_bound_keys_and_reject_unknown_fields() -> None:
    upsert = RoutingSessionPinUpsertPayload(
        router_id="rtr_1",
        pin_key="sess_" + "k" * 59,
        model="openai/gpt-5.6-sol",
        reasoning_effort="medium",
    )
    assert len(upsert.pin_key) == 64
    assert RoutingSessionPinLookupPayload(router_id="rtr_1", pin_key="sess_1").pin_key

    with pytest.raises(ValidationError):
        RoutingSessionPinLookupPayload(router_id="rtr_1", pin_key="k" * 65)
    with pytest.raises(ValidationError):
        RoutingSessionPinLookupPayload(router_id="rtr_1", pin_key="")
    with pytest.raises(ValidationError):
        RoutingSessionPinUpsertPayload(
            router_id="rtr_1",
            pin_key="sess_1",
            model="m" * 201,
            reasoning_effort="medium",
        )
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RoutingSessionPinUpsertPayload(
            router_id="rtr_1",
            pin_key="sess_1",
            model="openai/gpt-5.6-sol",
            reasoning_effort="medium",
            retired_field=True,
        )


def test_resolve_router_response_accepts_bedrock_sigv4_authentication() -> None:
    response = ResolveRouterResponseBody(
        router_id="rtr_1",
        organization_id="org_1",
        api_key_id=None,
        attributed_user_id=None,
        enabled_models=["openai/gpt-5.6-sol"],
        provider_keys={},
        provider_auth={
            "amazon-bedrock": {
                "type": "aws_sigv4",
                "access_key_id": "AKIAEXAMPLE",
                "secret_access_key": "secret-example",
                "session_token": "session-example",
                "region": "us-east-1",
            }
        },
        provider_key_sources={"amazon-bedrock": "user"},
        evals=[],
    )

    auth = response.provider_auth["amazon-bedrock"]
    assert auth.type == "aws_sigv4"
    assert auth.session_token == "session-example"


def test_resolve_router_response_accepts_bedrock_assume_role_authentication() -> None:
    response = ResolveRouterResponseBody(
        router_id="rtr_1",
        organization_id="org_1",
        api_key_id=None,
        attributed_user_id=None,
        enabled_models=["openai/gpt-5.6-sol"],
        provider_keys={},
        provider_auth={
            "amazon-bedrock": {
                "type": "aws_assume_role",
                "role_arn": "arn:aws:iam::123456789012:role/dari-bedrock",
                "external_id": "org_1",
                "region": "us-east-1",
            }
        },
        provider_key_sources={"amazon-bedrock": "user"},
        evals=[],
    )

    auth = response.provider_auth["amazon-bedrock"]
    assert auth.type == "aws_assume_role"
    assert auth.external_id == "org_1"


def test_resolve_router_accepts_full_public_eval_catalog() -> None:
    payload = ResolveRouterPayload(
        api_key="dak_router",
        include_public_eval_catalog=True,
    )
    response = ResolveRouterResponseBody(
        router_id="rtr_1",
        organization_id="org_1",
        api_key_id=None,
        attributed_user_id=None,
        enabled_models=["openai/gpt-5.5"],
        provider_keys={"openai": "sk-openai"},
        provider_key_sources={"openai": "user"},
        evals=[],
        public_eval_catalog=[
            {
                "id": "evl_public_test",
                "name": "Public Test",
                "description": "A routing benchmark.",
                "min_score": 0,
                "max_score": 100,
                "source_id": "test_source",
                "source_name": "Test Source",
                "source_url": "https://example.test/benchmark",
                "harness": "Test harness",
                "updated_at": "2026-07-14T00:00:00Z",
                "scores": [
                    {
                        "model_id": "openai/gpt-5.5",
                        "thinking_level": "high",
                        "score": 80,
                        "notes": "upstream row",
                        "source_row_name": "GPT-5.5 High",
                        "sample_count": 500,
                    }
                ],
            }
        ],
    )

    assert payload.include_public_eval_catalog is True
    assert response.public_eval_catalog is not None
    assert response.public_eval_catalog[0].description == "A routing benchmark."
    assert response.public_eval_catalog[0].updated_at is not None
    assert response.public_eval_catalog[0].scores[0].source_row_name == "GPT-5.5 High"


def test_routing_request_attribution_requires_an_api_key() -> None:
    required = {
        "request_id": "request_1",
        "organization_id": "org_1",
        "router_id": "router_1",
        "api_key_id": None,
        "attributed_user_id": None,
        "received_at": datetime.now(tz=UTC),
        "stream": False,
        "zdr": False,
        "status": "completed",
        "message_count": 1,
        "has_tools": False,
    }

    for field in ("api_key_id", "attributed_user_id"):
        missing = {key: value for key, value in required.items() if key != field}
        with pytest.raises(ValidationError, match=field):
            RoutingRequestIngestPayload(**missing)

    with pytest.raises(ValidationError, match="api_key_id is required"):
        RoutingRequestIngestPayload(
            **(required | {"attributed_user_id": "usr_1"}),
        )

    attributed = RoutingRequestIngestPayload(
        **(required | {"api_key_id": "key_1", "attributed_user_id": "usr_1"}),
    )
    assert attributed.api_key_id == "key_1"
    assert attributed.attributed_user_id == "usr_1"


def test_routing_request_blob_format_requires_explicit_paired_format() -> None:
    required = {
        "request_id": "request_1",
        "organization_id": "org_1",
        "router_id": "router_1",
        "api_key_id": None,
        "attributed_user_id": None,
        "received_at": datetime.now(tz=UTC),
        "stream": False,
        "zdr": False,
        "status": "completed",
        "message_count": 1,
        "has_tools": False,
        "client_request_json": '{"messages":[]}',
    }

    current = RoutingRequestIngestPayload.model_validate(
        required | {"client_request_format": "interaction_request_v1"}
    )
    without_request = RoutingRequestIngestPayload.model_validate(
        {key: value for key, value in required.items() if key != "client_request_json"}
    )

    assert current.client_request_format == "interaction_request_v1"
    assert without_request.client_request_format is None
    with pytest.raises(ValidationError, match="must be provided together"):
        RoutingRequestIngestPayload.model_validate(required)
    with pytest.raises(ValidationError, match="must be provided together"):
        RoutingRequestIngestPayload.model_validate(
            {
                key: value
                for key, value in required.items()
                if key != "client_request_json"
            }
            | {"client_request_format": "interaction_request_v1"}
        )
    with pytest.raises(ValidationError):
        RoutingRequestIngestPayload.model_validate(
            required | {"client_request_format": "unknown_v2"}
        )


def test_routing_request_accepts_content_free_tool_result_observations() -> None:
    observation = RoutingToolResultObservationIngest(
        tool_call_id="call_read_1",
        exchange_context_hash="a" * 64,
        ordinal=3,
    )

    assert observation.model_dump() == {
        "tool_call_id": "call_read_1",
        "exchange_context_hash": "a" * 64,
        "ordinal": 3,
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("tool_call_id", ""),
        ("tool_call_id", "c" * 513),
        ("exchange_context_hash", "not-a-sha256"),
        ("ordinal", -1),
    ],
)
def test_tool_result_observation_rejects_malformed_identifiers(
    field: str,
    value: str | int,
) -> None:
    values: dict[str, object] = {
        "tool_call_id": "call_read_1",
        "exchange_context_hash": "a" * 64,
        "ordinal": 3,
    }
    values[field] = value

    with pytest.raises(ValidationError):
        RoutingToolResultObservationIngest.model_validate(values)


def test_routing_request_rejects_duplicate_tool_result_ordinals() -> None:
    required = {
        "request_id": "request_1",
        "organization_id": "org_1",
        "router_id": "router_1",
        "api_key_id": "key_1",
        "attributed_user_id": "usr_1",
        "received_at": datetime.now(tz=UTC),
        "stream": False,
        "zdr": False,
        "status": "completed",
        "message_count": 3,
        "has_tools": True,
        "tool_result_observations": [
            {"tool_call_id": "call_1", "ordinal": 2},
            {"tool_call_id": "call_2", "ordinal": 2},
        ],
    }

    with pytest.raises(
        ValidationError,
        match="tool_result_observations ordinals must be unique per request",
    ):
        RoutingRequestIngestPayload.model_validate(required)


def test_resolve_router_payload_limits_prefix_hashes() -> None:
    hashes = ["a" * 64] * ROUTING_PREFIX_HASHES_MAX_COUNT
    assert (
        ResolveRouterPayload(api_key="dak_router", prefix_hashes=hashes).prefix_hashes
        == hashes
    )

    with pytest.raises(ValidationError):
        ResolveRouterPayload(api_key="dak_router", prefix_hashes=[*hashes, "b" * 64])


def test_resolve_router_payload_rejects_obsolete_runtime_identity_fields() -> None:
    for field in ("organization_id", "user_id"):
        with pytest.raises(ValidationError, match="extra_forbidden"):
            ResolveRouterPayload.model_validate(
                {"api_key": "dak_router", field: "obsolete"}
            )


def test_router_mutation_payloads_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            eval_id="evl_singular_typo",
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        CreateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            zdr=True,
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        UpdateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            provider_source={"openai": "user"},
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        UpdateRouterPayload(
            name="Router",
            enabled_models=["openai/gpt-5.5"],
            provider_keys={"openai": "sk-openai"},
            zdr=False,
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        ResolveRouterPayload(api_key="dak_router", router_id="rtr_123")


def test_routing_request_status_matches_db_check_constraint() -> None:
    # The contract Literal and the DB CHECK constraint are separate literals;
    # drift would surface as an opaque IntegrityError at ingest commit time.
    from typing import get_args

    from agent_host.contracts.routing_api import RoutingRequestStatus
    from agent_host.db.models import ROUTING_REQUEST_STATUS_VALUES

    assert set(get_args(RoutingRequestStatus)) == set(ROUTING_REQUEST_STATUS_VALUES)


def test_record_routing_usage_accepts_every_builtin_execution_provider() -> None:
    # Managed billing must accept any built-in execution provider so a
    # provider gaining managed-key support cannot silently drop spend records.
    base = {
        "organization_id": "org_1",
        "router_id": "rtr_1",
        "model": "deepseek-ai/DeepSeek-V4-Pro-0813",
        "provider_request_id": "req-1",
        "input_tokens": 10,
        "output_tokens": 5,
        "input_cost_usd": "0.001",
        "cached_input_cost_usd": "0",
        "output_cost_usd": "0.002",
        "total_cost_usd": "0.003",
        "started_at": "2026-08-16T00:00:00Z",
        "ended_at": "2026-08-16T00:00:01Z",
    }
    for provider in ("fireworks", "openai", "anthropic", "meta", "openrouter", "xai"):
        payload = RecordRoutingUsagePayload.model_validate(
            {**base, "provider": provider}
        )
        assert payload.provider == provider
    with pytest.raises(ValidationError):
        RecordRoutingUsagePayload.model_validate({**base, "provider": "acme"})


def test_billing_attempts_may_fail_over_credentials_but_not_models() -> None:
    from agent_host.contracts.routing_billing_api import (
        RoutingBillingProviderAttemptPayload,
        validate_routing_billing_provider_attempt_sequence,
    )

    def attempt(
        number: int, provider: str, source: str, model: str, outcome: str
    ) -> RoutingBillingProviderAttemptPayload:
        return RoutingBillingProviderAttemptPayload(
            provider=provider,
            model=model,
            provider_key_source=source,
            role="primary",
            attempt=number,
            outcome=outcome,
            provider_pricing_known=False,
        )

    # A Claude plan fails, then a managed Bedrock key, then the router's own key.
    validate_routing_billing_provider_attempt_sequence(
        [
            attempt(1, "anthropic", "subscription", "anthropic/m", "provider_failed"),
            attempt(
                2, "amazon-bedrock", "managed", "anthropic/m", "provider_failed"
            ),
            attempt(3, "anthropic", "user", "anthropic/m", "completed"),
        ],
        "completed",
    )
    with pytest.raises(ValueError, match="model must be stable"):
        validate_routing_billing_provider_attempt_sequence(
            [
                attempt(
                    1, "anthropic", "subscription", "anthropic/m", "provider_failed"
                ),
                attempt(2, "anthropic", "subscription", "anthropic/n", "completed"),
            ],
            "completed",
        )

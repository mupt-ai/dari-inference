from decimal import Decimal
from uuid import UUID

import pytest
from sqlalchemy import select

from agent_host.application import OrganizationService
from agent_host.application.routing_request_costs import model_cost, request_costs
from agent_host.contracts.routing_request_costs_api import RoutingRequestCostsPayload
from agent_host.contracts import CreateOrganizationApiKeyRequest
from agent_host.db import RoutingRequest
from routing_logs_test_support import (
    LogEnv,
    UnexpectedInvitationEmailSender,
    env_payload,
    log_env as log_env,
)

ID = "35fcb4c6-5902-40a7-adfe-e9289cab6855"


async def test_lookup_authenticates_key_and_scopes_to_exact_key(
    log_env: LogEnv,
) -> None:
    organizations = OrganizationService(
        invitation_email_sender=UnexpectedInvitationEmailSender()
    )
    key = await organizations.create_api_key(
        log_env.session,
        log_env.organization_id,
        CreateOrganizationApiKeyRequest(label="cost reader", key_type="routing"),
        user_id=log_env.user_id,
    )
    await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            request_id=ID,
            api_key_id=key.metadata.id,
            zdr=True,
        ),
    )
    payload = RoutingRequestCostsPayload(api_key=key.api_key, request_ids=[UUID(ID)])
    await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            request_id="7b3744d2-aefc-449f-8a83-1ea9feca2922",
            api_key_id=key.metadata.id,
            zdr=True,
        ),
    )
    result = await request_costs(log_env.session, organizations, payload)
    assert result is not None
    assert len(result.data) == 1
    assert Decimal(result.data[0].model_cost_usd) == Decimal("0.003105")
    assert "client_request" not in result.model_dump_json()
    assert (
        await request_costs(
            log_env.session,
            organizations,
            payload.model_copy(update={"api_key": "invalid"}),
        )
        is None
    )
    other = await organizations.create_api_key(
        log_env.session,
        log_env.organization_id,
        CreateOrganizationApiKeyRequest(label="other", key_type="routing"),
        user_id=log_env.user_id,
    )
    result = await request_costs(
        log_env.session,
        organizations,
        payload.model_copy(update={"api_key": other.api_key}),
    )
    assert result is not None and not result.data
    missing = await request_costs(
        log_env.session,
        organizations,
        payload.model_copy(
            update={"request_ids": [UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")]}
        ),
    )
    assert missing is not None and not missing.data
    assert missing.complete is False


async def test_prices_all_attempts_and_rejects_unknown_estimates(
    log_env: LogEnv,
) -> None:
    await log_env.service.record_request(
        log_env.session,
        env_payload(
            log_env,
            request_id=ID,
            billing_terminal_outcome="completed",
        ),
    )
    record = (await log_env.session.scalars(select(RoutingRequest))).one()
    attempt = record.billing_provider_attempts[0]
    failed_without_usage = {
        **attempt,
        "outcome": "provider_failed",
        "provider_input_tokens": 0,
        "provider_cache_read_tokens": 0,
        "provider_cache_write_tokens": 0,
        "provider_output_tokens": 0,
        "provider_input_cost_usd": None,
        "provider_cache_read_cost_usd": None,
        "provider_cache_write_cost_usd": None,
        "provider_output_cost_usd": None,
        "provider_cost_usd": None,
        "provider_pricing_known": False,
    }
    record.billing_provider_attempts = [
        failed_without_usage,
        {**attempt, "role": "fallback", "attempt": 1},
    ]
    assert Decimal(model_cost(record)) == Decimal("0.4")
    record.billing_provider_attempts = [
        attempt,
        {**attempt, "role": "fallback", "attempt": 1},
    ]
    assert Decimal(model_cost(record)) == Decimal("0.8")
    record.billing_provider_attempts = [{**attempt, "usage_estimated": True}]
    assert model_cost(record) is None
    record.billing_provider_attempts = [
        {
            **failed_without_usage,
            "provider_input_tokens": 5,
        },
        {**attempt, "role": "fallback", "attempt": 1},
    ]
    assert model_cost(record) is None
    record.billing_provider_attempts = [
        {**attempt, "provider_pricing_known": False, "provider_cost_usd": None}
    ]
    assert model_cost(record) is None
    record.billing_provider_attempts = None
    record.provider_pricing_known = False
    assert model_cost(record) is None


def test_payload_limits_and_uuid_validation() -> None:
    for ids in [[], ["not-uuid"], [ID] * 1001, [ID, ID]]:
        with pytest.raises(ValueError):
            RoutingRequestCostsPayload(api_key="key", request_ids=ids)

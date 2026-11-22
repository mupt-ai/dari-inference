from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from agent_host.application import (
    OrganizationAccessError,
    OrganizationService,
)
from agent_host.contracts import BootstrapUserRequest
from agent_host.db import ModelRouter, RoutingRequest

from routing_logs_test_support import (
    IR_REQUEST_METADATA,
    LogEnv,
    UnexpectedInvitationEmailSender,
    env_payload,
    log_env as log_env,
)


async def test_list_router_requests_returns_ir_observability_metadata(
    log_env: LogEnv,
) -> None:
    await log_env.service.record_request(log_env.session, env_payload(log_env))

    page = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
    )
    assert len(page.requests) == 1
    summary = page.requests[0]
    assert summary.request_metadata == IR_REQUEST_METADATA
    assert "message_roles" not in summary.request_metadata
    assert summary.stored_content.client_request is True


async def test_zdr_toggle_keeps_previously_stored_content(log_env: LogEnv) -> None:
    # ZDR is a write-time retention guarantee: requests logged before a router
    # toggles ZDR on were stored legitimately and keep serving as-is. Only
    # requests logged under ZDR store nothing.
    await log_env.service.record_request(log_env.session, env_payload(log_env))
    await log_env.session.execute(
        update(ModelRouter).where(ModelRouter.id == log_env.router_id).values(zdr=True)
    )

    page = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
    )
    summary = page.requests[0]
    assert summary.error_message is not None
    assert summary.selector is not None
    assert summary.selector.reason is not None
    assert summary.stored_content.client_request is True
    assert summary.stored_content.selector_output is True


async def test_router_request_endpoints_require_membership(log_env: LogEnv) -> None:
    await log_env.service.record_request(log_env.session, env_payload(log_env))
    organization_service = OrganizationService(
        invitation_email_sender=UnexpectedInvitationEmailSender(),
    )
    outsider = await organization_service.bootstrap_user(
        log_env.session,
        BootstrapUserRequest(
            supabase_user_id="sup_routing_logs_outsider",
            email="outsider@example.test",
            display_name="Outsider",
        ),
    )

    with pytest.raises(OrganizationAccessError):
        await log_env.router_service.list_router_requests(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            user_id=outsider.user_id,
        )


async def test_list_router_requests_pagination(log_env: LogEnv) -> None:
    ids = []
    base = datetime.now(tz=UTC)
    for index in range(3):
        result = await log_env.service.record_request(
            log_env.session,
            env_payload(log_env, request_id=f"chatcmpl-page-{index}"),
        )
        ids.append(result.id)
        # server_default=func.now() ties within the transaction; stagger
        # created_at so the ordering assertion is deterministic.
        await log_env.session.execute(
            update(RoutingRequest)
            .where(RoutingRequest.id == result.id)
            .values(created_at=base + timedelta(seconds=index))
        )

    first = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
        limit=2,
    )
    assert [request.id for request in first.requests] == [ids[2], ids[1]]
    assert first.next_offset == 2

    second = await log_env.router_service.list_router_requests(
        log_env.session,
        log_env.organization_id,
        log_env.router_id,
        user_id=log_env.user_id,
        limit=2,
        offset=first.next_offset,
    )
    assert [request.id for request in second.requests] == [ids[0]]
    assert second.next_offset is None

    with pytest.raises(ValueError):
        await log_env.router_service.list_router_requests(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            user_id=log_env.user_id,
            limit=0,
        )
    with pytest.raises(ValueError):
        await log_env.router_service.list_router_requests(
            log_env.session,
            log_env.organization_id,
            log_env.router_id,
            user_id=log_env.user_id,
            offset=-1,
        )

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Response
import pytest

from agent_host.application import (
    ModelRouterSummary,
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    RouterModelCatalogEntry,
    RouterModelCatalogGroup,
    RouterModelCost,
    RouterClientKeyConflictError,
    RouterRequestPage,
    RouterRequestStoredContentSummary,
    RouterRequestSummary,
)
from agent_host.contracts import (
    CreateRouterPayload,
    UpdateRouterPayload,
)
from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.routing import views as routing_views

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _org_context() -> OrganizationRouteAuthContext:
    return OrganizationRouteAuthContext(organization_id="org_123", user_id="user_123")


class FakeRouterService:
    def __init__(self, *, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        async def method(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, kwargs))
            if self.exc is not None:
                raise self.exc
            return self.result

        return method






def _router_summary(*, deleted: bool = False) -> ModelRouterSummary:
    return ModelRouterSummary(
        id="rtr_123",
        name="Router",
        client_key=None,
        is_default=False,
        coding_agents=(),
        enabled_models=("openai/gpt-5.6-sol",),
        model_providers={"openai/gpt-5.6-sol": "openai"},
        providers=("openai",),
        provider_key_sources={"openai": "managed"},
        provider_credential_ids={},
        provider_auth={},
        zdr=False,
        created_by_user_id="user_123",
        created_at=NOW,
        updated_at=NOW,
        deleted_at=NOW if deleted else None,
        primary_retries=3,
    )


async def _assert_http(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


def _request_summary(
    *, request_id: str = "rreq_123", stored: bool = True
) -> RouterRequestSummary:
    return RouterRequestSummary(
        id=request_id,
        request_id=f"attempt-{request_id}",
        client_request_id="caller-correlation-id",
        api_key_id="oak_123",
        attributed_user_id="usr_attributed",
        routing_strategy="dari",
        prefix_match_depth=None,
        prefix_warm_tokens=None,
        stream=False,
        zdr=False,
        status="completed",
        error_code=None,
        error_message=None,
        message_count=1,
        has_tools=False,
        request_metadata={},
        selected_model="openai/gpt-5.6-sol",
        selected_reasoning_effort="off",
        selected_provider="openai",
        provider_key_source="managed",
        selector=None,
        decision_details={},
        provider=None,
        stored_content=RouterRequestStoredContentSummary(
            client_request=stored,
            client_response=False,
            selector_prompt=False,
            selector_output=stored,
        ),
        client_request_format="interaction_request_v1" if stored else None,
        selector_latency_ms=None,
        provider_latency_ms=None,
        total_latency_ms=None,
        received_at=NOW,
        completed_at=None,
        created_at=NOW,
    )


@pytest.mark.asyncio
async def test_router_request_views_translate_successes_and_errors() -> None:
    page = RouterRequestPage(
        requests=(
            _request_summary(),
            _request_summary(request_id="rreq_456", stored=False),
        ),
        limit=2,
        offset=0,
        next_offset=2,
    )
    listed = await routing_views.list_router_requests(
        "rtr_123",
        limit=2,
        offset=0,
        session=object(),
        org=_org_context(),
        service=FakeRouterService(result=page),
    )
    assert listed.requests[0].request_id == "attempt-rreq_123"
    assert listed.requests[0].client_request_id == "caller-correlation-id"
    assert listed.requests[0].api_key_id == "oak_123"
    assert listed.requests[0].attributed_user_id == "usr_attributed"
    assert listed.next_offset == 2

    request_route_cases: list[
        tuple[str, tuple[Any, ...], list[tuple[Exception, int]]]
    ] = [
        (
            "list_router_requests",
            ("rtr_123",),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad page"), 400),
            ],
        ),
    ]
    for view_name, args, branches in request_route_cases:
        view = getattr(routing_views, view_name)
        for exc, status_code in branches:
            await _assert_http(
                view(
                    *args,
                    session=object(),
                    org=_org_context(),
                    service=FakeRouterService(exc=exc),
                ),
                status_code,
            )


@pytest.mark.asyncio
async def test_router_views_translate_successes_and_errors() -> None:
    summary = replace(
        _router_summary(),
        subscription_providers=("openai",),
        subscription_api_fallback_models=("openai/gpt-5.6-sol",),
        session_pinning=True,
        native_compaction=True,
    )
    payload = CreateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_key_sources={"openai": "managed"},
        subscription_providers=["openai"],
        subscription_api_fallback_models=["openai/gpt-5.6-sol"],
        session_pinning=True,
        native_compaction=True,
    )
    update_payload = UpdateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_key_sources={"openai": "managed"},
        session_pinning=True,
        native_compaction=True,
    )

    response = Response()
    create_service = FakeRouterService(result=summary)
    created = await routing_views.create_router(
        payload,
        response,
        session=object(),
        org=_org_context(),
        service=create_service,
    )
    listed = await routing_views.list_routers(
        session=object(),
        org=_org_context(),
        service=FakeRouterService(result=[summary]),
    )
    found = await routing_views.get_router(
        "rtr_123",
        session=object(),
        org=_org_context(),
        service=FakeRouterService(result=summary),
    )
    update_service = FakeRouterService(result=summary)
    updated = await routing_views.update_router(
        "rtr_123",
        update_payload,
        session=object(),
        org=_org_context(),
        service=update_service,
    )
    defaulted = await routing_views.set_default_router(
        "rtr_123",
        session=object(),
        org=_org_context(),
        service=FakeRouterService(result=summary),
    )
    deleted = await routing_views.delete_router(
        "rtr_123",
        session=object(),
        org=_org_context(),
        service=FakeRouterService(result=_router_summary(deleted=True)),
    )
    catalog = await routing_views.list_router_model_catalog(
        session=object(),
        org=_org_context(),
        service=FakeRouterService(
            result=(
                RouterModelCatalogGroup(
                    provider="openai",
                    provider_label="OpenAI",
                    models=(
                        RouterModelCatalogEntry(
                            id="openai/gpt-5.5",
                            provider="openai",
                            display_name="gpt-5.5",
                            cost=RouterModelCost(input=5, output=30),
                        ),
                    ),
                ),
            )
        ),
    )

    assert response.status_code == 201
    assert created.client_key is None
    assert created.provider_key_sources == {"openai": "managed"}
    assert created.provider_credential_ids == {}
    assert "evals" not in created.model_dump()
    assert created.routing_strategy == "dari"
    assert created.speculative_routing is True
    assert created.session_pinning is True
    assert created.native_compaction is True
    assert created.primary_retries == 3
    create_kwargs = create_service.calls[0][1]
    assert create_kwargs["session_pinning"] is True
    assert create_kwargs["native_compaction"] is True
    assert create_kwargs["subscription_providers"] == ["openai"]
    assert create_kwargs["subscription_api_fallback_models"] == ["openai/gpt-5.6-sol"]
    assert created.subscription_providers == ["openai"]
    assert created.subscription_api_fallback_models == ["openai/gpt-5.6-sol"]
    assert listed.routers[0].subscription_providers == ["openai"]
    assert listed.routers[0].id == "rtr_123"
    assert found.id == "rtr_123"
    assert updated.id == "rtr_123"
    assert defaulted.id == "rtr_123"
    assert deleted.deleted_at is not None
    assert catalog.groups[0].models[0].display_name == "gpt-5.5"

    route_cases: list[tuple[str, tuple[Any, ...], list[tuple[Exception, int]]]] = [
        (
            "list_routers",
            (),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "create_router",
            (payload, Response()),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (OrganizationCredentialNotFoundError("missing credential"), 400),
                (RouterClientKeyConflictError("duplicate client key"), 409),
                (ValueError("bad router"), 400),
            ],
        ),
        (
            "list_router_model_catalog",
            (),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "get_router",
            ("rtr_123",),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "update_router",
            ("rtr_123", update_payload),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (OrganizationCredentialNotFoundError("missing credential"), 400),
                (ValueError("bad router"), 400),
            ],
        ),
        (
            "set_default_router",
            ("rtr_123",),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "delete_router",
            ("rtr_123",),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
    ]
    for view_name, args, branches in route_cases:
        view = getattr(routing_views, view_name)
        for exc, status_code in branches:
            await _assert_http(
                view(
                    *args,
                    session=object(),
                    org=_org_context(),
                    service=FakeRouterService(exc=exc),
                ),
                status_code,
            )

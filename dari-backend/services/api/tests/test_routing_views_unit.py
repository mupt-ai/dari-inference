from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, Response
import pytest

from agent_host.application import (
    ModelRouterSummary,
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    PersonalSubscriptionUnavailableError,
    PublicEvalCatalogCard,
    PublicEvalCatalogScore,
    ResolvedModelRouter,
    ResolvedRouterEval,
    ResolvedRouterEvalScore,
    RouterModelCatalogEntry,
    RouterModelCatalogGroup,
    RouterModelCost,
    RouterClientKeyConflictError,
    RouterRequestClientPayload,
    RouterRequestPage,
    RouterRequestStoredContentSummary,
    RouterRequestSummary,
)
from agent_host.application.routing_model_catalog import RouterModelExecutionConfig
from agent_host.contracts import (
    CreateRouterPayload,
    ResolveRouterPayload,
    UpdateRouterPayload,
)
from agent_host.execution import SubscriptionOAuthProviderError
from app.dependencies import OrganizationRouteAuthContext
from app.routes.internal import routing as internal_routing_views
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


class FakeCostEventService:
    def __init__(
        self, *, credit_exhausted: bool = False, autorouting_allowed: bool = True
    ) -> None:
        self.credit_exhausted = credit_exhausted
        self.autorouting_allowed = autorouting_allowed
        self.calls = 0

    async def is_organization_credit_exhausted(self, *args: Any, **kwargs: Any) -> bool:
        self.calls += 1
        return self.credit_exhausted

    async def is_organization_autorouting_allowed(
        self, *args: Any, **kwargs: Any
    ) -> bool:
        return self.autorouting_allowed


class FakeEvalService:
    def __init__(self, cards: tuple[PublicEvalCatalogCard, ...]) -> None:
        self.cards = cards
        self.model_ids: tuple[str, ...] | None = None

    async def resolve_public_catalog(
        self,
        session: object,
        *,
        model_configs: dict[str, RouterModelExecutionConfig],
    ) -> tuple[PublicEvalCatalogCard, ...]:
        self.model_ids = tuple(model_configs)
        return self.cards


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
    assert listed.requests[0].client_request_url == (
        "/v1/organizations/org_123/routers/rtr_123/requests/rreq_123/client-request"
    )
    assert listed.requests[0].selector_output_url == (
        "/v1/organizations/org_123/routers/rtr_123/requests/rreq_123/selector-output"
    )
    assert listed.requests[1].client_request_url is None
    assert listed.requests[1].selector_output_url is None
    assert listed.requests[0].request_id == "attempt-rreq_123"
    assert listed.requests[0].client_request_id == "caller-correlation-id"
    assert listed.requests[0].api_key_id == "oak_123"
    assert listed.requests[0].attributed_user_id == "usr_attributed"
    assert listed.next_offset == 2

    async def _chunks() -> Any:
        yield b'{"model":'
        yield b'"x"}'

    streamed = await routing_views.get_router_request_client_payload(
        "rtr_123",
        "rreq_123",
        session=object(),
        org=_org_context(),
        service=FakeRouterService(
            result=RouterRequestClientPayload(
                content_type="application/json",
                chunks=_chunks(),
                request_format="interaction_request_v1",
            )
        ),
    )
    assert streamed.media_type == "application/json"
    assert streamed.headers["cache-control"] == "no-store"
    assert streamed.headers["x-dari-request-format"] == "interaction_request_v1"
    body = b"".join([chunk async for chunk in streamed.body_iterator])
    assert body == b'{"model":"x"}'

    async def _trace_chunks() -> Any:
        yield b"<think>cheap model suffices</think>"
        yield b'{"action":"A"}'

    traced = await routing_views.get_router_request_selector_output(
        "rtr_123",
        "rreq_123",
        session=object(),
        org=_org_context(),
        service=FakeRouterService(
            result=RouterRequestClientPayload(
                content_type="text/plain; charset=utf-8", chunks=_trace_chunks()
            )
        ),
    )
    assert traced.media_type == "text/plain; charset=utf-8"
    assert traced.headers["cache-control"] == "no-store"
    trace_body = b"".join([chunk async for chunk in traced.body_iterator])
    assert trace_body == b'<think>cheap model suffices</think>{"action":"A"}'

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
        (
            "get_router_request_client_payload",
            ("rtr_123", "rreq_123"),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "get_router_request_selector_output",
            ("rtr_123", "rreq_123"),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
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
        # Released CLIs still send the removed model fallback switches.
        model_fallback_enabled=False,
        fallback_requires_different_provider=False,
        session_pinning=True,
        native_compaction=True,
    )
    update_payload = UpdateRouterPayload(
        name="Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_key_sources={"openai": "managed"},
        model_fallback_enabled=True,
        fallback_requires_different_provider=True,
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
    assert "model_fallback_enabled" not in created.model_dump()
    assert "fallback_requires_different_provider" not in created.model_dump()
    create_kwargs = create_service.calls[0][1]
    # The removed model fallback switches are accepted but never forwarded.
    assert "model_fallback_enabled" not in create_kwargs
    assert "fallback_requires_different_provider" not in create_kwargs
    update_kwargs = update_service.calls[0][1]
    assert "model_fallback_enabled" not in update_kwargs
    assert "fallback_requires_different_provider" not in update_kwargs
    assert create_kwargs["session_pinning"] is True
    assert create_kwargs["native_compaction"] is True
    assert create_kwargs["subscription_providers"] == ["openai"]
    assert create_kwargs["subscription_api_fallback_models"] == ["openai/gpt-5.6-sol"]
    assert create_kwargs["personal_oauth_enabled"] is None
    assert created.subscription_providers == ["openai"]
    assert created.subscription_api_fallback_models == ["openai/gpt-5.6-sol"]
    assert created.personal_oauth_enabled is True
    assert created.personal_oauth_fallback_enabled is True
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


@pytest.mark.asyncio
async def test_internal_routing_view_translates_resolution_edges() -> None:
    payload = ResolveRouterPayload(api_key="dak_router")
    settings = SimpleNamespace(routing_internal_token="internal-token")
    resolved = ResolvedModelRouter(
        router_id="rtr_123",
        organization_id="org_123",
        api_key_id="oak_123",
        attributed_user_id="usr_attributed",
        enabled_models=("openai/gpt-5.6-sol",),
        provider_keys={"openai": "sk-managed"},
        provider_auth={},
        provider_key_sources={"openai": "managed"},
        zdr=False,
        session_pinning=True,
        native_compaction=True,
        primary_retries=2,
        eval_score_imputation=False,
        routing_strategy="dari",
        model_prices={"openai/gpt-5.6-sol": RouterModelCost(input=0.4, output=1.6)},
        model_configs={
            "openai/gpt-5.6-sol": RouterModelExecutionConfig(
                provider="openai",
                native_model_id="gpt-4.1-mini",
                api="openai-responses",
                base_url="https://api.openai.com/v1",
                context_window=1_000_000,
                cost=RouterModelCost(input=0.4, output=1.6),
                supported_thinking_levels=("off",),
                average_output_tokens={"off": 1200},
                supports_managed_key=True,
            )
        },
        evals=(
            ResolvedRouterEval(
                id="evl_123",
                name="SWE-bench Verified",
                description="Benchmark scores.",
                min_score=0,
                max_score=100,
                scores=(
                    ResolvedRouterEvalScore(
                        model_id="openai/gpt-5.6-sol",
                        score=87.0,
                        notes="strong run",
                    ),
                ),
            ),
        ),
    )

    class ResolveSession:
        commits = 0

        def __init__(self) -> None:
            self.info: dict[str, object] = {}

        async def commit(self) -> None:
            self.commits += 1

    session = ResolveSession()
    router_service = FakeRouterService(result=resolved)
    response = await internal_routing_views.resolve_model_router(
        "rtr_123",
        payload,
        internal_token="internal-token",
        settings=settings,
        session=session,
        service=router_service,
        cost_event_service=FakeCostEventService(),
    )
    assert session.commits == 1
    assert response.provider_key_sources == {"openai": "managed"}
    assert response.api_key_id == "oak_123"
    assert response.attributed_user_id == "usr_attributed"
    assert response.speculative_routing is True
    assert response.session_pinning is True
    assert response.native_compaction is True
    assert response.primary_retries == 2
    assert "model_fallback_enabled" not in response.model_dump()
    assert response.credit_exhausted is False
    assert response.autorouting_enabled is True
    assert router_service.calls == [
        (
            "resolve_router",
            {
                "router_id": "rtr_123",
                "plaintext_api_key": "dak_router",
                "prefix_hashes": None,
                "conversation_id": None,
                "client_harness": None,
            },
        )
    ]

    exhausted = await internal_routing_views.resolve_model_router(
        "rtr_123",
        payload,
        internal_token="internal-token",
        settings=settings,
        session=session,
        service=FakeRouterService(result=resolved),
        cost_event_service=FakeCostEventService(credit_exhausted=True),
    )
    assert exhausted.credit_exhausted is True

    gateway = await internal_routing_views.resolve_model_router(
        "rtr_123",
        payload,
        internal_token="internal-token",
        settings=settings,
        session=session,
        service=FakeRouterService(result=resolved),
        cost_event_service=FakeCostEventService(autorouting_allowed=False),
    )
    assert gateway.autorouting_enabled is False

    catalog_service = FakeEvalService(
        (
            PublicEvalCatalogCard(
                id="evl_public_test",
                name="Public Test",
                description="Routing benchmark description.",
                min_score=0,
                max_score=100,
                source_id="test",
                source_name="Test",
                source_url="https://example.test",
                harness="Test harness",
                updated_at=NOW,
                scores=(
                    PublicEvalCatalogScore(
                        model_id="openai/gpt-5.6-sol",
                        score=80,
                        notes="upstream row",
                        thinking_level="off",
                        source_row_name="GPT Mini",
                        source_date=None,
                        last_synced_at=None,
                        sample_count=None,
                        cost_per_task_usd=0.42,
                    ),
                ),
            ),
        )
    )
    experiment_resolve = await internal_routing_views.resolve_model_router(
        "rtr_123",
        ResolveRouterPayload(
            api_key="dak_router",
            include_public_eval_catalog=True,
        ),
        internal_token="internal-token",
        settings=settings,
        session=session,
        service=FakeRouterService(result=resolved),
        eval_service=catalog_service,
        cost_event_service=FakeCostEventService(),
    )
    assert catalog_service.model_ids == ("openai/gpt-5.6-sol",)
    assert experiment_resolve.public_eval_catalog is not None
    assert experiment_resolve.public_eval_catalog[0].description == (
        "Routing benchmark description."
    )
    assert experiment_resolve.public_eval_catalog[0].scores[0].cost_per_task_usd == 0.42

    catalog_service.model_ids = None
    imputation_resolve = await internal_routing_views.resolve_model_router(
        "rtr_123",
        ResolveRouterPayload(api_key="dak_router"),
        internal_token="internal-token",
        settings=settings,
        session=session,
        service=FakeRouterService(result=replace(resolved, eval_score_imputation=True)),
        eval_service=catalog_service,
        cost_event_service=FakeCostEventService(),
    )
    assert catalog_service.model_ids == ("openai/gpt-5.6-sol",)
    assert imputation_resolve.eval_score_imputation is True
    assert imputation_resolve.public_eval_catalog is not None

    empty_catalog_service = FakeEvalService(catalog_service.cards)
    empty_imputation_resolve = await internal_routing_views.resolve_model_router(
        "rtr_123",
        ResolveRouterPayload(api_key="dak_router"),
        internal_token="internal-token",
        settings=settings,
        session=session,
        service=FakeRouterService(
            result=replace(resolved, eval_score_imputation=True, evals=())
        ),
        eval_service=empty_catalog_service,
        cost_event_service=FakeCostEventService(),
    )
    assert empty_catalog_service.model_ids is None
    assert empty_imputation_resolve.public_eval_catalog is None

    assert "source_kind" not in response.evals[0].model_dump()
    assert "source_kind" not in experiment_resolve.public_eval_catalog[0].model_dump()
    assert "synced" not in experiment_resolve.public_eval_catalog[0].model_dump()
    assert response.evals[0].scores[0].score == 87.0
    assert response.routing_strategy == "dari"
    assert response.model_prices["openai/gpt-5.6-sol"].input == 0.4
    assert response.model_prices["openai/gpt-5.6-sol"].output == 1.6
    assert response.model_configs["openai/gpt-5.6-sol"].average_output_tokens == {
        "off": 1200
    }

    await _assert_http(
        internal_routing_views.resolve_model_router(
            "rtr_123",
            payload,
            internal_token="internal-token",
            settings=SimpleNamespace(routing_internal_token=None),
            session=object(),
            service=FakeRouterService(result=resolved),
            cost_event_service=FakeCostEventService(),
        ),
        503,
    )
    await _assert_http(
        internal_routing_views.resolve_model_router(
            "rtr_123",
            payload,
            internal_token="wrong-token",
            settings=settings,
            session=object(),
            service=FakeRouterService(result=resolved),
            cost_event_service=FakeCostEventService(),
        ),
        401,
    )
    await _assert_http(
        internal_routing_views.resolve_model_router(
            "rtr_123",
            payload,
            internal_token="internal-token",
            settings=settings,
            session=ResolveSession(),
            service=FakeRouterService(result=None),
            cost_event_service=FakeCostEventService(),
        ),
        401,
    )
    for exc in (
        ValueError("managed key missing"),
        OrganizationCredentialNotFoundError("selected credential missing"),
        OrganizationNotFoundError("organization missing"),
        RuntimeError("OAuth refresh is not configured"),
        SubscriptionOAuthProviderError("OAuth provider unavailable"),
    ):
        await _assert_http(
            internal_routing_views.resolve_model_router(
                "rtr_123",
                payload,
                internal_token="internal-token",
                settings=settings,
                session=ResolveSession(),
                service=FakeRouterService(exc=exc),
                cost_event_service=FakeCostEventService(),
            ),
            503,
        )

    # Refresh rotation is irreversible at the provider. Persist the replacement
    # even if later resolve work rejects another credential or raises unexpectedly.
    for error in (ValueError("later credential invalid"), KeyError("later eval")):
        refreshed_session = ResolveSession()

        class RefreshThenFail:
            async def resolve_router(self, session, **kwargs):
                await session.info["organization_credential_refresh_commit"]()
                raise error

        with pytest.raises((HTTPException, KeyError)):
            await internal_routing_views.resolve_model_router(
                "rtr_123",
                payload,
                internal_token="internal-token",
                settings=settings,
                session=refreshed_session,
                service=RefreshThenFail(),
                cost_event_service=FakeCostEventService(),
            )
        assert refreshed_session.commits == 1
        assert "organization_credential_refresh_commit" not in refreshed_session.info

    subscription_error = PersonalSubscriptionUnavailableError(
        "Reconnect your Anthropic subscription."
    )
    with pytest.raises(HTTPException) as exc_info:
        await internal_routing_views.resolve_model_router(
            "rtr_123",
            payload,
            internal_token="internal-token",
            settings=settings,
            session=ResolveSession(),
            service=FakeRouterService(exc=subscription_error),
            cost_event_service=FakeCostEventService(),
        )
    assert exc_info.value.status_code == 424
    assert exc_info.value.detail == {
        "code": "personal_subscription_unavailable",
        "message": "Reconnect your Anthropic subscription.",
    }

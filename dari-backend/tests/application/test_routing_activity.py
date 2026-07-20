from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationAccessError,
    OrganizationPermissionError,
    OrganizationService,
    RoutingActivityFilters,
    RoutingActivityService,
)
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import (
    BootstrapUserRequest,
    CreateOrganizationApiKeyRequest,
)
from agent_host.db import (
    OrganizationApiKey,
    OrganizationMembership,
    RoutingRequest,
    metadata,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import InMemoryObjectStore, InsecureTestCredentialCipher


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


class ActivityEnv:
    def __init__(
        self,
        *,
        session: AsyncSession,
        service: RoutingActivityService,
        organization_service: OrganizationService,
        organization_id: str,
        other_organization_id: str,
        router_id: str,
        user_id: str,
        assigned_key_id: str,
        shared_key_id: str,
    ) -> None:
        self.session = session
        self.service = service
        self.organization_service = organization_service
        self.organization_id = organization_id
        self.other_organization_id = other_organization_id
        self.router_id = router_id
        self.user_id = user_id
        self.assigned_key_id = assigned_key_id
        self.shared_key_id = shared_key_id


@pytest.fixture
async def activity_env() -> AsyncIterator[ActivityEnv]:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    router_service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        object_store=InMemoryObjectStore(),
    )
    async with session_factory() as session:
        owner = await organization_service.bootstrap_user(
            session,
            BootstrapUserRequest(
                supabase_user_id="sup_activity_owner",
                email="activity-owner@example.test",
                display_name="Activity Owner",
            ),
        )
        organization_id = owner.organizations[0].id
        router = await router_service.create_router(
            session,
            organization_id,
            user_id=owner.user_id,
            name="Activity Router",
            enabled_models=["openai/gpt-4.1-mini"],
            provider_keys={"openai": "sk-openai"},
        )
        assigned_key = await organization_service.create_api_key(
            session,
            organization_id,
            CreateOrganizationApiKeyRequest(
                label="Owner Codex",
                key_type="routing",
            ),
            user_id=owner.user_id,
        )
        shared_key = await organization_service.create_api_key(
            session,
            organization_id,
            CreateOrganizationApiKeyRequest(
                label="Support Shared",
                key_type="routing",
            ),
            user_id=owner.user_id,
        )
        shared_record = await session.get(
            OrganizationApiKey,
            shared_key.metadata.id,
        )
        assert shared_record is not None
        shared_record.attributed_to_user_id = None
        other_owner = await organization_service.bootstrap_user(
            session,
            BootstrapUserRequest(
                supabase_user_id="sup_activity_other",
                email="activity-other@example.test",
                display_name="Other Owner",
            ),
        )
        await session.commit()
        yield ActivityEnv(
            session=session,
            service=RoutingActivityService(),
            organization_service=organization_service,
            organization_id=organization_id,
            other_organization_id=other_owner.organizations[0].id,
            router_id=router.id,
            user_id=owner.user_id,
            assigned_key_id=assigned_key.metadata.id,
            shared_key_id=shared_key.metadata.id,
        )
    await engine.dispose()


def _request(
    env: ActivityEnv,
    *,
    suffix: str,
    received_at: datetime,
    organization_id: str | None = None,
    source_protocol: str = "openai_chat",
    request_kind: str | None = "user_message",
    api_key_id: str | None = None,
    attributed_user_id: str | None = None,
    status: str = "completed",
    model: str | None = "openai/gpt-4.1-mini",
    provider: str | None = "openai",
    input_tokens: int | None = 0,
    cache_read_tokens: int | None = 0,
    cache_write_tokens: int | None = 0,
    output_tokens: int | None = 0,
    total_tokens: int | None = 0,
    cost: str | None = "0",
    pricing_known: bool | None = True,
    prefix_warm_tokens: int | None = None,
    selector_input_tokens: int | None = None,
    selector_total_cost_usd: str | None = None,
) -> RoutingRequest:
    return RoutingRequest(
        id=f"rr_{suffix}",
        organization_id=organization_id or env.organization_id,
        router_id=env.router_id if organization_id is None else None,
        api_key_id=api_key_id,
        attributed_user_id=attributed_user_id,
        request_id=f"request-{suffix}",
        source_protocol=source_protocol,
        request_kind=request_kind,
        conversation_id=f"conversation-{suffix}",
        prefix_warm_tokens=prefix_warm_tokens,
        stream=False,
        zdr=False,
        status=status,
        message_count=1,
        has_tools=request_kind == "tool_continuation",
        selected_model=model,
        selected_provider=provider,
        provider_input_tokens=input_tokens,
        provider_cache_read_tokens=cache_read_tokens,
        provider_cache_write_tokens=cache_write_tokens,
        provider_output_tokens=output_tokens,
        provider_total_tokens=total_tokens,
        provider_total_cost_usd=Decimal(cost) if cost is not None else None,
        provider_pricing_known=pricing_known,
        selector_input_tokens=selector_input_tokens,
        selector_total_cost_usd=(
            Decimal(selector_total_cost_usd)
            if selector_total_cost_usd is not None
            else None
        ),
        received_at=received_at,
        completed_at=received_at + timedelta(seconds=1),
    )


async def _seed_activity(env: ActivityEnv) -> tuple[datetime, datetime]:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    end = start + timedelta(hours=4)
    env.session.add_all(
        [
            _request(
                env,
                suffix="assigned-user",
                received_at=start + timedelta(minutes=15),
                api_key_id=env.assigned_key_id,
                attributed_user_id=env.user_id,
                input_tokens=100,
                cache_read_tokens=900,
                output_tokens=50,
                total_tokens=1050,
                cost="0.0010",
                prefix_warm_tokens=900,
                selector_input_tokens=999_999,
                selector_total_cost_usd="42",
            ),
            _request(
                env,
                suffix="assigned-tool",
                received_at=start + timedelta(minutes=20),
                request_kind="tool_continuation",
                api_key_id=env.assigned_key_id,
                attributed_user_id=env.user_id,
                input_tokens=25,
                cache_read_tokens=975,
                output_tokens=20,
                total_tokens=1020,
                cost="0.0008",
                prefix_warm_tokens=900,
            ),
            _request(
                env,
                suffix="shared-unknown-price",
                received_at=start + timedelta(hours=1, minutes=10),
                api_key_id=env.shared_key_id,
                model="anthropic/claude-sonnet-4-6",
                provider="anthropic",
                input_tokens=500,
                cache_write_tokens=200,
                output_tokens=100,
                total_tokens=800,
                cost=None,
                pricing_known=False,
                prefix_warm_tokens=300,
            ),
            _request(
                env,
                suffix="selector-error",
                received_at=start + timedelta(hours=2),
                api_key_id=None,
                status="selector_error",
                model=None,
                provider=None,
                input_tokens=None,
                cache_read_tokens=None,
                cache_write_tokens=None,
                output_tokens=None,
                total_tokens=None,
                cost=None,
                pricing_known=False,
            ),
            _request(
                env,
                suffix="responses-excluded",
                received_at=start + timedelta(minutes=25),
                source_protocol="openai_responses",
                api_key_id=env.assigned_key_id,
                attributed_user_id=env.user_id,
                total_tokens=999999,
                cost="99",
            ),
            _request(
                env,
                suffix="other-org-excluded",
                received_at=start + timedelta(minutes=30),
                organization_id=env.other_organization_id,
                total_tokens=999999,
                cost="99",
            ),
            _request(
                env,
                suffix="end-boundary-excluded",
                received_at=end,
                api_key_id=env.assigned_key_id,
                attributed_user_id=env.user_id,
                total_tokens=999999,
                cost="99",
            ),
        ]
    )
    await env.session.commit()
    return start, end


@pytest.mark.asyncio
async def test_overview_aggregates_provider_activity_without_selector_cost(
    activity_env: ActivityEnv,
) -> None:
    start, end = await _seed_activity(activity_env)

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
        ),
    )

    assert overview.summary.messages_sent == 3
    assert overview.summary.model_steps == 4
    assert overview.summary.provider_input_tokens == 625
    assert overview.summary.provider_cache_read_tokens == 1875
    assert overview.summary.provider_cache_write_tokens == 200
    assert overview.summary.provider_output_tokens == 170
    assert overview.summary.provider_total_tokens == 2870
    assert Decimal(overview.summary.provider_spend_usd or "0") == Decimal("0.0018")
    assert overview.summary.priced_model_steps == 2
    assert overview.summary.unpriced_model_steps == 1
    assert overview.summary.predicted_warm_requests == 3
    assert overview.summary.predicted_warm_without_cache_read == 1

    assert [point.bucket_start for point in overview.series] == [
        start,
        start + timedelta(hours=1),
        start + timedelta(hours=2),
    ]
    assert [(item.model, item.model_steps) for item in overview.model_mix] == [
        ("openai/gpt-4.1-mini", 2),
        ("anthropic/claude-sonnet-4-6", 1),
        ("selector-unresolved", 1),
    ]

    keys = {key.api_key_id: key for key in overview.top_api_keys}
    assert keys[activity_env.assigned_key_id].label == "Owner Codex"
    assert keys[activity_env.assigned_key_id].assigned_user_name == "Activity Owner"
    assert keys[activity_env.assigned_key_id].messages_sent == 1
    assert keys[activity_env.assigned_key_id].model_steps == 2
    assert keys[activity_env.shared_key_id].assigned_user_id is None
    assert keys[activity_env.shared_key_id].messages_sent == 1
    assert keys[None].label == "Unattributed"

    options = overview.filter_options
    assert [(item.id, item.name) for item in options.routers] == [
        (activity_env.router_id, "Activity Router")
    ]
    assert {item.id for item in options.api_keys} == {
        activity_env.assigned_key_id,
        activity_env.shared_key_id,
    }
    assert [(item.id, item.name) for item in options.users] == [
        (activity_env.user_id, "Activity Owner")
    ]
    assert options.providers == ("anthropic", "openai")


@pytest.mark.asyncio
async def test_overview_applies_model_identity_provider_and_status_filters(
    activity_env: ActivityEnv,
) -> None:
    start, end = await _seed_activity(activity_env)

    assigned = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            user_ids=(activity_env.user_id,),
            models=("openai/gpt-4.1-mini",),
            provider="openai",
            status="completed",
        ),
    )
    assert assigned.summary.messages_sent == 1
    assert assigned.summary.model_steps == 2
    assert assigned.summary.provider_total_tokens == 2070

    unresolved = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            models=("selector-unresolved",),
            status="selector_error",
        ),
    )
    assert unresolved.summary.messages_sent == 1
    assert unresolved.summary.model_steps == 1
    assert unresolved.summary.provider_spend_usd is None


@pytest.mark.asyncio
async def test_overview_uses_request_time_user_attribution_after_key_reassignment(
    activity_env: ActivityEnv,
) -> None:
    start, end = await _seed_activity(activity_env)
    key = await activity_env.session.get(
        OrganizationApiKey,
        activity_env.assigned_key_id,
    )
    assert key is not None
    key.attributed_to_user_id = None
    await activity_env.session.commit()

    overview = await activity_env.service.overview(
        activity_env.session,
        activity_env.organization_id,
        user_id=activity_env.user_id,
        filters=RoutingActivityFilters(
            start=start,
            end=end,
            bucket_seconds=1800,
            user_ids=(activity_env.user_id,),
        ),
    )

    assert overview.summary.model_steps == 2
    assigned = next(
        item
        for item in overview.top_api_keys
        if item.api_key_id == activity_env.assigned_key_id
    )
    assert assigned.assigned_user_id == activity_env.user_id
    assert assigned.assigned_user_name == "Activity Owner"
    assert [user.id for user in overview.filter_options.users] == [activity_env.user_id]
    key_option = next(
        item
        for item in overview.filter_options.api_keys
        if item.id == activity_env.assigned_key_id
    )
    assert key_option.assigned_user_id is None


@pytest.mark.asyncio
async def test_overview_rejects_invalid_ranges_and_nonmembers(
    activity_env: ActivityEnv,
) -> None:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    with pytest.raises(ValueError, match="later"):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityFilters(
                start=start,
                end=start,
                bucket_seconds=3600,
            ),
        )
    with pytest.raises(ValueError, match="bucket"):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityFilters(
                start=start,
                end=start + timedelta(hours=1),
                bucket_seconds=123,
            ),
        )
    with pytest.raises(OrganizationAccessError):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id="usr_not_a_member",
            filters=RoutingActivityFilters(
                start=start,
                end=start + timedelta(hours=1),
                bucket_seconds=3600,
            ),
        )

    membership = (
        await activity_env.session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == activity_env.organization_id,
                OrganizationMembership.user_id == activity_env.user_id,
            )
        )
    ).scalar_one()
    membership.role = OrganizationRole.MEMBER
    await activity_env.session.commit()
    with pytest.raises(OrganizationPermissionError):
        await activity_env.service.overview(
            activity_env.session,
            activity_env.organization_id,
            user_id=activity_env.user_id,
            filters=RoutingActivityFilters(
                start=start,
                end=start + timedelta(hours=1),
                bucket_seconds=3600,
            ),
        )

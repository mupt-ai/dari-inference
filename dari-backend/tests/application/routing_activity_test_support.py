from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationService,
    RoutingActivityService,
)
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import (
    BootstrapUserRequest,
    CreateOrganizationApiKeyRequest,
)
from agent_host.db import (
    OrganizationApiKey,
    RoutingRequest,
    RoutingToolSkillEvent,
    metadata,
)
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
        router_service: ModelRouterService,
        organization_id: str,
        other_organization_id: str,
        router_id: str,
        user_id: str,
        other_user_id: str,
        assigned_key_id: str,
        shared_key_id: str,
    ) -> None:
        self.session = session
        self.service = service
        self.organization_service = organization_service
        self.router_service = router_service
        self.organization_id = organization_id
        self.other_organization_id = other_organization_id
        self.router_id = router_id
        self.user_id = user_id
        self.other_user_id = other_user_id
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
            enabled_models=["openai/gpt-5.6-sol"],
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
            router_service=router_service,
            organization_id=organization_id,
            other_organization_id=other_owner.organizations[0].id,
            router_id=router.id,
            user_id=owner.user_id,
            other_user_id=other_owner.user_id,
            assigned_key_id=assigned_key.metadata.id,
            shared_key_id=shared_key.metadata.id,
        )
    await engine.dispose()


def make_request(
    env: ActivityEnv,
    *,
    suffix: str,
    received_at: datetime,
    organization_id: str | None = None,
    router_id: str | None = None,
    source_protocol: str | None = "openai_chat",
    request_kind: str | None = "user_message",
    api_key_id: str | None = None,
    attributed_user_id: str | None = None,
    status: str = "completed",
    model: str | None = "openai/gpt-5.6-sol",
    thinking_level: str | None = None,
    model_switched: bool = False,
    provider: str | None = "openai",
    provider_key_source: str | None = None,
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
    benchmark_replay_cost_usd: str | None = None,
    benchmark_model_id: str | None = None,
    conversation_id: str | None = None,
    agent_session_id: str | None = None,
    has_conversation: bool = True,
    provider_latency_ms: int | None = None,
    total_latency_ms: int | None = None,
    zdr: bool = False,
) -> RoutingRequest:
    return RoutingRequest(
        id=f"rr_{suffix}",
        organization_id=organization_id or env.organization_id,
        router_id=(router_id or env.router_id) if organization_id is None else None,
        api_key_id=api_key_id,
        attributed_user_id=attributed_user_id,
        request_id=f"request-{suffix}",
        source_protocol=source_protocol,
        request_kind=request_kind,
        conversation_id=(
            conversation_id
            if conversation_id is not None
            else (f"conversation-{suffix}" if has_conversation else None)
        ),
        agent_session_id=agent_session_id,
        prefix_warm_tokens=prefix_warm_tokens,
        stream=False,
        zdr=zdr,
        status=status,
        message_count=1,
        has_tools=request_kind == "tool_continuation",
        selected_model=model,
        decision_details=(
            {"selected_reasoning_effort": thinking_level}
            if thinking_level is not None
            else None
        ),
        model_switched=model_switched,
        selected_provider=provider,
        provider_key_source=provider_key_source,
        provider_input_tokens=input_tokens,
        provider_cache_read_tokens=cache_read_tokens,
        provider_cache_write_tokens=cache_write_tokens,
        provider_output_tokens=output_tokens,
        provider_total_tokens=total_tokens,
        provider_total_cost_usd=Decimal(cost) if cost is not None else None,
        provider_pricing_known=pricing_known,
        provider_latency_ms=provider_latency_ms,
        total_latency_ms=total_latency_ms,
        selector_input_tokens=selector_input_tokens,
        selector_total_cost_usd=(
            Decimal(selector_total_cost_usd)
            if selector_total_cost_usd is not None
            else None
        ),
        benchmark_replay_cost_usd=(
            Decimal(benchmark_replay_cost_usd)
            if benchmark_replay_cost_usd is not None
            else None
        ),
        benchmark_model_id=benchmark_model_id,
        received_at=received_at,
        completed_at=received_at + timedelta(seconds=1),
    )


def make_tool_skill_event(
    *,
    suffix: str,
    request_suffix: str,
    ordinal: int,
    event_type: str,
    capability_id: str,
    observed_name: str | None = None,
    skill_version: str | None = None,
    evidence_source: str = "model_tool_call",
) -> RoutingToolSkillEvent:
    return RoutingToolSkillEvent(
        id=f"rtse_{suffix}",
        routing_request_id=f"rr_{request_suffix}",
        event_type=event_type,
        capability_id=capability_id,
        observed_name=observed_name or capability_id,
        skill_version=skill_version,
        evidence_source=evidence_source,
        ordinal=ordinal,
    )


async def seed_activity(env: ActivityEnv) -> tuple[datetime, datetime]:
    start = datetime(2026, 7, 14, tzinfo=UTC)
    end = start + timedelta(hours=4)
    env.session.add_all(
        [
            make_request(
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
                conversation_id="conversation-assigned",
            ),
            make_request(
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
                conversation_id="conversation-assigned",
            ),
            make_request(
                env,
                suffix="shared-unknown-price",
                received_at=start + timedelta(hours=1, minutes=10),
                api_key_id=env.shared_key_id,
                model="anthropic/claude-fable-5",
                provider="anthropic",
                input_tokens=500,
                cache_write_tokens=200,
                output_tokens=100,
                total_tokens=800,
                cost=None,
                pricing_known=False,
                prefix_warm_tokens=300,
            ),
            make_request(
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
            make_request(
                env,
                suffix="responses-observed",
                received_at=start + timedelta(minutes=25),
                source_protocol="openai_responses",
                api_key_id=env.assigned_key_id,
                attributed_user_id=env.user_id,
                model="openai/gpt-5.5",
                input_tokens=75,
                cache_read_tokens=25,
                output_tokens=10,
                total_tokens=110,
                cost="0.0002",
            ),
            make_request(
                env,
                suffix="messages-observed",
                received_at=start + timedelta(minutes=35),
                source_protocol="anthropic_messages",
                api_key_id=env.shared_key_id,
                model="anthropic/claude-haiku-4-5",
                provider="anthropic",
                input_tokens=60,
                cache_read_tokens=40,
                output_tokens=20,
                total_tokens=120,
                cost="0.0003",
            ),
            make_request(
                env,
                suffix="other-org-excluded",
                received_at=start + timedelta(minutes=30),
                organization_id=env.other_organization_id,
                total_tokens=999999,
                cost="99",
            ),
            make_request(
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

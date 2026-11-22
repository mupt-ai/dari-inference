from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationService, RoutingRequestLogService
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import (
    BootstrapUserRequest,
    CreateOrganizationApiKeyRequest,
    RoutingPrefixEntryIngest,
    RoutingProviderCallIngest,
    RoutingRequestIngestPayload,
    RoutingSelectorCandidateIngest,
    RoutingSelectorIngest,
    RoutingSelectorIngestEval,
    RoutingGitEventIngest,
    RoutingToolResultObservationIngest,
    RoutingToolSkillEventIngest,
    RoutingUsageIngest,
)
from agent_host.db import metadata
from agent_host.execution import InMemoryObjectStore, InsecureTestCredentialCipher

BUCKET = "test-routing-logs"
PREFIX_HASH = "a" * 64
TOUCHED_HASH = "b" * 64
IR_REQUEST_METADATA = {
    "schema_version": 1,
    "item_counts": {
        "total": 3,
        "message": 3,
        "reasoning": 0,
        "tool_call": 0,
        "tool_result": 0,
        "hosted_tool_call": 0,
        "hosted_tool_result": 0,
    },
    "message_role_counts": {
        "system": 1,
        "developer": 0,
        "user": 1,
        "assistant": 1,
    },
    "tool_call_counts": {"function": 0, "custom": 0, "hosted": 0},
    "declared_tool_counts": {
        "total": 0,
        "function": 0,
        "custom": 0,
        "hosted": 0,
    },
    "item_content_modality_counts": {"text": 3, "image": 0},
    "continuation_state_counts": {
        "total": 0,
        "openai_reasoning": 0,
        "anthropic_thinking": 0,
        "anthropic_redacted_thinking": 0,
        "google_thought_signatures": 0,
    },
    "instructions_present": True,
    "reasoning_history_present": False,
    "prompt_cache_key_present": False,
    "user_present": False,
    "controls": {},
}
BLOB_KINDS = (
    "client_request",
    "client_response",
    "selector_prompt",
    "selector_output",
)


class UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


async def build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, session_factory


async def bootstrap_org_and_router(
    session: AsyncSession,
) -> tuple[ModelRouterService, str, str, str, str, str]:
    organization_service = OrganizationService(
        invitation_email_sender=UnexpectedInvitationEmailSender(),
    )
    router_service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
    )
    bootstrapped = await organization_service.bootstrap_user(
        session,
        BootstrapUserRequest(
            supabase_user_id="sup_routing_logs",
            email="routing-logs@example.test",
            display_name="Routing Logs",
        ),
    )
    organization_id = bootstrapped.organizations[0].id
    router = await router_service.create_router(
        session,
        organization_id,
        user_id=bootstrapped.user_id,
        name="Log Router",
        enabled_models=["openai/gpt-5.6-sol"],
        provider_keys={"openai": "sk-openai"},
    )
    api_key = await organization_service.create_api_key(
        session,
        organization_id,
        CreateOrganizationApiKeyRequest(label="Routing Logs", key_type="routing"),
        user_id=bootstrapped.user_id,
    )
    return (
        router_service,
        organization_id,
        router.id,
        bootstrapped.user_id,
        api_key.metadata.id,
        api_key.api_key,
    )


@dataclass(frozen=True, slots=True)
class LogEnv:
    session: AsyncSession
    object_store: InMemoryObjectStore
    service: RoutingRequestLogService
    router_service: ModelRouterService
    organization_id: str
    router_id: str
    user_id: str
    api_key_id: str
    api_key: str


@pytest.fixture
async def log_env() -> AsyncIterator[LogEnv]:
    engine, session_factory = await build_sqlite_engine_and_factory()
    object_store = InMemoryObjectStore()
    service = RoutingRequestLogService(object_store=object_store, bucket=BUCKET)
    async with session_factory() as session:
        (
            router_service,
            organization_id,
            router_id,
            user_id,
            api_key_id,
            api_key,
        ) = await bootstrap_org_and_router(session)
        yield LogEnv(
            session=session,
            object_store=object_store,
            service=service,
            router_service=router_service,
            organization_id=organization_id,
            router_id=router_id,
            user_id=user_id,
            api_key_id=api_key_id,
            api_key=api_key,
        )
    await engine.dispose()


def routing_log_payload(
    *,
    organization_id: str,
    router_id: str,
    request_id: str = "chatcmpl-test-1",
    client_request_id: str | None = None,
    api_key_id: str | None = None,
    attributed_user_id: str | None = None,
    source_protocol: str | None = None,
    agent_session_id: str | None = None,
    request_kind: str | None = None,
    zdr: bool = False,
    prefix_hash: str = PREFIX_HASH,
    touched_prefix_hash: str | None = None,
    tool_skill_events: list[RoutingToolSkillEventIngest] | None = None,
    tool_result_observations: list[RoutingToolResultObservationIngest] | None = None,
    git_events: list[RoutingGitEventIngest] | None = None,
    benchmark_replay_cost_usd: Decimal | None = Decimal("0.003105"),
    benchmark_replay_raw_cost_usd: Decimal | None = Decimal("0.004"),
    benchmark_model_id: str | None = "anthropic/claude-fable-5",
    benchmark_estimator_version: str | None = "sticky-cache-v2",
    benchmark_replay_depth: int = 2510,
    received_at: datetime | None = None,
    completed_at: datetime | None = None,
    billing_terminal_outcome: str | None = None,
    billing_provider_attempts: list[dict[str, object]] | None = None,
) -> RoutingRequestIngestPayload:
    timestamp = datetime.now(tz=UTC)
    usage = RoutingUsageIngest(
        input_tokens=10,
        cache_read_tokens=2000,
        cache_write_tokens=500,
        output_tokens=40,
        total_tokens=2550,
        input_cost_usd=Decimal("0.00003"),
        cache_read_cost_usd=Decimal("0.0006"),
        cache_write_cost_usd=Decimal("0.001875"),
        output_cost_usd=Decimal("0.0006"),
        total_cost_usd=Decimal("0.003105"),
        pricing_known=True,
    )
    if billing_terminal_outcome is not None:
        billing_provider_attempts = billing_provider_attempts or [
            {
                "provider": "anthropic",
                "model": "anthropic/claude-fable-5",
                "provider_key_source": "user",
                "role": "primary",
                "attempt": 1,
                "outcome": billing_terminal_outcome,
                "provider_request_id": None,
                "provider_input_tokens": 10,
                "provider_cache_read_tokens": 2000,
                "provider_cache_write_tokens": 500,
                "provider_output_tokens": 40,
                "provider_input_cost_usd": "0.1",
                "provider_cache_read_cost_usd": "0.02",
                "provider_cache_write_cost_usd": "0.03",
                "provider_output_cost_usd": "0.25",
                "provider_cost_usd": "0.4",
                "provider_pricing_known": True,
            }
        ]
    return RoutingRequestIngestPayload(
        request_id=request_id,
        client_request_id=client_request_id,
        organization_id=organization_id,
        router_id=router_id,
        api_key_id=api_key_id,
        attributed_user_id=attributed_user_id,
        source_protocol=source_protocol,
        agent_session_id=agent_session_id,
        request_kind=request_kind,
        received_at=received_at or timestamp,
        completed_at=completed_at or timestamp,
        billing_terminal_outcome=billing_terminal_outcome,
        billing_provider_attempts=billing_provider_attempts,
        stream=False,
        zdr=zdr,
        status="completed",
        error_message="provider said no: sk-secretkey123 " + "x" * 3000,
        conversation_id="c-123",
        prefix_match_depth=2,
        prefix_warm_tokens=2000,
        message_count=3,
        has_tools=False,
        request_metadata=IR_REQUEST_METADATA,
        selected_model="anthropic/claude-fable-5",
        selected_provider="anthropic",
        provider_key_source="user",
        selector_latency_ms=120,
        provider_latency_ms=900,
        total_latency_ms=1100,
        client_request_json='{"model":"dari/routing"}',
        client_request_format="chat_projection_v1",
        client_response_json='{"object":"chat.completion"}',
        selector=RoutingSelectorIngest(
            selector_model="openai/gpt-5.4-nano",
            candidate_models=[
                RoutingSelectorCandidateIngest(
                    model="anthropic/claude-fable-5", thinking_level="high"
                ),
                RoutingSelectorCandidateIngest(
                    model="openai/gpt-5.6-sol", thinking_level="off"
                ),
            ],
            evals=[RoutingSelectorIngestEval(id="evl_1", name="Benchmark")],
            cost_estimates=[
                {
                    "model": "anthropic/claude-fable-5",
                    "warm_tokens": 2000,
                    "pricing_known": True,
                }
            ],
            previous_model="anthropic/claude-fable-5",
            reason="warm cache",
            prompt_json='{"messages":[]}',
            output_text='{"selected_model":"anthropic/claude-fable-5"}',
            usage=usage,
        ),
        provider_call=RoutingProviderCallIngest(
            stop_reason="stop",
            usage=usage,
        ),
        tool_skill_events=tool_skill_events or [],
        tool_result_observations=tool_result_observations or [],
        git_events=git_events or [],
        decision_details={
            "type": "dari",
            "note": "test",
            "selected_reasoning_effort": "high",
        },
        benchmark_replay_cost_usd=benchmark_replay_cost_usd,
        benchmark_replay_raw_cost_usd=benchmark_replay_raw_cost_usd,
        benchmark_model_id=benchmark_model_id,
        benchmark_estimator_version=benchmark_estimator_version,
        benchmark_input_rate_usd_per_mtok=Decimal("10"),
        benchmark_cached_input_rate_usd_per_mtok=Decimal("1"),
        benchmark_cache_write_rate_usd_per_mtok=Decimal("12.5"),
        benchmark_output_rate_usd_per_mtok=Decimal("50"),
        prefix_entry=RoutingPrefixEntryIngest(
            prefix_hash=prefix_hash,
            conversation_id="c-123",
            model="anthropic/claude-fable-5",
            message_depth=4,
            lease_depth=3,
            provider_block_depth=5,
            prompt_anchor_depth=3,
            input_tokens=10,
            cache_read_tokens=2000,
            cache_write_tokens=500,
            prompt_tokens=2510,
            benchmark_replay_depth=benchmark_replay_depth,
            tool_choice_fp="t" * 64,
            response_format_fp="r" * 64,
            reasoning_bucket="high",
            reason="warm cache",
        ),
        touched_prefix_hash=touched_prefix_hash,
    )


def env_payload(env: LogEnv, **overrides: object) -> RoutingRequestIngestPayload:
    values: dict[str, object] = {
        "organization_id": env.organization_id,
        "router_id": env.router_id,
        "api_key_id": env.api_key_id,
        "attributed_user_id": env.user_id,
        **overrides,
    }
    return routing_log_payload(**values)  # type: ignore[arg-type]

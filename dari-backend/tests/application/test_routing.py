from __future__ import annotations

import agent_host.application.routing_credentials as routing_credentials
from agent_host.application.routing_model_catalog.types import RouterModelCostTier

import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
import pytest

from agent_host.application.routing_model_catalog import (
    loader as routing_model_catalog_loader,
)
from agent_host.application import (
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationCredentialService,
    OrganizationNotFoundError,
    PersonalSubscriptionUnavailableError,
    OrganizationService,
    RouterClientKeyConflictError,
    serialize_subscription_oauth_credential,
)
from agent_host.application.routing_session_pins import (
    SessionPin,
    lookup_session_pin,
    upsert_session_pin,
)
from agent_host.application.routing import (
    ROUTER_OUTPUT_TOKEN_OVERRIDE_MAX,
    ModelRouterService,
    ModelRouterSummary,
    ResolvedModelRouter,
    _merged_average_output_tokens,
    _normalize_fast_models,
    _normalize_model_output_token_overrides,
    _normalize_model_thinking_levels,
    _stored_custom_router_config,
)
from agent_host.application.custom_router_config import (
    CustomRouterConfig,
    RouterRoleModels,
)
from agent_host.application.routing_model_catalog import (
    RouterModelCatalogEntry,
    RouterModelCost,
    RouterModelExecutionConfig,
    delete_custom_router_model,
    list_router_model_catalog,
    provider_for_model,
    router_model_execution_configs,
)
from agent_host.application.routing_model_catalog.execution import (
    execution_config_from_entry as _execution_config_from_entry,
    validate_platform_execution_metadata as _validate_platform_execution_metadata,
)
from agent_host.application.routing_model_catalog.providers import (
    default_api as _default_api,
    default_base_url as _default_base_url,
    validate_provider_name as _validate_provider_name,
)
from agent_host.application.routing_model_catalog.validation import (
    _optional_base_url,
    _optional_string,
    _required_string,
    normalize_average_output_tokens as _normalize_average_output_tokens,
    normalize_default_thinking_level as _normalize_default_thinking_level,
    normalize_supported_thinking_levels as _normalize_supported_thinking_levels,
    normalize_thinking_level_aliases as _normalize_thinking_level_aliases,
)
from agent_host.contracts import (
    BootstrapUserRequest,
    CreateOrganizationApiKeyRequest,
    EnsureManagedCliApiKeyRequest,
    IssuedOrganizationApiKey,
    SetOrganizationApiKeyAttributionRequest,
    SubscriptionOAuthCredential,
    SubscriptionModelHold,
    SubscriptionOAuthProvider,
)
from credential_test_support import StaticProviderKeyChecker
from agent_host.db import (
    Eval,
    EvalScore,
    ModelRouter,
    ModelRouterEnabledModel,
    ModelRouterProviderCredentialBinding,
    OrganizationApiKey,
    OrganizationCredential,
    RoutingPrefixEntry,
    RoutingModelCatalogEntry as RoutingModelCatalogRecord,
    RoutingSessionPin,
    metadata,
)
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)

NOW = datetime(2026, 6, 1, tzinfo=UTC)


@pytest.mark.asyncio
async def test_parallel_router_resolves_use_one_connection_per_request(
    tmp_path: Path,
) -> None:
    # File SQLite uses an async queue pool, unlike the usual StaticPool fixture.
    # With one slot, the previous outer-session + inner-resolver design deadlocks.
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'resolve.db'}",
        pool_size=1,
        max_overflow=0,
        # Allow eight legitimate serial requests on slower CI runners. A nested
        # checkout still cannot progress with one slot, regardless of this wait.
        pool_timeout=5,
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    cipher = InsecureTestCredentialCipher()
    organizations, routers = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(metadata.create_all)
        async with factory() as session:
            user = await organizations.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="parallel",
                    email="parallel@example.test",
                    display_name="Parallel",
                ),
            )
            org = user.organizations[0].id
            key = await organizations.create_api_key(
                session,
                org,
                CreateOrganizationApiKeyRequest(label="load", key_type="routing"),
                user_id=user.user_id,
            )
            router = await routers.create_router(
                session,
                org,
                user_id=user.user_id,
                name="Load",
                enabled_models=["openai/gpt-5.6-terra"],
                provider_keys={"openai": "test-fallback"},
                subscription_providers=["openai"],
            )
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                access_token="test-access",
                refresh_token="test-refresh",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            await OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            ).upsert_oauth_credential(
                session,
                org,
                name="OPENAI_CODEX_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=user.user_id,
            )

        async def resolve() -> None:
            async with factory() as session:
                resolved = await routers.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=key.api_key,
                )
                assert resolved is not None
                plan = resolved.provider_credentials["openai/gpt-5.6-terra"]
                assert plan["apiKey"] == "test-access"
                await session.commit()

        # Several waves also cover the read-only last-used stamp fast path.
        for _ in range(5):
            tasks = [asyncio.create_task(resolve()) for _ in range(8)]
            try:
                await asyncio.wait_for(asyncio.gather(*tasks), timeout=15)
            finally:
                # gather does not cancel siblings when one raises. Finish their
                # session cleanup before disposing the engine or closing the loop.
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        assert engine.pool.checkedout() == 0
    finally:
        await engine.dispose()


class _FakeManagedKeyResolver:
    def __init__(self, keys: dict[str, str] | None = None) -> None:
        self._keys = keys or {}

    def managed_key_for(self, name: str) -> str | None:
        return self._keys.get(name)


class _UnexpectedInvitationEmailSender:
    async def send_organization_invitation(self, invitation: object) -> None:
        raise AssertionError("this test should not send invitation emails")


async def _build_sqlite_engine_and_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, session_factory


async def _add_credential(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    credential_id: str,
    name: str,
    value: str,
    credential_kind: str = "secret",
    oauth_provider: str | None = None,
    provider: str | None = None,
    auth_scheme: str | None = None,
) -> OrganizationCredential:
    cipher = InsecureTestCredentialCipher()
    record = OrganizationCredential(
        id=credential_id,
        organization_id=organization_id,
        name=name,
        provider=provider,
        auth_scheme=auth_scheme,
        credential_kind=credential_kind,
        oauth_provider=oauth_provider,
        ciphertext=await cipher.encrypt(value),
        kms_key_name=cipher.key_name,
        value_fingerprint="test-fingerprint",
        created_by_user_id=user_id,
        updated_by_user_id=user_id,
        created_at=NOW,
        updated_at=NOW,
        last_used_at=None,
        deleted_at=None,
    )
    session.add(record)
    await session.flush()
    return record


def _services(
    managed_keys: dict[str, str] | None = None,
    organization_credential_resolver: OrganizationCredentialResolver | None = None,
) -> tuple[OrganizationService, ModelRouterService]:
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    if managed_keys is None:
        managed_keys = {
            "ANTHROPIC_API_KEY": "managed-anthropic",
            "FIREWORKS_API_KEY": "managed-fireworks",
            "OPENAI_API_KEY": "managed-openai",
        }
    return organization_service, ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        managed_key_resolver=_FakeManagedKeyResolver(managed_keys),
        organization_credential_resolver=organization_credential_resolver,
    )


async def _create_unassigned_routing_key(
    session: AsyncSession,
    organization_service: OrganizationService,
    *,
    organization_id: str,
    user_id: str,
    label: str = "routing",
) -> IssuedOrganizationApiKey:
    routing_key = await organization_service.create_api_key(
        session,
        organization_id,
        CreateOrganizationApiKeyRequest(label=label, key_type="routing"),
        user_id=user_id,
    )
    await organization_service.set_api_key_attribution(
        session,
        organization_id,
        routing_key.metadata.id,
        SetOrganizationApiKeyAttributionRequest(user_id=None),
        user_id=user_id,
    )
    return routing_key


class _UnexpectedOAuthRefresh:
    async def refresh(
        self, credential: SubscriptionOAuthCredential
    ) -> SubscriptionOAuthCredential:
        raise AssertionError("this test credential should not need refresh")


class _FailingOAuthRefresh:
    async def refresh(
        self, credential: SubscriptionOAuthCredential
    ) -> SubscriptionOAuthCredential:
        raise RuntimeError("provider refresh failed")


@pytest.mark.asyncio
async def test_model_router_service_lifecycle_and_resolution() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_service",
                    email="router-service@example.test",
                    display_name="Router Service",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            assert routing_key.metadata.attributed_to_user_id == bootstrapped.user_id
            # Capture the default router provisioned at org creation.
            initial_default_id = (
                await router_service.resolve_router_for_organization(
                    session,
                    router_id="default",
                    organization_id=organization_id,
                )
            ).router_id
            catalog = await router_service.list_model_catalog(
                session, organization_id, user_id=bootstrapped.user_id
            )
            other_bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_service_other",
                    email="router-service-other@example.test",
                    display_name="Other Router Service",
                ),
            )
            other_organization_id = other_bootstrapped.organizations[0].id
            other_routing_key = await organization_service.create_api_key(
                session,
                other_organization_id,
                CreateOrganizationApiKeyRequest(
                    label="other routing", key_type="routing"
                ),
                user_id=other_bootstrapped.user_id,
            )
            managed_cli_key = await organization_service.ensure_managed_cli_api_key(
                session,
                organization_id,
                EnsureManagedCliApiKeyRequest(device_name="test-cli"),
                user_id=bootstrapped.user_id,
            )
            managed_cli_auth = await organization_service.authenticate_api_key(
                session,
                plaintext_key=managed_cli_key.api_key,
            )
            benchmark = Eval(
                id="evl_router_benchmark",
                organization_id=organization_id,
                name="Router Benchmark",
                description="Scores for router model choices.",
                min_score=0,
                max_score=100,
                created_by_user_id=bootstrapped.user_id,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            session.add(benchmark)
            session.add_all(
                [
                    EvalScore(
                        id="evr_router_benchmark_fireworks_low",
                        eval_id=benchmark.id,
                        row_index=0,
                        model_id="deepseek-ai/DeepSeek-V4-Pro-0813",
                        score=92.0,
                        notes="legacy low run",
                        metadata_json={"thinking_level": "low"},
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_router_benchmark_fireworks_medium",
                        eval_id=benchmark.id,
                        row_index=1,
                        model_id="deepseek-ai/DeepSeek-V4-Pro-0813",
                        score=94.0,
                        notes="legacy medium run",
                        metadata_json={"thinking_level": "medium"},
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_router_benchmark_fireworks_high",
                        eval_id=benchmark.id,
                        row_index=2,
                        model_id="deepseek-ai/DeepSeek-V4-Pro-0813",
                        score=96.0,
                        notes="canonical high run",
                        metadata_json={"thinking_level": "high"},
                        created_at=NOW,
                    ),
                ]
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="  Service Router  ",
                enabled_models=[
                    " openai/gpt-5.6-sol ",
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={"OpenAI": " sk-openai ", "anthropic": "sk-anthropic"},
                model_thinking_levels={
                    "openai/gpt-5.6-sol": ["off"],
                    "anthropic/claude-sonnet-5": ["medium", "high"],
                },
            )
            off_only_router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Off-Only Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-openai"},
            )
            listed = await router_service.list_routers(
                session, organization_id, user_id=bootstrapped.user_id
            )
            found = await router_service.get_router(
                session, organization_id, router.id, user_id=bootstrapped.user_id
            )
            with pytest.raises(ValueError, match="is not supported"):
                await router_service.update_router(
                    session,
                    organization_id,
                    router.id,
                    user_id=bootstrapped.user_id,
                    name="Invalid Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    model_thinking_levels={"openai/gpt-5.6-sol": ["minimal"]},
                    provider_keys={"openai": ""},
                )
            updated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Updated Router",
                enabled_models=["deepseek-ai/DeepSeek-V4-Pro-0813"],
                model_thinking_levels={"deepseek-ai/DeepSeek-V4-Pro-0813": ["high"]},
                provider_keys={"fireworks": "sk-fireworks", "openai": ""},
                speculative_routing=False,
                session_pinning=True,
                native_compaction=True,
                primary_retries=2,
                eval_score_imputation=True,
                image_capability_filtering=False,
                allow_long_context=True,
                lease_context_enabled=False,
                selector_image_input_enabled=False,
            )
            preserved_imports = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Updated Router Preserved",
                enabled_models=["deepseek-ai/DeepSeek-V4-Pro-0813"],
                provider_keys={"fireworks": ""},
            )
            prefix_hash = "a" * 64
            session.add(
                RoutingPrefixEntry(
                    prefix_hash=prefix_hash,
                    router_id=router.id,
                    conversation_id="conv_legacy_fireworks_effort",
                    model="deepseek-ai/DeepSeek-V4-Pro-0813",
                    next_model="deepseek-ai/DeepSeek-V4-Pro-0813",
                    next_reasoning_effort="medium",
                    message_depth=2,
                    input_tokens=1_000,
                    cache_read_tokens=500,
                    cache_write_tokens=0,
                    prompt_tokens=1_000,
                    tool_choice_fp="t" * 64,
                    response_format_fp="r" * 64,
                    reasoning_bucket="low",
                    reason="continue with DeepSeek",
                    updated_at=datetime.now(tz=UTC),
                )
            )
            await session.commit()
            resolved = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
                prefix_hashes=[prefix_hash],
            )
            await organization_service.set_api_key_attribution(
                session,
                organization_id,
                routing_key.metadata.id,
                SetOrganizationApiKeyAttributionRequest(user_id=None),
                user_id=bootstrapped.user_id,
            )
            unassigned_resolved = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            managed_cli_resolved = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=managed_cli_key.api_key,
            )
            other_org_resolved = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=other_routing_key.api_key,
            )
            other_key_record = await session.get(
                OrganizationApiKey, other_routing_key.metadata.id
            )
            missing_resolved = await router_service.resolve_router(
                session, router_id="rtr_missing", plaintext_api_key=routing_key.api_key
            )
            org_resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            wrong_org_resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=other_organization_id,
            )
            missing_org_resolved = await router_service.resolve_router_for_organization(
                session,
                router_id="rtr_missing",
                organization_id=organization_id,
            )
            default_resolved = await router_service.resolve_router(
                session, router_id="default", plaintext_api_key=routing_key.api_key
            )
            invalid_default_resolved = await router_service.resolve_router(
                session, router_id="default", plaintext_api_key="dak_invalid"
            )
            deleted = await router_service.delete_router(
                session, organization_id, router.id, user_id=bootstrapped.user_id
            )
            deleted_resolved = await router_service.resolve_router(
                session, router_id=router.id, plaintext_api_key=routing_key.api_key
            )
    finally:
        await engine.dispose()

    openai_catalog = next(group for group in catalog if group.provider == "openai")
    assert any(model.id == "openai/gpt-6.2-sol" for model in openai_catalog.models)
    assert router.name == "Service Router"
    assert router.enabled_models == (
        "openai/gpt-5.6-sol",
        "anthropic/claude-sonnet-5",
    )
    assert router.providers == ("anthropic", "openai")
    assert router.session_pinning is False
    assert router.native_compaction is False
    assert router.primary_retries == 1
    assert router.image_capability_filtering is True
    assert router.allow_long_context is False
    assert router.lease_context_enabled is True
    assert router.selector_image_input_enabled is True
    assert router.model_thinking_levels == {
        "openai/gpt-5.6-sol": ["off"],
        "anthropic/claude-sonnet-5": ["medium", "high"],
    }
    assert off_only_router.model_thinking_levels == {
        "openai/gpt-5.6-sol": ["off", "low", "medium", "high", "xhigh", "max"]
    }
    assert {item.id for item in listed} == {
        initial_default_id,
        router.id,
        off_only_router.id,
    }
    assert found.id == router.id
    assert updated.enabled_models == ("deepseek-ai/DeepSeek-V4-Pro-0813",)
    assert updated.model_thinking_levels == {
        "deepseek-ai/DeepSeek-V4-Pro-0813": ["high"]
    }
    assert updated.providers == ("fireworks",)
    assert updated.speculative_routing is False
    assert updated.session_pinning is True
    assert updated.native_compaction is True
    assert updated.primary_retries == 2
    assert updated.eval_score_imputation is True
    assert updated.image_capability_filtering is False
    assert updated.allow_long_context is True
    assert updated.lease_context_enabled is False
    assert updated.selector_image_input_enabled is False
    assert preserved_imports.session_pinning is True
    assert preserved_imports.native_compaction is True
    assert preserved_imports.primary_retries == 2
    assert resolved is not None
    assert resolved.organization_id == organization_id
    assert resolved.api_key_id == routing_key.metadata.id
    assert resolved.attributed_user_id == bootstrapped.user_id
    assert unassigned_resolved is not None
    assert unassigned_resolved.api_key_id == routing_key.metadata.id
    assert unassigned_resolved.attributed_user_id is None
    assert resolved.enabled_models == ("deepseek-ai/DeepSeek-V4-Pro-0813",)
    assert resolved.model_thinking_levels == {
        "deepseek-ai/DeepSeek-V4-Pro-0813": ["high"]
    }
    assert resolved.provider_keys == {"fireworks": "sk-fireworks"}
    assert resolved.speculative_routing is False
    assert resolved.session_pinning is True
    assert resolved.native_compaction is True
    assert resolved.primary_retries == 2
    assert resolved.eval_score_imputation is True
    assert resolved.image_capability_filtering is False
    assert resolved.allow_long_context is True
    assert preserved_imports.allow_long_context is True
    assert resolved.lease_context_enabled is False
    assert resolved.selector_image_input_enabled is False
    assert len(resolved.prefix_hits) == 1
    assert resolved.prefix_hits[0].reasoning_bucket == "high"
    assert resolved.prefix_hits[0].next_reasoning_effort == "high"
    assert resolved.prefix_hits[0].benchmark_replay_depth is None
    assert len(resolved.evals) == 1
    assert resolved.evals[0].name == "Router Benchmark"
    assert len(resolved.evals[0].scores) == 1
    assert resolved.evals[0].scores[0].model_id == "deepseek-ai/DeepSeek-V4-Pro-0813"
    assert resolved.evals[0].scores[0].score == 96.0
    assert resolved.evals[0].scores[0].notes == "canonical high run"
    assert resolved.evals[0].scores[0].thinking_level == "high"
    assert managed_cli_auth is not None
    assert managed_cli_auth.credential_user_id == bootstrapped.user_id
    assert managed_cli_resolved is None
    assert other_org_resolved is None
    assert other_key_record is not None
    assert other_key_record.last_used_at is None
    assert missing_resolved is None
    assert org_resolved is not None
    assert org_resolved.api_key_id is None
    assert org_resolved.attributed_user_id is None
    assert org_resolved.provider_keys == {"fireworks": "sk-fireworks"}
    assert wrong_org_resolved is None
    assert missing_org_resolved is None
    assert default_resolved is not None
    assert default_resolved.router_id == initial_default_id
    assert invalid_default_resolved is None
    assert deleted.deleted_at is not None
    assert deleted_resolved is None


@pytest.mark.asyncio
async def test_session_pins_lookup_upsert_and_cascade_on_router_delete() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    event.listen(
        engine.sync_engine,
        "connect",
        lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"),
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_session_pins",
                    email="session-pins@example.test",
                    display_name="Session Pins",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Pinned Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-openai"},
                session_pinning=True,
            )
            assert router.session_pinning is True
            assert (
                await lookup_session_pin(
                    session, router_id=router.id, pin_key="sess_main"
                )
                is None
            )

            await upsert_session_pin(
                session,
                router_id=router.id,
                pin_key="sess_main",
                model="openai/gpt-5.6-sol",
                reasoning_effort="medium",
            )
            assert await lookup_session_pin(
                session, router_id=router.id, pin_key="sess_main"
            ) == SessionPin(model="openai/gpt-5.6-sol", reasoning_effort="medium")
            # Serving a pin refreshes it, so an active session keeps it past
            # retention; one unused past retention is no longer served.
            pin = await session.get(RoutingSessionPin, (router.id, "sess_main"))
            pin.updated_at = datetime.now(tz=UTC) - timedelta(days=29)
            await session.commit()
            assert await lookup_session_pin(
                session, router_id=router.id, pin_key="sess_main"
            ) == SessionPin(model="openai/gpt-5.6-sol", reasoning_effort="medium")
            await session.refresh(pin)
            assert pin.updated_at.replace(tzinfo=UTC) > datetime.now(
                tz=UTC
            ) - timedelta(days=1)
            pin.updated_at = datetime.now(tz=UTC) - timedelta(days=31)
            await session.commit()
            assert (
                await lookup_session_pin(
                    session, router_id=router.id, pin_key="sess_main"
                )
                is None
            )
            pin.updated_at = datetime.now(tz=UTC)
            await session.commit()
            session.expunge(pin)
            # Each pin key is its own pin: a subagent does not see the parent's.
            assert (
                await lookup_session_pin(
                    session, router_id=router.id, pin_key="sess_subagent"
                )
                is None
            )

            await upsert_session_pin(
                session,
                router_id=router.id,
                pin_key="sess_main",
                model="anthropic/claude-sonnet-5",
                reasoning_effort="high",
            )
            assert await lookup_session_pin(
                session, router_id=router.id, pin_key="sess_main"
            ) == SessionPin(model="anthropic/claude-sonnet-5", reasoning_effort="high")

            with pytest.raises(OrganizationNotFoundError, match="Unknown router"):
                await upsert_session_pin(
                    session,
                    router_id="rtr_missing",
                    pin_key="sess_main",
                    model="openai/gpt-5.6-sol",
                    reasoning_effort="low",
                )
            assert (
                await lookup_session_pin(
                    session, router_id="rtr_missing", pin_key="sess_main"
                )
                is None
            )

            pins = (await session.execute(select(RoutingSessionPin))).scalars().all()
            assert len(pins) == 1
            await session.delete(await session.get(ModelRouter, router.id))
            await session.commit()
            remaining = (
                (await session.execute(select(RoutingSessionPin))).scalars().all()
            )
            assert remaining == []
    finally:
        await engine.dispose()


async def test_model_router_client_key_is_unique_per_active_organization() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            first_user = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_client_key_first",
                    email="router-client-key-first@example.test",
                    display_name="First Router Client Key",
                ),
            )
            first_org_id = first_user.organizations[0].id
            created = await router_service.create_router(
                session,
                first_org_id,
                user_id=first_user.user_id,
                name="Claude Code",
                client_key="dari-cli:claude-code",
                enabled_models=["anthropic/claude-sonnet-5"],
                provider_keys={"anthropic": "sk-anthropic"},
            )
            assert created.client_key == "dari-cli:claude-code"

            with pytest.raises(RouterClientKeyConflictError):
                await router_service.create_router(
                    session,
                    first_org_id,
                    user_id=first_user.user_id,
                    name="Duplicate",
                    client_key="dari-cli:claude-code",
                    enabled_models=["anthropic/claude-sonnet-5"],
                    provider_keys={"anthropic": "sk-anthropic"},
                )

            second_user = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_client_key_second",
                    email="router-client-key-second@example.test",
                    display_name="Second Router Client Key",
                ),
            )
            second_org_id = second_user.organizations[0].id
            other_org = await router_service.create_router(
                session,
                second_org_id,
                user_id=second_user.user_id,
                name="Same Key, Other Org",
                client_key="dari-cli:claude-code",
                enabled_models=["anthropic/claude-sonnet-5"],
                provider_keys={"anthropic": "sk-anthropic"},
            )
            assert other_org.client_key == created.client_key

            await router_service.delete_router(
                session,
                first_org_id,
                created.id,
                user_id=first_user.user_id,
            )
            replacement = await router_service.create_router(
                session,
                first_org_id,
                user_id=first_user.user_id,
                name="Replacement",
                client_key="dari-cli:claude-code",
                enabled_models=["anthropic/claude-sonnet-5"],
                provider_keys={"anthropic": "sk-anthropic"},
            )
            assert replacement.id != created.id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_custom_models_are_org_scoped_and_resolvable() -> (
    None
):
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        {"OPENAI_API_KEY": "managed-openai"},
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=InsecureTestCredentialCipher(),
            oauth_client=_UnexpectedOAuthRefresh(),
        ),
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_custom",
                    email="router-custom@example.test",
                    display_name="Router Custom",
                ),
            )
            other = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_custom_other",
                    email="router-custom-other@example.test",
                    display_name="Router Custom Other",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            other_organization_id = other.organizations[0].id
            await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_acme",
                name="ACME_API_KEY",
                value="sk-acme",
                provider="acme",
                auth_scheme="api_key",
            )
            await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_acme_alt",
                name="ACME_ALT_API_KEY",
                value="sk-acme-alt",
                provider="acme",
                auth_scheme="api_key",
            )
            await _add_credential(
                session,
                organization_id=other_organization_id,
                user_id=other.user_id,
                credential_id="cred_other_acme",
                name="OTHER_ACME_API_KEY",
                value="sk-other-acme",
                provider="acme",
                auth_scheme="api_key",
            )
            custom = await router_service.upsert_custom_model(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                model=RouterModelCatalogEntry(
                    id="acme/qwen3-coder",
                    provider="acme",
                    provider_label="ACME Models",
                    display_name="Qwen3 Coder",
                    native_model_id="Qwen/Qwen3-Coder",
                    base_url="https://llm.acme.example/v1",
                    credential_id="cred_acme",
                    context_window=128_000,
                    supports_managed_key=True,
                    cost=RouterModelCost(
                        input=0.2,
                        output=0.8,
                        cached_input=0.05,
                        cache_write=0.1,
                    ),
                ),
            )
            with pytest.raises(ValueError, match="already uses credential"):
                await router_service.upsert_custom_model(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    model=RouterModelCatalogEntry(
                        id="acme/qwen3-alt",
                        provider="acme",
                        display_name="Qwen3 Alt",
                        native_model_id="Qwen/Qwen3-Alt",
                        base_url="https://llm.acme.example/v1",
                        credential_id="cred_acme_alt",
                        cost=RouterModelCost(input=0.2, output=0.8),
                    ),
                )
            with pytest.raises(ValueError, match="conflicts with a built-in provider"):
                await router_service.upsert_custom_model(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    model=RouterModelCatalogEntry(
                        id="openai/acme-proxy",
                        provider="openai",
                        display_name="ACME OpenAI Proxy",
                        native_model_id="acme-proxy",
                        base_url="https://llm.acme.example/openai/v1",
                        credential_id="cred_acme",
                        cost=RouterModelCost(input=0.2, output=0.8),
                    ),
                )
            own_catalog = await router_service.list_model_catalog(
                session, organization_id, user_id=bootstrapped.user_id
            )
            other_catalog = await router_service.list_model_catalog(
                session,
                other_organization_id,
                user_id=other.user_id,
            )
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="custom", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            with pytest.raises(ValueError, match="only available through Acme"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Invalid Custom Provider",
                    enabled_models=["acme/qwen3-coder"],
                    model_providers={"acme/qwen3-coder": "openrouter"},
                    provider_keys={},
                    provider_key_sources={"openrouter": "user"},
                )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Custom Router",
                enabled_models=["acme/qwen3-coder"],
                provider_keys={},
                provider_key_sources={"acme": "user"},
            )
            assert router.model_providers == {"acme/qwen3-coder": "acme"}
            resolved = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            await router_service.upsert_custom_model(
                session,
                other_organization_id,
                user_id=other.user_id,
                model=RouterModelCatalogEntry(
                    id="acme/qwen3-coder",
                    provider="acme",
                    provider_label="Other ACME Models",
                    display_name="Other Qwen3 Coder",
                    native_model_id="Qwen/Qwen3-Coder-Other",
                    base_url="https://other-llm.acme.example/v1",
                    credential_id="cred_other_acme",
                    context_window=64_000,
                    cost=RouterModelCost(input=0.3, output=0.9),
                ),
            )
            other_routing_key = await organization_service.create_api_key(
                session,
                other_organization_id,
                CreateOrganizationApiKeyRequest(label="custom", key_type="routing"),
                user_id=other.user_id,
            )
            other_router = await router_service.create_router(
                session,
                other_organization_id,
                user_id=other.user_id,
                name="Other Custom Router",
                enabled_models=["acme/qwen3-coder"],
                provider_keys={},
                provider_key_sources={"acme": "user"},
            )
            other_resolved = await router_service.resolve_router(
                session,
                router_id=other_router.id,
                plaintext_api_key=other_routing_key.api_key,
            )

        assert custom.provider == "acme"
        assert custom.models[0].credential_id == "cred_acme"
        assert custom.supports_managed_key is False
        assert any(
            group.provider == "acme"
            and group.provider_label == "ACME Models"
            and group.models[0].id == "acme/qwen3-coder"
            for group in own_catalog
        )
        assert all(group.provider != "acme" for group in other_catalog)
        assert resolved is not None
        assert resolved.provider_keys == {"acme": "sk-acme"}
        assert resolved.provider_key_sources == {"acme": "user"}
        assert resolved.model_thinking_levels == {
            "acme/qwen3-coder": [
                "off",
                "minimal",
                "low",
                "medium",
                "high",
                "xhigh",
                "max",
            ]
        }
        assert resolved.model_configs["acme/qwen3-coder"].base_url == (
            "https://llm.acme.example/v1"
        )
        assert resolved.model_configs["acme/qwen3-coder"].native_model_id == (
            "Qwen/Qwen3-Coder"
        )
        assert resolved.model_configs["acme/qwen3-coder"].cost.cached_input == 0.05
        assert resolved.model_configs["acme/qwen3-coder"].cost.cache_write == 0.1
        assert other_resolved is not None
        assert other_resolved.provider_keys == {"acme": "sk-other-acme"}
        assert other_resolved.model_configs["acme/qwen3-coder"].base_url == (
            "https://other-llm.acme.example/v1"
        )
        assert other_resolved.model_configs["acme/qwen3-coder"].native_model_id == (
            "Qwen/Qwen3-Coder-Other"
        )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_custom_bedrock_model_resolves_amazon_sigv4_credential() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=InsecureTestCredentialCipher(),
            oauth_client=_UnexpectedOAuthRefresh(),
        ),
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_prox_bedrock",
                    email="router-prox-bedrock@example.test",
                    display_name="Router Prox Bedrock",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            credential = await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_prox_bedrock",
                name="PROVIDER_AMAZON_BEDROCK_8A9D83315FA9",
                value=json.dumps(
                    {
                        "type": "aws_sigv4",
                        "access_key_id": "AKIAEXAMPLE",
                        "secret_access_key": "secret-example",
                        "session_token": "session-example",
                        "region": "us-east-1",
                    }
                ),
                provider="amazon-bedrock",
                auth_scheme="aws_sigv4",
            )
            await router_service.upsert_custom_model(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                model=RouterModelCatalogEntry(
                    id="prox-bedrock/gpt-5.6-sol",
                    provider="prox-bedrock",
                    provider_label="Prox Bedrock",
                    display_name="GPT-5.6 Sol",
                    native_model_id="us.openai.gpt-5.6-sol",
                    base_url="https://bedrock-runtime.us-east-1.amazonaws.com",
                    credential_id=credential.id,
                    context_window=1_050_000,
                    cost=RouterModelCost(input=4, output=20),
                ),
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Prox Bedrock Router",
                enabled_models=["prox-bedrock/gpt-5.6-sol"],
                provider_keys={},
                provider_key_sources={"prox-bedrock": "user"},
            )
            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )

        assert resolved is not None
        assert resolved.provider_keys == {}
        assert resolved.provider_key_sources == {"prox-bedrock": "user"}
        assert resolved.provider_auth == {
            "prox-bedrock": {
                "type": "aws_sigv4",
                "access_key_id": "AKIAEXAMPLE",
                "secret_access_key": "secret-example",
                "session_token": "session-example",
                "region": "us-east-1",
            }
        }
        config = resolved.model_configs["prox-bedrock/gpt-5.6-sol"]
        assert config.provider == "prox-bedrock"
        assert config.api == "bedrock-converse-stream"
        assert config.native_model_id == "us.openai.gpt-5.6-sol"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_custom_model_edit_rebinds_provider_credentials() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_custom_rebind",
                    email="router-custom-rebind@example.test",
                    display_name="Router Custom Rebind",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_acme_old",
                name="ACME_OLD_API_KEY",
                value="sk-acme-old",
                provider="acme",
                auth_scheme="api_key",
            )
            await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_acme_new",
                name="ACME_NEW_API_KEY",
                value="sk-acme-new",
                provider="acme",
                auth_scheme="api_key",
            )
            for model_id, display_name in (
                ("acme/qwen3-coder", "Qwen3 Coder"),
                ("acme/qwen3-fast", "Qwen3 Fast"),
            ):
                await router_service.upsert_custom_model(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    model=RouterModelCatalogEntry(
                        id=model_id,
                        provider="acme",
                        display_name=display_name,
                        native_model_id=model_id,
                        base_url="https://llm.acme.example/v1",
                        credential_id="cred_acme_old",
                        cost=RouterModelCost(input=0.2, output=0.8),
                    ),
                )

            updated = await router_service.upsert_custom_model(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                model=RouterModelCatalogEntry(
                    id="acme/qwen3-coder",
                    provider="acme",
                    display_name="Qwen3 Coder",
                    native_model_id="acme/qwen3-coder",
                    base_url="https://llm.acme.example/v1",
                    credential_id="cred_acme_new",
                    cost=RouterModelCost(input=0.2, output=0.8),
                ),
            )
            configs = await router_model_execution_configs(
                session,
                ["acme/qwen3-coder", "acme/qwen3-fast"],
                organization_id=organization_id,
            )

        assert updated.models[0].credential_id == "cred_acme_new"
        assert configs["acme/qwen3-coder"].credential_id == "cred_acme_new"
        assert configs["acme/qwen3-fast"].credential_id == "cred_acme_new"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_delete_custom_router_model_prunes_org_router_links() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_custom_delete",
                    email="router-custom-delete@example.test",
                    display_name="Router Custom Delete",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_acme_delete",
                name="ACME_DELETE_API_KEY",
                value="sk-acme-delete",
                provider="acme",
                auth_scheme="api_key",
            )
            for model_id, display_name in (
                ("acme/qwen3-delete", "Qwen3 Delete"),
                ("acme/qwen3-keep", "Qwen3 Keep"),
            ):
                await router_service.upsert_custom_model(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    model=RouterModelCatalogEntry(
                        id=model_id,
                        provider="acme",
                        display_name=display_name,
                        native_model_id=model_id,
                        base_url="https://llm.acme.example/v1",
                        credential_id="cred_acme_delete",
                        cost=RouterModelCost(input=0.2, output=0.8),
                    ),
                )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Custom Delete Router",
                enabled_models=["acme/qwen3-delete"],
                provider_keys={},
                provider_key_sources={"acme": "user"},
                routing_strategy="custom",
                custom_config={
                    "rules": [
                        {
                            "when": "deleted model",
                            "use": "acme/qwen3-delete",
                            "thinking_level": "medium",
                        }
                    ],
                },
            )
            mixed_router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Mixed Custom Delete Router",
                enabled_models=["acme/qwen3-delete", "acme/qwen3-keep"],
                provider_keys={},
                provider_key_sources={"acme": "user"},
                routing_strategy="custom",
                role_models={
                    "main": "acme/qwen3-keep",
                    "subagent": "acme/qwen3-delete",
                },
                custom_config={
                    "rules": [
                        {
                            "when": "deleted model",
                            "use": "acme/qwen3-delete",
                            "thinking_level": "medium",
                        },
                        {
                            "when": "kept model",
                            "use": "acme/qwen3-keep",
                            "thinking_level": "medium",
                        },
                    ],
                },
            )

            deleted = await delete_custom_router_model(
                session, organization_id, "acme/qwen3-delete"
            )
            missing_deleted = await delete_custom_router_model(
                session, organization_id, "acme/qwen3-delete"
            )
            summary = await router_service.get_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
            )
            mixed_summary = await router_service.get_router(
                session,
                organization_id,
                mixed_router.id,
                user_id=bootstrapped.user_id,
            )

        assert deleted is True
        assert missing_deleted is False
        assert summary.enabled_models == ()
        assert summary.providers == ()
        assert summary.routing_strategy == "dari"
        assert summary.custom_config is None
        assert mixed_summary.role_models == RouterRoleModels(main="acme/qwen3-keep")
        assert mixed_summary.enabled_models == ("acme/qwen3-keep",)
        assert mixed_summary.routing_strategy == "custom"
        assert mixed_summary.custom_config is not None
        assert mixed_summary.custom_config.to_json() == {
            "rules": [
                {
                    "when": "kept model",
                    "use": "acme/qwen3-keep",
                    "thinking_level": "medium",
                }
            ],
        }
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_builtin_catalog_ignores_legacy_global_database_rows() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            # Legacy rows carry an explicit native id since the provider
            # binding migration backfilled it; resolution does not derive one.
            session.add(
                RoutingModelCatalogRecord(
                    id="openai/o3",
                    organization_id=None,
                    provider="openai",
                    native_model_id="o3",
                    display_name="OpenAI o3",
                    supported_thinking_levels=["off", "low", "medium", "high"],
                    input_cost_per_mtok=1,
                    output_cost_per_mtok=2,
                )
            )
            await session.commit()

            groups = await list_router_model_catalog(session)
            configs = await router_model_execution_configs(session, ["openai/o3"])

        model_ids = {model.id for group in groups for model in group.models}
        assert "openai/o3" not in model_ids
        assert configs["openai/o3"].native_model_id == "o3"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_resolves_every_organization_eval() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        {"ANTHROPIC_API_KEY": "managed-anthropic"},
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_benchmarks",
                    email="router-benchmarks@example.test",
                    display_name="Router Benchmarks",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            public_eval = Eval(
                id="evl_public_hil",
                organization_id=organization_id,
                name="HiL-Bench",
                description="Public benchmark scores.",
                min_score=0,
                max_score=100,
                created_by_user_id=None,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            second_public_eval = Eval(
                id="evl_public_terminal_bench_public",
                organization_id=organization_id,
                name="Terminal Bench Public",
                description="Second public benchmark scorecard.",
                min_score=0,
                max_score=100,
                created_by_user_id=None,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            # Shared evals reach routing through the public catalog, not as
            # the organization's own cards.
            shared_eval = Eval(
                id="evl_shared_catalog",
                organization_id=None,
                name="Shared Catalog",
                description=None,
                min_score=0,
                max_score=100,
                created_by_user_id=None,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            session.add_all([public_eval, second_public_eval, shared_eval])
            session.add_all(
                [
                    EvalScore(
                        id="evr_public_claude_sonnet",
                        eval_id=public_eval.id,
                        row_index=0,
                        model_id="anthropic/claude-sonnet-5",
                        score=43.6,
                        notes="active upstream row",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_public_claude_opus_prior",
                        eval_id=public_eval.id,
                        row_index=2,
                        model_id="anthropic/claude-opus-5",
                        score=71.0,
                        notes="previous generation",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_public_openai_old",
                        eval_id=public_eval.id,
                        row_index=1,
                        model_id="openai/gpt-5.6-sol",
                        score=42.0,
                        notes="stale upstream row",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "inactive",
                        },
                        created_at=NOW,
                    ),
                    EvalScore(
                        id="evr_terminal_claude_sonnet",
                        eval_id=second_public_eval.id,
                        row_index=0,
                        model_id="anthropic/claude-sonnet-5",
                        score=51.2,
                        notes="active terminal row",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "active",
                        },
                        created_at=NOW,
                    ),
                ]
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Benchmarked Router",
                enabled_models=[
                    "anthropic/claude-sonnet-5",
                    "anthropic/claude-opus-5-5",
                ],
                provider_keys={},
                provider_key_sources={"anthropic": "managed"},
            )
            statements: list[str] = []

            def capture_statements(
                _connection: object,
                _cursor: object,
                statement: str,
                _parameters: object,
                _context: object,
                _executemany: bool,
            ) -> None:
                statements.append(statement)

            event.listen(
                engine.sync_engine,
                "before_cursor_execute",
                capture_statements,
            )
            try:
                resolved = await router_service.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=routing_key.api_key,
                )
            finally:
                event.remove(
                    engine.sync_engine,
                    "before_cursor_execute",
                    capture_statements,
                )
    finally:
        await engine.dispose()

    assert resolved is not None
    assert [score.model_id for score in resolved.evals[0].scores] == [
        "anthropic/claude-sonnet-5",
        "anthropic/claude-opus-5",
    ]
    assert [resolved_eval.id for resolved_eval in resolved.evals] == [
        public_eval.id,
        second_public_eval.id,
    ]
    assert [score.score for score in resolved.evals[1].scores] == [51.2]
    score_selects = [
        statement
        for statement in statements
        if statement.lstrip().upper().startswith("SELECT")
        and "eval_scores" in statement
    ]
    assert len(score_selects) == 1


@pytest.mark.asyncio
async def test_model_router_service_uses_existing_organization_credential() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_existing_credential",
                    email="router-existing-credential@example.test",
                    display_name="Router Existing Credential",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            credential = await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_openai_existing",
                name="OPENAI_API_KEY",
                value="sk-existing-openai",
                provider="openai",
                auth_scheme="api_key",
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Existing Credential Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={},
                provider_credential_ids={"OpenAI": credential.id},
                provider_key_sources={"openai": "user"},
            )
            binding = await session.get(
                ModelRouterProviderCredentialBinding,
                (router.id, "openai"),
            )
            assert binding is not None
            assert binding.source == "credential"
            assert binding.credential_id == credential.id
            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            await session.refresh(credential)
            credential.ciphertext = await cipher.encrypt("sk-rotated-openai")
            await session.commit()
            rotated_resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            replacement_credential = await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_openai_replacement",
                name="OPENAI_API_KEY_REPLACEMENT",
                value="sk-replacement-openai",
                provider="openai",
                auth_scheme="api_key",
            )
            updated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name=router.name,
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={},
                provider_credential_ids={
                    "openai": replacement_credential.id,
                },
                provider_key_sources={"openai": "user"},
            )
            updated_resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )

            with pytest.raises(ValueError, match="not both"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Duplicate Credential Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": "sk-new-openai"},
                    provider_credential_ids={"openai": credential.id},
                )

            incompatible_credential = await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_mismatched_oauth",
                name="MISMATCHED_OAUTH_TOKEN",
                value=serialize_subscription_oauth_credential(
                    SubscriptionOAuthCredential(
                        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                        access_token="oauth-access-token",
                        refresh_token="oauth-refresh-token",
                        expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
                    )
                ),
                credential_kind="oauth",
                oauth_provider=None,
            )
            with pytest.raises(ValueError, match="not compatible with OpenAI"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Mismatched OAuth Credential Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={},
                    provider_credential_ids={"openai": incompatible_credential.id},
                )

            oauth_credential = await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_openai_oauth",
                name="OPENAI_CODEX_OAUTH_TOKEN",
                value=serialize_subscription_oauth_credential(
                    SubscriptionOAuthCredential(
                        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                        access_token="oauth-access-token",
                        refresh_token="oauth-refresh-token",
                        expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
                    )
                ),
                credential_kind="oauth",
                oauth_provider=SubscriptionOAuthProvider.OPENAI_CODEX.value,
            )
            with pytest.raises(ValueError, match="not compatible with OpenAI"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Organization OAuth Credential Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={},
                    provider_credential_ids={"openai": oauth_credential.id},
                )
    finally:
        await engine.dispose()

    assert resolved is not None
    assert resolved.provider_keys == {"openai": "sk-existing-openai"}
    assert rotated_resolved is not None
    assert rotated_resolved.provider_keys == {"openai": "sk-rotated-openai"}
    assert resolved.provider_key_sources == {"openai": "user"}
    assert router.provider_credential_ids == {"openai": credential.id}
    assert credential.last_used_at is not None
    assert updated.provider_credential_ids == {
        "openai": replacement_credential.id,
    }
    assert updated_resolved is not None
    assert updated_resolved.provider_keys == {"openai": "sk-replacement-openai"}


@pytest.mark.asyncio
async def test_personal_oauth_preference_requires_trusted_user_attribution() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_personal_oauth",
                    email="router-personal-oauth@example.test",
                    display_name="Router Personal OAuth",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(
                    label="routing",
                    key_type="routing",
                ),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Personal OAuth Router",
                enabled_models=["openai/gpt-5.6-terra"],
                provider_keys={"openai": "sk-fallback-openai"},
                fast_models=["openai/gpt-5.6-terra"],
                subscription_providers=["openai"],
                subscription_api_fallback_models=["openai/gpt-5.6-terra"],
            )
            strict_router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Strict Personal OAuth Router",
                enabled_models=["openai/gpt-5.6-terra"],
                provider_keys={"openai": "sk-strict-fallback"},
                subscription_providers=["openai"],
            )
            router_credential_only = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Router Credential Only",
                enabled_models=["openai/gpt-5.6-terra"],
                provider_keys={"openai": "sk-router-credential"},
            )
            assert router.subscription_providers == ("openai",)
            assert router.subscription_api_fallback_models == ("openai/gpt-5.6-terra",)
            assert router_credential_only.subscription_providers == ()
            assert strict_router.subscription_providers == ("openai",)
            assert strict_router.subscription_api_fallback_models == ()
            personal_credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                access_token="personal-oauth-access",
                refresh_token="personal-oauth-refresh",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            credential_service = OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            )
            stored = await credential_service.upsert_oauth_credential(
                session,
                organization_id,
                name="OPENAI_CODEX_OAUTH_TOKEN",
                credential=personal_credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(personal_credential)
                ),
                user_id=bootstrapped.user_id,
            )

            assert routing_key.metadata.attributed_to_user_id == bootstrapped.user_id
            await organization_service.set_api_key_attribution(
                session,
                organization_id,
                routing_key.metadata.id,
                SetOrganizationApiKeyAttributionRequest(user_id=None),
                user_id=bootstrapped.user_id,
            )
            unassigned = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            hosted = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
            )
            await organization_service.set_api_key_attribution(
                session,
                organization_id,
                routing_key.metadata.id,
                SetOrganizationApiKeyAttributionRequest(user_id=bootstrapped.user_id),
                user_id=bootstrapped.user_id,
            )
            assigned = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            credential_only = await router_service.resolve_router_for_organization(
                session,
                router_id=router_credential_only.id,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
            )

            assert unassigned is not None
            assert unassigned.provider_keys == {"openai": "sk-fallback-openai"}
            assert unassigned.fast_models == ("openai/gpt-5.6-terra",)
            assert unassigned.model_configs["openai/gpt-5.6-terra"].fast_mode is True
            assert unassigned.model_prices["openai/gpt-5.6-terra"] == RouterModelCost(
                tiers=(RouterModelCostTier(272000, 8, 36, 0.8, 10),),
                input=4,
                output=24,
                cached_input=0.4,
                cache_write=5.0,
            )
            for resolved in (hosted, assigned):
                assert resolved is not None
                # The plan serves first; the router's key is the fallback.
                assert resolved.provider_credentials["openai/gpt-5.6-terra"] == {
                    "apiKey": "personal-oauth-access",
                    "subscription": "openai_codex",
                    "credentialId": stored.credential.id,
                }
                assert resolved.provider_keys == {"openai": "sk-fallback-openai"}
                (fallback,) = resolved.model_fallbacks["openai/gpt-5.6-terra"]
                assert fallback.subscription is None
                assert fallback.config.provider == "openai"
                assert fallback.config.fast_mode is False
                assert resolved.fast_models == ()
                runtime_config = resolved.model_configs["openai/gpt-5.6-terra"]
                assert runtime_config.provider == "openai-codex"
                assert runtime_config.base_url == "https://chatgpt.com/backend-api"
                assert runtime_config.supports_fast_mode is False
                assert runtime_config.fast_mode is False
                assert resolved.model_prices["openai/gpt-5.6-terra"] == RouterModelCost(
                    tiers=(RouterModelCostTier(272000, 4, 18, 0.4, 5),),
                    input=2,
                    output=12,
                    cached_input=0.2,
                    cache_write=2.5,
                )

            assert credential_only is not None
            assert credential_only.provider_keys == {"openai": "sk-router-credential"}
            oauth_enabled = await router_service.update_router(
                session,
                organization_id,
                router_credential_only.id,
                user_id=bootstrapped.user_id,
                name=router_credential_only.name,
                enabled_models=list(router_credential_only.enabled_models),
                provider_keys={},
                subscription_providers=["openai"],
            )
            assert oauth_enabled.subscription_providers == ("openai",)
            oauth_enabled_resolved = (
                await router_service.resolve_router_for_organization(
                    session,
                    router_id=router_credential_only.id,
                    organization_id=organization_id,
                    user_id=bootstrapped.user_id,
                )
            )
            assert oauth_enabled_resolved is not None
            assert oauth_enabled_resolved.provider_keys == {}
            assert (
                oauth_enabled_resolved.provider_credentials["openai/gpt-5.6-terra"][
                    "apiKey"
                ]
                == "personal-oauth-access"
            )
            assert oauth_enabled_resolved.model_fallbacks == {}

            await credential_service.delete_user_credential(
                session,
                organization_id,
                "OPENAI_CODEX_OAUTH_TOKEN",
                user_id=bootstrapped.user_id,
            )
            fallback_after_delete = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            assert fallback_after_delete is not None
            assert fallback_after_delete.provider_keys == {
                "openai": "sk-fallback-openai"
            }
            with pytest.raises(
                PersonalSubscriptionUnavailableError,
                match="none falls back to the API",
            ):
                await router_service.resolve_router(
                    session,
                    router_id=strict_router.id,
                    plaintext_api_key=routing_key.api_key,
                )
            # An unattributed request has no subscription to serve either.
            with pytest.raises(
                PersonalSubscriptionUnavailableError,
                match="none falls back to the API",
            ):
                await router_service.resolve_router_for_organization(
                    session,
                    router_id=strict_router.id,
                    organization_id=organization_id,
                )
            assert stored.credential.credential_scope == "user"
            assert stored.credential.owner_user_id == bootstrapped.user_id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_claude_code_harness_scopes_anthropic_personal_oauth() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_claude_oauth",
                    email="router-claude-oauth@example.test",
                    display_name="Router Claude OAuth",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Claude Code OAuth Router",
                enabled_models=["anthropic/claude-opus-5"],
                provider_keys={"anthropic": "sk-ant-api-fallback"},
                fast_models=["anthropic/claude-opus-5"],
                # No API fallback: a non-Claude Code client still uses the API
                # credential, since the subscription cannot serve it at all.
                subscription_providers=["anthropic"],
            )
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="sk-ant-oat-personal",
                refresh_token="anthropic-refresh",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            stored = await OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            ).upsert_oauth_credential(
                session,
                organization_id,
                name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=bootstrapped.user_id,
            )

            generic = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            claude_code = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
                client_harness="claude_code",
            )

            assert generic is not None
            assert generic.provider_keys == {"anthropic": "sk-ant-api-fallback"}
            assert generic.fast_models == ("anthropic/claude-opus-5",)
            assert generic.provider_key_sources == {"anthropic": "user"}
            assert claude_code is not None
            # The plan serves the model; with no API fallback the router's key
            # is not sent at all.
            assert claude_code.provider_keys == {}
            assert claude_code.provider_key_sources == {}
            assert claude_code.fast_models == ()
            assert generic.provider_credentials == {}
            assert claude_code.provider_credentials == {
                "anthropic/claude-opus-5": {
                    "apiKey": "sk-ant-oat-personal",
                    "subscription": "anthropic_claude_code",
                    "credentialId": stored.credential.id,
                }
            }
            assert claude_code.model_fallbacks == {}
            config = claude_code.model_configs["anthropic/claude-opus-5"]
            assert config.provider == "anthropic"
            assert config.api == "anthropic-messages"
            assert config.base_url == "https://api.anthropic.com"
            assert config.supports_fast_mode is False
            assert config.fast_mode is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_muse_code_harness_scopes_meta_personal_oauth() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_muse_oauth",
                    email="router-muse-oauth@example.test",
                    display_name="Router Muse OAuth",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Muse Code OAuth Router",
                enabled_models=["meta/muse-spark-1.3"],
                provider_keys={"meta": "meta-api-fallback"},
                subscription_providers=["meta"],
            )
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.META_MUSE,
                access_token="meta-minted-key",
                refresh_token="meta-sign-in-token",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            stored = await OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            ).upsert_oauth_credential(
                session,
                organization_id,
                name="META_MUSE_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=bootstrapped.user_id,
            )

            generic = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            claude_code = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
                client_harness="claude_code",
            )
            muse_code = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
                client_harness="muse_code",
            )

            for other in (generic, claude_code):
                assert other is not None
                assert other.provider_keys == {"meta": "meta-api-fallback"}
                assert other.provider_key_sources == {"meta": "user"}
                assert other.provider_credentials == {}
            assert muse_code is not None
            assert muse_code.provider_keys == {}
            assert muse_code.provider_credentials["meta/muse-spark-1.3"] == {
                "apiKey": "meta-minted-key",
                "subscription": "meta_muse",
                "credentialId": stored.credential.id,
            }
            assert muse_code.model_configs["meta/muse-spark-1.3"].provider == "meta"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_personal_subscriptions_serve_without_a_paid_plan() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_plan_gate",
                    email="router-plan-gate@example.test",
                    display_name="Router Plan Gate",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Plan Gate Router",
                enabled_models=["anthropic/claude-opus-5"],
                provider_keys={"anthropic": "sk-ant-api-router"},
                # The subscription-only shape the CLI creates: no fallback.
                subscription_providers=["anthropic"],
            )
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="sk-ant-oat-personal",
                refresh_token="anthropic-refresh",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            await OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            ).upsert_oauth_credential(
                session,
                organization_id,
                name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=bootstrapped.user_id,
            )

            async def resolve() -> ResolvedModelRouter:
                resolved = await router_service.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=routing_key.api_key,
                    client_harness="claude_code",
                )
                assert resolved is not None
                return resolved

            # Gateway: no plan is needed for a connected subscription to serve.
            resolved = await resolve()
            assert resolved.provider_keys == {}
            plan = resolved.provider_credentials["anthropic/claude-opus-5"]
            assert plan["apiKey"] == "sk-ant-oat-personal"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_stores_fast_mode_on_enabled_model_link() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    model_id = "openai/gpt-5.6-terra"
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_fast_mode_storage",
                    email="router-fast-mode-storage@example.test",
                    display_name="Router Fast Mode Storage",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            created = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Fast Mode Storage Router",
                enabled_models=[model_id],
                provider_keys={"openai": "sk-openai"},
                fast_models=[model_id],
            )

            enabled_model = await session.get(
                ModelRouterEnabledModel,
                (created.id, model_id),
            )
            assert enabled_model is not None
            assert enabled_model.fast_mode is True

            preserved = await router_service.update_router(
                session,
                organization_id,
                created.id,
                user_id=bootstrapped.user_id,
                name="Fast Mode Storage Router Renamed",
                enabled_models=[model_id],
                provider_keys={},
            )
            session.expire_all()
            enabled_model = await session.get(
                ModelRouterEnabledModel,
                (created.id, model_id),
            )
            assert enabled_model is not None
            assert enabled_model.fast_mode is True
            assert preserved.fast_models == (model_id,)

            disabled = await router_service.update_router(
                session,
                organization_id,
                created.id,
                user_id=bootstrapped.user_id,
                name=preserved.name,
                enabled_models=[model_id],
                provider_keys={},
                fast_models=[],
            )
            session.expire_all()
            enabled_model = await session.get(
                ModelRouterEnabledModel,
                (created.id, model_id),
            )
            assert enabled_model is not None
            assert enabled_model.fast_mode is False
            assert disabled.fast_models == ()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_personal_oauth_refresh_failure_uses_only_configured_fallback() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_FailingOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_refresh_fallback",
                    email="router-refresh-fallback@example.test",
                    display_name="Router Refresh Fallback",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                access_token="expired-oauth-access",
                refresh_token="expired-oauth-refresh",
                expires_at=datetime.now(tz=UTC) - timedelta(minutes=1),
            )
            credential_service = OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            )
            await credential_service.upsert_oauth_credential(
                session,
                organization_id,
                name="OPENAI_CODEX_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=bootstrapped.user_id,
            )
            fallback_router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Refresh Fallback Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-refresh-fallback"},
                subscription_providers=["openai"],
                subscription_api_fallback_models=["openai/gpt-5.6-sol"],
            )
            strict_router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Refresh Strict Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-unused-fallback"},
                subscription_providers=["openai"],
            )

            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=fallback_router.id,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
            )
            assert resolved is not None
            assert resolved.provider_keys == {"openai": "sk-refresh-fallback"}
            with pytest.raises(
                PersonalSubscriptionUnavailableError,
                match="none falls back to the API",
            ):
                await router_service.resolve_router_for_organization(
                    session,
                    router_id=strict_router.id,
                    organization_id=organization_id,
                    user_id=bootstrapped.user_id,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_uses_managed_provider_keys() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        {
            "OPENAI_API_KEY": " managed-openai ",
            "FIREWORKS_API_KEY": "managed-fireworks",
        }
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_managed",
                    email="router-managed@example.test",
                    display_name="Router Managed",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await _create_unassigned_routing_key(
                session,
                organization_service,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Managed Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={},
                provider_key_sources={"openai": "managed"},
            )
            resolved = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
            updated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Mixed Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "deepseek-ai/DeepSeek-V4-Pro-0813",
                ],
                provider_keys={"fireworks": "sk-user-fireworks"},
                provider_key_sources={
                    "openai": "managed",
                    "fireworks": "user",
                },
            )
            mixed_resolved = await router_service.resolve_router(
                session,
                router_id=router.id,
                plaintext_api_key=routing_key.api_key,
            )
    finally:
        await engine.dispose()

    assert router.providers == ("openai",)
    assert router.provider_key_sources == {"openai": "managed"}
    assert resolved is not None
    assert resolved.provider_keys == {"openai": "managed-openai"}
    assert resolved.provider_key_sources == {"openai": "managed"}
    assert updated.providers == ("fireworks", "openai")
    assert updated.provider_key_sources == {
        "openai": "managed",
        "fireworks": "user",
    }
    assert mixed_resolved is not None
    assert mixed_resolved.provider_keys == {
        "openai": "managed-openai",
        "fireworks": "sk-user-fireworks",
    }
    assert mixed_resolved.provider_key_sources == {
        "openai": "managed",
        "fireworks": "user",
    }


@pytest.mark.asyncio
async def test_model_router_service_clamps_stale_catalog_thinking_levels() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        {"OPENAI_API_KEY": "managed-openai"}
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_stale_thinking",
                    email="router-stale-thinking@example.test",
                    display_name="Router Stale Thinking",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Stale Thinking Router",
                enabled_models=["openai/gpt-5.6-terra"],
                provider_keys={},
                provider_key_sources={"openai": "managed"},
            )
            record = await session.get(ModelRouter, router.id)
            assert record is not None
            record.model_thinking_levels = {"openai/gpt-5.6-terra": ["minimal"]}
            await session.commit()

            summary = await router_service.get_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
            )
            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
    finally:
        await engine.dispose()

    assert summary.model_thinking_levels == {"openai/gpt-5.6-terra": ["off"]}
    assert resolved is not None
    assert resolved.model_thinking_levels == {"openai/gpt-5.6-terra": ["off"]}


@pytest.mark.asyncio
async def test_model_router_service_omits_models_missing_execution_configs() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        {"OPENAI_API_KEY": "managed-openai"}
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_delisted_model",
                    email="router-delisted-model@example.test",
                    display_name="Router Delisted Model",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Delisted Model Router",
                enabled_models=["openai/gpt-5.6-sol", "openai/gpt-5.6-terra"],
                provider_keys={},
                provider_key_sources={"openai": "managed"},
            )
            removed_link = await session.get(
                ModelRouterEnabledModel,
                (router.id, "openai/gpt-5.6-terra"),
            )
            assert removed_link is not None
            await session.delete(removed_link)
            await session.flush()
            session.add(
                ModelRouterEnabledModel(
                    router_id=router.id,
                    model_id="openai/delisted-model",
                    provider="openai",
                    row_index=removed_link.row_index,
                )
            )
            await session.commit()

            summary = await router_service.get_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
            )
            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
    finally:
        await engine.dispose()

    assert summary.enabled_models == (
        "openai/gpt-5.6-sol",
        "openai/delisted-model",
    )
    assert resolved is not None
    assert resolved.enabled_models == ("openai/gpt-5.6-sol",)
    assert resolved.model_thinking_levels == {
        "openai/gpt-5.6-sol": ["off", "low", "medium", "high", "xhigh", "max"]
    }
    assert set(resolved.model_configs) == {"openai/gpt-5.6-sol"}


@pytest.mark.asyncio
async def test_model_router_service_rejects_provider_key_with_managed_source() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        {"OPENAI_API_KEY": "managed-openai"}
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_managed_conflict",
                    email="router-managed-conflict@example.test",
                    display_name="Router Managed Conflict",
                ),
            )
            with pytest.raises(ValueError, match="must be omitted"):
                await router_service.create_router(
                    session,
                    bootstrapped.organizations[0].id,
                    user_id=bootstrapped.user_id,
                    name="Managed Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": "sk-user-openai"},
                    provider_key_sources={"openai": "managed"},
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_rejects_missing_managed_provider_key() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services({})
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_missing_managed",
                    email="router-missing-managed@example.test",
                    display_name="Router Missing Managed",
                ),
            )
            with pytest.raises(ValueError, match="Dari-managed OpenAI"):
                await router_service.create_router(
                    session,
                    bootstrapped.organizations[0].id,
                    user_id=bootstrapped.user_id,
                    name="Managed Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={},
                    provider_key_sources={"openai": "managed"},
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_provider_source_validation_edges() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_source_edges",
                    email="router-source-edges@example.test",
                    display_name="Router Source Edges",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            source_error_cases = [
                (
                    {"bad": "managed"},
                    "do not match any enabled model",
                ),
                ({"openai": 123}, "must be 'user' or 'managed'"),
                ({"openai": "bad"}, "must be 'user' or 'managed'"),
            ]
            for provider_key_sources, message in source_error_cases:
                with pytest.raises(ValueError, match=message):
                    await router_service.create_router(
                        session,
                        organization_id,
                        user_id=bootstrapped.user_id,
                        name="Router",
                        enabled_models=["openai/gpt-5.6-sol"],
                        provider_keys={},
                        provider_key_sources=provider_key_sources,
                    )

            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-openai"},
            )
            assert router.provider_key_sources == {"openai": "user"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_allows_unrelated_update_after_managed_key_removed() -> (
    None
):
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
    )
    managed_key_resolver = _FakeManagedKeyResolver({"OPENAI_API_KEY": "managed-openai"})
    router_service = ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        managed_key_resolver=managed_key_resolver,
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_managed_unrelated_update",
                    email="router-managed-unrelated-update@example.test",
                    display_name="Router Managed Unrelated Update",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await _create_unassigned_routing_key(
                session,
                organization_service,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Mixed Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={"anthropic": "sk-anthropic"},
                provider_key_sources={
                    "openai": "managed",
                    "anthropic": "user",
                },
            )
            managed_key_resolver._keys.clear()
            updated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Mixed Router Renamed",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={"anthropic": "sk-anthropic-rotated"},
                provider_key_sources={
                    "openai": "managed",
                    "anthropic": "user",
                },
            )
            with pytest.raises(ValueError, match="Dari-managed OpenAI"):
                await router_service.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=routing_key.api_key,
                )
    finally:
        await engine.dispose()

    assert updated.name == "Mixed Router Renamed"
    assert updated.provider_key_sources == {
        "anthropic": "user",
        "openai": "managed",
    }


@pytest.mark.asyncio
async def test_model_router_service_validation_edges() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_edges",
                    email="router-edges@example.test",
                    display_name="Router Edges",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            with pytest.raises(ValueError, match="Router name"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name=" ",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": "sk-openai"},
                )
            with pytest.raises(ValueError, match="At least one model"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=[],
                    provider_keys={"openai": "sk-openai"},
                )
            for model_id in ("bad-model", "openai/not-in-catalog"):
                with pytest.raises(ValueError, match="Unsupported routing model"):
                    await router_service.create_router(
                        session,
                        organization_id,
                        user_id=bootstrapped.user_id,
                        name="Router",
                        enabled_models=[model_id],
                        provider_keys={"openai": "sk-openai"},
                    )
            with pytest.raises(
                ValueError,
                match="do not match any enabled model",
            ):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"bad": "sk-bad"},
                )
            with pytest.raises(ValueError, match="At least one provider key"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": ""},
                )
            with pytest.raises(
                ValueError,
                match="do not match any enabled model",
            ):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"anthropic": "sk-anthropic"},
                )
            with pytest.raises(ValueError, match="must be a string"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": 123},
                )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={"openai": "sk-openai"},
            )
            with pytest.raises(ValueError, match="Provider key for Anthropic"):
                await router_service.update_router(
                    session,
                    organization_id,
                    router.id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["anthropic/claude-sonnet-5"],
                    provider_keys={"anthropic": ""},
                )
    finally:
        await engine.dispose()


def test_provider_for_model() -> None:
    assert provider_for_model("openai/gpt-5.6-sol") == "openai"
    assert provider_for_model("anthropic/claude-fable-5") == "anthropic"
    assert provider_for_model("anthropic/claude-sonnet-5") == "anthropic"
    assert provider_for_model("deepseek-ai/DeepSeek-V4-Pro-0813") == "fireworks"
    assert provider_for_model("meta/muse-spark-1.2") == "meta"
    with pytest.raises(ValueError, match="Unsupported routing model"):
        provider_for_model("gpt-4.1-mini")


@pytest.fixture
def thinking_model_configs() -> dict[str, RouterModelExecutionConfig]:
    return {
        "openai/test-model": RouterModelExecutionConfig(
            provider="openai",
            native_model_id="test-model",
            api="openai-responses",
            base_url="https://api.openai.com/v1",
            context_window=128_000,
            cost=RouterModelCost(input=1, output=2),
            supported_thinking_levels=("off", "medium"),
            average_output_tokens={"off": 1200, "medium": 2500},
            supports_managed_key=True,
        )
    }


@pytest.mark.parametrize(
    ("value", "current", "message"),
    [
        (None, [], "object keyed by model ID"),
        ({}, None, "exactly the router's enabled models"),
        ({"openai/test-model": "off"}, None, "must be a list"),
        ({"openai/test-model": [1]}, None, "must be strings"),
        ({"openai/test-model": ["turbo"]}, None, "must be one of"),
        ({"openai/test-model": []}, None, "enable at least one"),
    ],
)
def test_model_thinking_level_validation_errors(
    thinking_model_configs: dict[str, RouterModelExecutionConfig],
    value: object,
    current: object,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _normalize_model_thinking_levels(
            value,
            models=("openai/test-model",),
            model_configs=thinking_model_configs,
            current=current,
        )


def test_model_thinking_levels_apply_catalog_aliases_to_stale_state() -> None:
    config = RouterModelExecutionConfig(
        provider="fireworks",
        native_model_id="accounts/fireworks/models/glm-5p2",
        api="openai-completions",
        base_url="https://api.fireworks.ai/inference/v1",
        context_window=1_048_575,
        cost=RouterModelCost(input=1.4, output=4.4),
        supported_thinking_levels=("off", "high", "max"),
        average_output_tokens={"off": 295, "high": 295, "max": 295},
        thinking_level_aliases={"low": "high", "medium": "high"},
        supports_managed_key=True,
    )

    assert _normalize_model_thinking_levels(
        None,
        models=("zai-org/GLM-5.2",),
        model_configs={"zai-org/GLM-5.2": config},
        current={"zai-org/GLM-5.2": ["low", "medium"]},
    ) == {"zai-org/GLM-5.2": ["high"]}


def test_normalize_model_output_token_overrides_explicit_and_sparse() -> None:
    thinking_levels = {
        "openai/gpt-5.6-sol": ["off"],
        "anthropic/claude-sonnet-5": ["medium", "high"],
    }
    models = ("openai/gpt-5.6-sol", "anthropic/claude-sonnet-5")

    assert (
        _normalize_model_output_token_overrides(
            None,
            models=models,
            model_thinking_levels=thinking_levels,
        )
        == {}
    )
    # Sparse by design: one model, one level, and level keys normalize to the
    # canonical effort ordering.
    assert _normalize_model_output_token_overrides(
        {"anthropic/claude-sonnet-5": {" HIGH ": 900, "medium": 700}},
        models=models,
        model_thinking_levels=thinking_levels,
    ) == {"anthropic/claude-sonnet-5": {"medium": 700, "high": 900}}
    # An explicit empty object clears every override.
    assert (
        _normalize_model_output_token_overrides(
            {},
            models=models,
            model_thinking_levels=thinking_levels,
            current={"openai/gpt-5.6-sol": {"off": 123}},
        )
        == {}
    )


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("not-a-dict", "must be an object keyed by model ID"),
        ({1: {"off": 5}}, "keys must be model ID strings"),
        (
            {"openai/other-model": {"off": 5}},
            "may only contain the router's enabled models",
        ),
        (
            {"openai/gpt-5.6-sol": ["off"]},
            "must be an object keyed by thinking level",
        ),
        ({"openai/gpt-5.6-sol": {2: 5}}, "levels for model .* must be strings"),
        (
            {"openai/gpt-5.6-sol": {"bogus": 5}},
            "must be one of",
        ),
        (
            {"openai/gpt-5.6-sol": {"high": 5}},
            "is not an enabled thinking level",
        ),
        ({"openai/gpt-5.6-sol": {"off": 0}}, "must be a positive integer"),
        ({"openai/gpt-5.6-sol": {"off": -3}}, "must be a positive integer"),
        ({"openai/gpt-5.6-sol": {"off": True}}, "must be a positive integer"),
        ({"openai/gpt-5.6-sol": {"off": 1.5}}, "must be a positive integer"),
        (
            {"openai/gpt-5.6-sol": {"off": ROUTER_OUTPUT_TOKEN_OVERRIDE_MAX + 1}},
            "must be a positive integer",
        ),
        (
            {"openai/gpt-5.6-sol": {"off": 5, "OFF": 6}},
            "duplicate thinking level",
        ),
    ],
)
def test_normalize_model_output_token_overrides_validation_errors(
    value: object, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _normalize_model_output_token_overrides(
            value,
            models=("openai/gpt-5.6-sol",),
            model_thinking_levels={"openai/gpt-5.6-sol": ["off"]},
        )


def test_normalize_model_output_token_overrides_prunes_stale_state() -> None:
    # Stored state replays leniently: disabled models and levels drop, and
    # malformed stored values are discarded instead of failing the router.
    assert _normalize_model_output_token_overrides(
        None,
        models=("openai/gpt-5.6-sol",),
        model_thinking_levels={"openai/gpt-5.6-sol": ["off"]},
        current={
            "openai/gpt-5.6-sol": {"off": 150, "high": 260, "max": 0},
            "anthropic/claude-sonnet-5": {"high": 465},
            "openai/broken": "not-a-dict",
        },
    ) == {"openai/gpt-5.6-sol": {"off": 150}}


def test_normalize_model_output_token_overrides_never_fails_on_stored_garbage() -> None:
    # A corrupted row must degrade to no-override on read-back, never raise:
    # summary and resolve replay stored state on every request.
    kwargs = {
        "models": ("openai/gpt-5.6-sol",),
        "model_thinking_levels": {"openai/gpt-5.6-sol": ["off"]},
    }
    assert (
        _normalize_model_output_token_overrides(None, current="garbage", **kwargs) == {}
    )
    assert _normalize_model_output_token_overrides(None, current=[1, 2], **kwargs) == {}
    assert (
        _normalize_model_output_token_overrides(None, current={7: {"off": 5}}, **kwargs)
        == {}
    )
    assert (
        _normalize_model_output_token_overrides(
            None, current={"openai/gpt-5.6-sol": {3: 5, "bogus": 7}}, **kwargs
        )
        == {}
    )
    # Case-duplicate stored levels keep the first occurrence instead of raising.
    assert _normalize_model_output_token_overrides(
        None,
        current={"openai/gpt-5.6-sol": {"off": 5, " OFF ": 9}},
        **kwargs,
    ) == {"openai/gpt-5.6-sol": {"off": 5}}


def test_merged_average_output_tokens() -> None:
    catalog = {"off": 99, "high": 260}
    assert _merged_average_output_tokens(catalog, None) is catalog
    assert _merged_average_output_tokens(catalog, {}) is catalog
    assert _merged_average_output_tokens(catalog, {"high": 900}) == {
        "off": 99,
        "high": 900,
    }
    # Custom models have no catalog averages; an override alone enables the
    # fixed-turn estimate for its levels.
    assert _merged_average_output_tokens(None, {"off": 512}) == {"off": 512}


def test_stored_custom_router_config_applies_catalog_thinking_level_aliases() -> None:
    model_id = "zai-org/GLM-5.2"
    config = RouterModelExecutionConfig(
        provider="fireworks",
        native_model_id="accounts/fireworks/models/glm-5p2",
        api="openai-completions",
        base_url="https://api.fireworks.ai/inference/v1",
        context_window=1_048_575,
        cost=RouterModelCost(input=1.4, output=4.4),
        supported_thinking_levels=("off", "high", "max"),
        average_output_tokens={"off": 295, "high": 295, "max": 295},
        thinking_level_aliases={"low": "high", "medium": "high"},
        supports_managed_key=True,
    )
    stored = {
        "rules": [
            {
                "when": "routine implementation",
                "use": model_id,
                "thinking_level": "low",
            }
        ],
    }

    normalized = _stored_custom_router_config(
        stored,
        model_configs={model_id: config},
    )

    assert normalized is not None
    assert normalized.to_json() == {
        "rules": [
            {
                "when": "routine implementation",
                "use": model_id,
                "thinking_level": "high",
            }
        ],
    }
    normalized.require_enabled_model_thinking_levels({model_id: ["high"]})
    with pytest.raises(ValueError, match="thinking level 'low' must be enabled"):
        CustomRouterConfig.normalize(stored, {model_id: ["high"]})


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("off", "must be a list"),
        (["off", 1], "must be a string"),
        (["turbo"], "must be one of"),
        ([], "at least one thinking level"),
    ],
)
def test_catalog_thinking_level_validation_errors(value: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _normalize_supported_thinking_levels(value, label="Test model levels")


@pytest.mark.parametrize(
    ("value", "supported_levels", "message"),
    [
        ([], ("off",), "must be an object"),
        ({1: 1200}, ("off",), "keys must be strings"),
        ({"turbo": 1200}, ("off",), "must be one of"),
        ({"off": True}, ("off",), "positive integer"),
        ({"off": 0}, ("off",), "positive integer"),
        ({"off": 1200, " OFF ": 1300}, ("off",), "duplicate thinking level"),
        ({"off": 1200}, None, "requires supported_thinking_levels"),
        ({"off": 1200}, ("off", "medium"), "exactly the model's supported"),
    ],
)
def test_catalog_average_output_token_validation_errors(
    value: object,
    supported_levels: tuple[str, ...] | None,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _normalize_average_output_tokens(
            value,
            supported_levels=supported_levels,
            label="Test output tokens",
        )


def test_catalog_average_output_tokens_normalize_thinking_level_keys() -> None:
    assert _normalize_average_output_tokens(
        {" OFF ": 1200, "Medium": 2500},
        supported_levels=("off", "medium"),
        label="Test output tokens",
    ) == {"off": 1200, "medium": 2500}


@pytest.mark.parametrize(
    ("value", "supported_levels", "message"),
    [
        ([], ("off", "high"), "must be an object"),
        ({"low": "high"}, None, "requires supported_thinking_levels"),
        ({"turbo": "high"}, ("off", "high"), "key 'turbo' must be one of"),
        ({"low": "turbo"}, ("off", "high"), "must be one of"),
        ({"high": "high"}, ("off", "high"), "already a supported"),
        ({"low": "medium"}, ("off", "high"), "must map to a supported"),
        ({}, ("off", "high"), "at least one thinking-level alias"),
    ],
)
def test_catalog_thinking_level_alias_validation_errors(
    value: object,
    supported_levels: tuple[str, ...] | None,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _normalize_thinking_level_aliases(
            value,
            supported_levels=supported_levels,
            label="Test aliases",
        )


@pytest.mark.parametrize(
    ("value", "supported_levels", "message"),
    [
        (1, ("off",), "must be a string"),
        ("turbo", ("off",), "must be one of"),
        ("high", ("off",), "must be one of the model's supported"),
        ("off", None, "must be one of the model's supported"),
    ],
)
def test_catalog_default_thinking_level_validation_errors(
    value: object,
    supported_levels: tuple[str, ...] | None,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        _normalize_default_thinking_level(
            value,
            supported_levels=supported_levels,
            label="Test default",
        )


def test_catalog_execution_metadata_validation_errors() -> None:
    # Every catalog entry must declare its provider-native id explicitly.
    fireworks = RouterModelCatalogEntry(
        id="example-ai/model",
        provider="fireworks",
        display_name="Example",
        cost=RouterModelCost(input=1, output=2),
    )
    custom = RouterModelCatalogEntry(
        id="acme/example",
        provider="acme",
        native_model_id="example",
        display_name="Example",
        cost=RouterModelCost(input=1, output=2),
    )
    built_in = RouterModelCatalogEntry(
        id="openai/example",
        provider="openai",
        native_model_id="example",
        display_name="Example",
        supported_thinking_levels=("off",),
        cost=RouterModelCost(input=1, output=2),
    )

    with pytest.raises(ValueError, match="missing native_model_id"):
        _validate_platform_execution_metadata(fireworks)
    with pytest.raises(ValueError, match="missing native_model_id"):
        _execution_config_from_entry(fireworks)
    with pytest.raises(ValueError, match="missing base_url"):
        _validate_platform_execution_metadata(custom)
    with pytest.raises(ValueError, match="missing context_window"):
        _validate_platform_execution_metadata(built_in)
    with pytest.raises(ValueError, match="missing average_output_tokens"):
        _validate_platform_execution_metadata(
            dataclasses.replace(built_in, context_window=128_000)
        )
    with pytest.raises(ValueError, match="missing default_thinking_level"):
        _validate_platform_execution_metadata(
            dataclasses.replace(
                built_in,
                context_window=128_000,
                average_output_tokens={"off": 99},
            )
        )
    assert _default_api("acme") == "openai-completions"
    assert _default_base_url("acme") is None
    with pytest.raises(ValueError, match="non-empty string"):
        _required_string("", "Model ID")
    with pytest.raises(ValueError, match="must be a string"):
        _optional_string(1, "Display name")
    with pytest.raises(ValueError, match="HTTPS URL"):
        _optional_base_url("https://example.com:bad", "Base URL")
    with pytest.raises(ValueError, match="must start with a lowercase letter"):
        _validate_provider_name("Bad Provider", label="Provider")


def test_router_catalog_wraps_invalid_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    invalid_path = tmp_path / "router-model-catalog.json"
    invalid_path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(
        routing_model_catalog_loader,
        "ROUTER_MODEL_CATALOG_PATH",
        invalid_path,
    )
    routing_model_catalog_loader.catalog_document.cache_clear()

    with pytest.raises(RuntimeError, match="Invalid router model catalog"):
        routing_model_catalog_loader.catalog_document()


def test_router_provider_model_mappings_wrap_invalid_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    invalid_path = tmp_path / "provider-model-mappings.json"
    invalid_path.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(
        routing_model_catalog_loader,
        "ROUTER_PROVIDER_MODEL_MAPPINGS_PATH",
        invalid_path,
    )
    routing_model_catalog_loader.provider_model_mappings_document.cache_clear()

    with pytest.raises(RuntimeError, match="Invalid router provider model mappings"):
        routing_model_catalog_loader.provider_model_mappings_document()


def test_normalize_fast_models_validates_capability_and_enabled_models() -> None:
    configs = {
        "openai/gpt-5.6-terra": RouterModelExecutionConfig(
            provider="openai",
            native_model_id="gpt-5.6-terra",
            api="openai-responses",
            base_url="https://api.openai.com/v1",
            context_window=1_050_000,
            cost=RouterModelCost(input=2.5, output=15),
            supported_thinking_levels=("off", "high"),
            supports_managed_key=True,
            supports_fast_mode=True,
            fast_mode_cost=RouterModelCost(input=5, output=30),
        ),
        "openai/gpt-5.6-sol": RouterModelExecutionConfig(
            provider="openai",
            native_model_id="gpt-4.1-mini",
            api="openai-responses",
            base_url="https://api.openai.com/v1",
            context_window=1_047_576,
            cost=RouterModelCost(input=0.4, output=1.6),
            supported_thinking_levels=("off",),
            supports_managed_key=True,
        ),
    }
    models = ("openai/gpt-5.6-terra", "openai/gpt-5.6-sol")

    assert _normalize_fast_models(
        ["openai/gpt-5.6-terra", "openai/gpt-5.6-terra"],
        models=models,
        model_configs=configs,
    ) == ("openai/gpt-5.6-terra",)
    with pytest.raises(ValueError, match="does not support Fast Mode"):
        _normalize_fast_models(
            ["openai/gpt-5.6-sol"],
            models=models,
            model_configs=configs,
        )
    with pytest.raises(ValueError, match="must be one of the router's enabled models"):
        _normalize_fast_models(
            ["anthropic/claude-opus-5"],
            models=models,
            model_configs=configs,
        )

    assert (
        _normalize_fast_models(
            None,
            models=("openai/gpt-5.6-sol",),
            model_configs=configs,
            current=("openai/gpt-5.6-terra",),
        )
        == ()
    )


@pytest.mark.asyncio
async def test_router_model_execution_configs_skip_unknown_models() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            configs = await router_model_execution_configs(
                session,
                ("openai/gpt-5.6-sol", "openai/not-in-catalog"),
            )
    finally:
        await engine.dispose()
    assert set(configs) == {"openai/gpt-5.6-sol"}


@pytest.mark.asyncio
async def test_router_model_execution_configs_skip_unavailable_provider_bindings() -> (
    None
):
    engine, session_factory = await _build_sqlite_engine_and_factory()
    try:
        async with session_factory() as session:
            configs = await router_model_execution_configs(
                session,
                ("openai/gpt-5.6-sol", "anthropic/claude-fable-5"),
                model_providers={
                    "openai/gpt-5.6-sol": "removed-provider",
                    "anthropic/claude-fable-5": "openrouter",
                },
            )
    finally:
        await engine.dispose()

    assert set(configs) == {"anthropic/claude-fable-5"}
    assert configs["anthropic/claude-fable-5"].provider == "openrouter"


def test_custom_router_config_validation_edges() -> None:
    enabled = {
        "openai/gpt-5.6-sol": ["off"],
        "anthropic/claude-sonnet-5": ["medium", "high"],
    }
    canonical = CustomRouterConfig.normalize(
        {
            "rules": [
                {
                    "when": "  planning and architecture  ",
                    "use": "anthropic/claude-sonnet-5",
                    "thinking_level": "medium",
                },
                {
                    "when": "implementation",
                    "use": " openai/gpt-5.6-sol ",
                    "thinking_level": "off",
                },
            ],
        },
        enabled,
    )
    assert canonical.to_json() == {
        "rules": [
            {
                "when": "planning and architecture",
                "use": "anthropic/claude-sonnet-5",
                "thinking_level": "medium",
            },
            {
                "when": "implementation",
                "use": "openai/gpt-5.6-sol",
                "thinking_level": "off",
            },
        ],
    }

    for config, message in [
        ({"rules": []}, r"rules must be a non-empty array"),
        ({"rules": "planning"}, r"rules must be a non-empty array"),
        (
            {
                "rules": [
                    {
                        "when": "planning",
                        "use": "openai/gpt-5.6-sol",
                        "thinking_level": "off",
                    }
                ]
                * 21,
            },
            r"at most 20 rules",
        ),
        (
            {
                "rules": [
                    {
                        "when": "planning",
                        "use": "openai/gpt-5.6-sol",
                        "thinking_level": "off",
                    }
                ],
                "extra": 1,
            },
            r"Unknown custom_config fields: extra",
        ),
        (
            {"rules": [{"when": "planning", "use": "openai/gpt-5.6-sol", "x": 1}]},
            r"Unknown custom_config.rules\[0\] fields: x",
        ),
        (
            {
                "rules": [
                    {
                        "when": "  ",
                        "use": "openai/gpt-5.6-sol",
                        "thinking_level": "off",
                    }
                ]
            },
            r"rules\[0\].when",
        ),
        (
            {"rules": [{"when": "p" * 501, "use": "openai/gpt-5.6-sol"}]},
            r"at most 500 characters",
        ),
        ({"rules": [{"when": "planning", "use": ""}]}, r"rules\[0\].use"),
        (
            {
                "rules": [
                    {
                        "when": "planning",
                        "use": "openai/not-enabled",
                        "thinking_level": "medium",
                    }
                ]
            },
            r"rules\[0\] must use one of the router's enabled models",
        ),
        (
            {
                "rules": [
                    {
                        "when": "planning",
                        "use": "openai/gpt-5.6-sol",
                        "thinking_level": "high",
                    }
                ]
            },
            r"thinking level 'high' must be enabled",
        ),
        (
            {
                "rules": [
                    {
                        "when": "planning",
                        "use": "openai/gpt-5.6-sol",
                        "thinking_level": "off",
                    }
                ],
                "default": "openai/gpt-5.6-sol",
            },
            r"Unknown custom_config fields: default",
        ),
    ]:
        with pytest.raises(ValueError, match=message):
            CustomRouterConfig.normalize(config, enabled)


def test_custom_router_config_from_storage_defaults_legacy_targets_to_auto() -> None:
    assert CustomRouterConfig.from_storage(None) is None
    stored = CustomRouterConfig.from_storage(
        {
            "rules": [
                {
                    "when": "planning",
                    "use": "openai/gpt-5.6-sol",
                }
            ],
            "default": "openai/gpt-5.6-sol",
            "legacy_field": True,
        }
    )
    assert stored is not None
    assert stored.to_json() == {
        "rules": [
            {
                "when": "planning",
                "use": "openai/gpt-5.6-sol",
                "thinking_level": None,
            }
        ],
    }


@pytest.mark.asyncio
async def test_model_router_service_custom_strategy_lifecycle() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    custom_config = {
        "rules": [
            {
                "when": "planning and architecture",
                "use": "anthropic/claude-sonnet-5",
                "thinking_level": "medium",
            },
            {
                "when": "implementation",
                "use": "openai/gpt-5.6-sol",
                "thinking_level": "off",
            },
        ],
    }
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_custom",
                    email="router-custom@example.test",
                    display_name="Router Custom",
                ),
            )
            organization_id = bootstrapped.organizations[0].id

            custom_router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Custom Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
                routing_strategy="custom",
                custom_config=dict(custom_config),
            )
            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=custom_router.id,
                organization_id=organization_id,
            )
            # An update that does not resend the config keeps the stored rules.
            renamed = await router_service.update_router(
                session,
                organization_id,
                custom_router.id,
                user_id=bootstrapped.user_id,
                name="Custom Router Renamed",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={},
            )
            # Stored rules are re-validated against the updated model list.
            with pytest.raises(ValueError, match="enabled models"):
                await router_service.update_router(
                    session,
                    organization_id,
                    custom_router.id,
                    user_id=bootstrapped.user_id,
                    name="Custom Router Renamed",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={},
                )
            switched_to_dari = await router_service.update_router(
                session,
                organization_id,
                custom_router.id,
                user_id=bootstrapped.user_id,
                name="Custom Router Renamed",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={},
                routing_strategy="dari",
            )
            with pytest.raises(ValueError, match="requires a custom_config"):
                await router_service.update_router(
                    session,
                    organization_id,
                    custom_router.id,
                    user_id=bootstrapped.user_id,
                    name="Custom Router Renamed",
                    enabled_models=[
                        "openai/gpt-5.6-sol",
                        "anthropic/claude-sonnet-5",
                    ],
                    provider_keys={},
                    routing_strategy="custom",
                )
            switched_back = await router_service.update_router(
                session,
                organization_id,
                custom_router.id,
                user_id=bootstrapped.user_id,
                name="Custom Router Renamed",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={},
                routing_strategy="custom",
                custom_config=dict(custom_config),
            )
            with pytest.raises(ValueError, match="routing_strategy is 'custom'"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Bad Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": "sk-openai"},
                    custom_config=dict(custom_config),
                )
            with pytest.raises(ValueError, match="requires a custom_config"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Bad Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": "sk-openai"},
                    routing_strategy="custom",
                )
    finally:
        await engine.dispose()

    assert custom_router.routing_strategy == "custom"
    assert custom_router.custom_config is not None
    assert custom_router.custom_config.to_json() == custom_config
    assert resolved is not None
    assert resolved.routing_strategy == "custom"
    assert resolved.custom_config is not None
    assert resolved.custom_config.to_json() == custom_config
    assert renamed.routing_strategy == "custom"
    assert renamed.custom_config is not None
    assert renamed.custom_config.to_json() == custom_config
    assert switched_to_dari.routing_strategy == "dari"
    assert switched_to_dari.custom_config is None
    assert switched_back.routing_strategy == "custom"
    assert switched_back.custom_config is not None
    assert switched_back.custom_config.to_json() == custom_config


@pytest.mark.asyncio
async def test_model_router_service_output_token_overrides_lifecycle() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=InsecureTestCredentialCipher(),
            oauth_client=_UnexpectedOAuthRefresh(),
        ),
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_overrides",
                    email="router-overrides@example.test",
                    display_name="Router Overrides",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_acme_overrides",
                name="ACME_OVERRIDES_API_KEY",
                value="sk-acme",
                provider="acme",
                auth_scheme="api_key",
            )
            await router_service.upsert_custom_model(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                model=RouterModelCatalogEntry(
                    id="acme/qwen3-coder",
                    provider="acme",
                    display_name="Qwen3 Coder",
                    native_model_id="Qwen/Qwen3-Coder",
                    base_url="https://llm.acme.example/v1",
                    credential_id="cred_acme_overrides",
                    context_window=128_000,
                    cost=RouterModelCost(input=0.2, output=0.8),
                ),
            )

            with pytest.raises(ValueError, match="is not an enabled thinking level"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Invalid Overrides",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={"openai": "sk-openai"},
                    model_thinking_levels={"openai/gpt-5.6-sol": ["off"]},
                    model_output_token_overrides={"openai/gpt-5.6-sol": {"high": 400}},
                )

            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Override Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                    "acme/qwen3-coder",
                ],
                provider_keys={"openai": "sk-openai", "anthropic": "sk-anthropic"},
                model_thinking_levels={
                    "openai/gpt-5.6-sol": ["off"],
                    "anthropic/claude-sonnet-5": ["medium", "high"],
                    "acme/qwen3-coder": ["off"],
                },
                model_output_token_overrides={
                    "anthropic/claude-sonnet-5": {"high": 900},
                    "acme/qwen3-coder": {"off": 512},
                },
            )
            assert router.model_output_token_overrides == {
                "anthropic/claude-sonnet-5": {"high": 900},
                "acme/qwen3-coder": {"off": 512},
            }

            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            assert resolved is not None
            sonnet = resolved.model_configs["anthropic/claude-sonnet-5"]
            assert sonnet.average_output_tokens is not None
            # Overridden level wins; untouched levels keep catalog averages.
            assert sonnet.average_output_tokens["high"] == 900
            assert sonnet.average_output_tokens["medium"] == 465
            custom = resolved.model_configs["acme/qwen3-coder"]
            # Custom models have no catalog averages; the override alone
            # enables fixed-turn estimates for its levels.
            assert custom.average_output_tokens == {"off": 512}

            # Omitting the field preserves stored overrides.
            preserved = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Override Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                    "acme/qwen3-coder",
                ],
                provider_keys={},
            )
            assert preserved.model_output_token_overrides == {
                "anthropic/claude-sonnet-5": {"high": 900},
                "acme/qwen3-coder": {"off": 512},
            }

            # Removing a model prunes its overrides; the rest survive.
            pruned = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Override Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={},
            )
            assert pruned.model_output_token_overrides == {
                "anthropic/claude-sonnet-5": {"high": 900},
            }

            # Disabling the overridden thinking level prunes that override.
            level_pruned = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Override Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                model_thinking_levels={
                    "openai/gpt-5.6-sol": ["off"],
                    "anthropic/claude-sonnet-5": ["medium"],
                },
                provider_keys={},
            )
            assert level_pruned.model_output_token_overrides == {}
            stored = await session.get(ModelRouter, router.id)
            assert stored is not None
            assert stored.model_output_token_overrides is None

            # An explicit empty object clears overrides.
            recreated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Override Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                model_thinking_levels={
                    "openai/gpt-5.6-sol": ["off"],
                    "anthropic/claude-sonnet-5": ["medium", "high"],
                },
                model_output_token_overrides={"openai/gpt-5.6-sol": {"off": 150}},
                provider_keys={},
            )
            assert recreated.model_output_token_overrides == {
                "openai/gpt-5.6-sol": {"off": 150}
            }
            cleared = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Override Router",
                enabled_models=[
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-sonnet-5",
                ],
                model_output_token_overrides={},
                provider_keys={},
            )
            assert cleared.model_output_token_overrides == {}

            with pytest.raises(ValueError, match="may only contain"):
                await router_service.update_router(
                    session,
                    organization_id,
                    router.id,
                    user_id=bootstrapped.user_id,
                    name="Override Router",
                    enabled_models=[
                        "openai/gpt-5.6-sol",
                        "anthropic/claude-sonnet-5",
                    ],
                    model_output_token_overrides={"zai-org/GLM-5.2": {"high": 300}},
                    provider_keys={},
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_router_binds_canonical_model_to_openrouter() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_openrouter_binding",
                    email="openrouter-binding@example.test",
                    display_name="OpenRouter Binding",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="OpenRouter Router",
                enabled_models=["openai/gpt-5.6-sol", "xai/grok-4.6"],
                model_providers={
                    "openai/gpt-5.6-sol": "openrouter",
                    "xai/grok-4.6": "openrouter",
                },
                provider_keys={"openrouter": "test-openrouter-key"},
                provider_key_sources={"openrouter": "user"},
            )
            assert router.model_providers == {
                "openai/gpt-5.6-sol": "openrouter",
                "xai/grok-4.6": "openrouter",
            }
            assert router.providers == ("openrouter",)

            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            assert resolved is not None
            assert resolved.provider_keys == {"openrouter": "test-openrouter-key"}
            assert resolved.model_configs["openai/gpt-5.6-sol"].provider == "openrouter"
            assert resolved.model_configs["xai/grok-4.6"].provider == "openrouter"
            assert (
                resolved.model_configs["xai/grok-4.6"].native_model_id
                == "x-ai/grok-4.6"
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_stores_bedrock_sigv4_credentials() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_bedrock_sigv4",
                    email="bedrock-sigv4@example.test",
                    display_name="Bedrock SigV4",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            sigv4_auth = {
                "type": "aws_sigv4",
                "access_key_id": "AKIAEXAMPLE",
                "secret_access_key": "secret-example",
                "session_token": "session-example",
                "region": "us-east-1",
            }
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Bedrock SigV4 Router",
                enabled_models=["openai/gpt-5.6-sol"],
                model_providers={"openai/gpt-5.6-sol": "amazon-bedrock"},
                provider_keys={},
                provider_auth={"amazon-bedrock": sigv4_auth},
            )
            assert router.providers == ("amazon-bedrock",)
            assert router.provider_auth == {
                "amazon-bedrock": {
                    "type": "aws_sigv4",
                    "region": "us-east-1",
                }
            }
            assert "secret_access_key" not in str(router.provider_auth)

            stored = await session.get(ModelRouter, router.id)
            assert stored is not None
            binding = await session.get(
                ModelRouterProviderCredentialBinding,
                (router.id, "amazon-bedrock"),
            )
            assert binding is not None
            assert binding.credential_id is not None
            migrated_credential_id = binding.credential_id
            migrated_credential = await session.get(
                OrganizationCredential,
                migrated_credential_id,
            )
            assert migrated_credential is not None
            assert migrated_credential.provider == "amazon-bedrock"
            assert migrated_credential.auth_scheme == "aws_sigv4"
            assert migrated_credential.safe_metadata == {"region": "us-east-1"}
            aws_plaintext = await InsecureTestCredentialCipher().decrypt(
                migrated_credential.ciphertext,
                key_name=migrated_credential.kms_key_name,
            )
            assert json.loads(aws_plaintext) == sigv4_auth

            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            assert resolved.provider_keys == {}
            assert resolved.provider_auth == {"amazon-bedrock": sigv4_auth}
            assert resolved.provider_key_sources == {"amazon-bedrock": "user"}
            assert (
                resolved.model_configs["openai/gpt-5.6-sol"].provider
                == "amazon-bedrock"
            )

            updated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Bedrock SigV4 Router",
                enabled_models=["openai/gpt-5.6-sol"],
                provider_keys={},
                provider_auth={
                    "amazon-bedrock": {
                        "type": "aws_sigv4",
                        "access_key_id": "",
                        "secret_access_key": "",
                        "region": "us-west-2",
                    }
                },
            )
            assert updated.provider_auth == {
                "amazon-bedrock": {
                    "type": "aws_sigv4",
                    "region": "us-west-2",
                }
            }
            await session.refresh(migrated_credential)
            assert migrated_credential.safe_metadata == {"region": "us-west-2"}
            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            assert resolved.provider_auth == {
                "amazon-bedrock": {
                    **sigv4_auth,
                    "region": "us-west-2",
                }
            }

            with pytest.raises(
                ValueError, match="Choose exactly one credential method"
            ):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Conflicting Bedrock Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    model_providers={"openai/gpt-5.6-sol": "amazon-bedrock"},
                    provider_keys={"amazon-bedrock": "bedrock-bearer-token"},
                    provider_auth={"amazon-bedrock": sigv4_auth},
                )

            with pytest.raises(ValueError, match="invalid AWS region"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Invalid Region Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    model_providers={"openai/gpt-5.6-sol": "amazon-bedrock"},
                    provider_keys={},
                    provider_auth={
                        "amazon-bedrock": {
                            "type": "aws_sigv4",
                            "access_key_id": "AKIAEXAMPLE",
                            "secret_access_key": "secret-example",
                            "region": "not-a-region",
                        }
                    },
                )

            with pytest.raises(
                ValueError,
                match="Structured provider authentication is not supported for OpenAI",
            ):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Misplaced SigV4 Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    provider_keys={},
                    provider_auth={"openai": sigv4_auth},
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_rejects_cross_organization_aws_binding() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            first = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_bedrock_first_org",
                    email="bedrock-first@example.test",
                    display_name="Bedrock First",
                ),
            )
            second = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_bedrock_second_org",
                    email="bedrock-second@example.test",
                    display_name="Bedrock Second",
                ),
            )
            first_organization_id = first.organizations[0].id
            second_organization_id = second.organizations[0].id
            sigv4 = {
                "type": "aws_sigv4",
                "access_key_id": "AKIASECOND",
                "secret_access_key": "second-secret",
                "region": "us-east-1",
            }
            other_credential = await _add_credential(
                session,
                organization_id=second_organization_id,
                user_id=second.user_id,
                credential_id="cred_second_org_bedrock",
                name="SECOND_ORG_BEDROCK",
                value=json.dumps(sigv4),
                provider="amazon-bedrock",
                auth_scheme="aws_sigv4",
            )
            router = await router_service.create_router(
                session,
                first_organization_id,
                user_id=first.user_id,
                name="First Org Bedrock",
                enabled_models=["openai/gpt-5.6-sol"],
                model_providers={"openai/gpt-5.6-sol": "amazon-bedrock"},
                provider_keys={},
                provider_auth={"amazon-bedrock": sigv4},
            )
            binding = await session.get(
                ModelRouterProviderCredentialBinding,
                (router.id, "amazon-bedrock"),
            )
            assert binding is not None
            binding.credential_id = other_credential.id
            await session.commit()

            with pytest.raises(ValueError, match="is unavailable"):
                await router_service.resolve_router_for_organization(
                    session,
                    router_id=router.id,
                    organization_id=first_organization_id,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_azure_credential_resolves_per_model_base_urls() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_azure",
                    email="router-azure@example.test",
                    display_name="Router Azure",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            credential = await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_azure",
                name="PROVIDER_AZURE_8A9D83315FA9",
                value=json.dumps(
                    {
                        "type": "azure_api_key",
                        "api_key": "azure-key",
                        "endpoint": "https://dari.services.ai.azure.com",
                    }
                ),
                provider="azure",
                auth_scheme="azure_api_key",
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Azure Router",
                enabled_models=["openai/gpt-5.6-sol", "anthropic/claude-sonnet-5"],
                model_providers={
                    "openai/gpt-5.6-sol": "azure",
                    "anthropic/claude-sonnet-5": "azure",
                },
                provider_keys={},
                provider_credential_ids={"azure": credential.id},
                provider_key_sources={"azure": "user"},
            )
            assert router.providers == ("azure",)
            assert router.provider_credential_ids == {"azure": credential.id}
            assert router.provider_auth == {}

            resolved = await router_service.resolve_router_for_organization(
                session,
                router_id=router.id,
                organization_id=organization_id,
            )
            assert resolved.provider_keys == {"azure": "azure-key"}
            assert resolved.provider_auth == {}
            assert resolved.provider_key_sources == {"azure": "user"}
            sol = resolved.model_configs["openai/gpt-5.6-sol"]
            assert sol.provider == "azure"
            assert sol.api == "azure-openai-responses"
            assert sol.native_model_id == "gpt-5.6-sol"
            assert sol.base_url == "https://dari.services.ai.azure.com/openai/v1"
            sonnet = resolved.model_configs["anthropic/claude-sonnet-5"]
            assert sonnet.provider == "azure"
            assert sonnet.api == "anthropic-messages"
            assert sonnet.native_model_id == "claude-sonnet-5"
            assert sonnet.base_url == "https://dari.services.ai.azure.com/anthropic"

            # An inline key has no endpoint to build the base URL from.
            with pytest.raises(ValueError, match="requires a saved credential"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Inline Azure Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    model_providers={"openai/gpt-5.6-sol": "azure"},
                    provider_keys={"azure": "inline-azure-key"},
                )
            # Neither can a plain API-key credential stand in for an Azure one.
            plain = await _add_credential(
                session,
                organization_id=organization_id,
                user_id=bootstrapped.user_id,
                credential_id="cred_azure_plain",
                name="PROVIDER_AZURE_PLAIN",
                value="azure-key",
                provider="azure",
                auth_scheme="api_key",
            )
            with pytest.raises(ValueError, match="not compatible with Microsoft Azure"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Plain Azure Router",
                    enabled_models=["openai/gpt-5.6-sol"],
                    model_providers={"openai/gpt-5.6-sol": "azure"},
                    provider_keys={},
                    provider_credential_ids={"azure": plain.id},
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_unavailable_subscription_keeps_only_models_with_api_fallback() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_sub_api_fallback",
                    email="router-sub-api-fallback@example.test",
                    display_name="Router Subscription API Fallback",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            credential_service = OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            )
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="sk-ant-oat-personal",
                refresh_token="anthropic-refresh",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            await credential_service.upsert_oauth_credential(
                session,
                organization_id,
                name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Subscription API Fallback Router",
                enabled_models=[
                    "anthropic/claude-opus-5",
                    "anthropic/claude-sonnet-5",
                    "openai/gpt-5.6-luna",
                ],
                provider_keys={"anthropic": "sk-ant-api", "openai": "sk-openai"},
                subscription_providers=["anthropic"],
                subscription_api_fallback_models=["anthropic/claude-sonnet-5"],
            )
            strict_router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Strict Router",
                enabled_models=["anthropic/claude-opus-5"],
                provider_keys={"anthropic": "sk-ant-api"},
                subscription_providers=["anthropic"],
            )

            async def resolve(router_id: str) -> ResolvedModelRouter:
                resolved = await router_service.resolve_router(
                    session,
                    router_id=router_id,
                    plaintext_api_key=routing_key.api_key,
                    client_harness="claude_code",
                )
                assert resolved is not None
                return resolved

            before = await resolve(router.id)
            assert before.enabled_models == router.enabled_models
            # Both Claude models run on the plan; Sonnet alone falls back to
            # the router's Anthropic key in the same request.
            assert before.provider_keys == {
                "anthropic": "sk-ant-api",
                "openai": "sk-openai",
            }
            assert set(before.provider_credentials) == {
                "anthropic/claude-opus-5",
                "anthropic/claude-sonnet-5",
            }
            assert list(before.model_fallbacks) == ["anthropic/claude-sonnet-5"]
            (sonnet_fallback,) = before.model_fallbacks["anthropic/claude-sonnet-5"]
            assert sonnet_fallback.subscription is None
            assert sonnet_fallback.config.provider == "anthropic"

            resets_at = datetime.now(tz=UTC) + timedelta(hours=3)
            assert await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                until=resets_at,
                reason="Claude Code five hour usage limit reached.",
            )
            listed = await credential_service.list_credentials(
                session, organization_id, user_id=bootstrapped.user_id
            )
            held = next(
                c for c in listed if c.name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN"
            )
            assert held.unavailable_until == resets_at
            assert (
                held.unavailable_reason == "Claude Code five hour usage limit reached."
            )

            # Opus has no API fallback and leaves; Sonnet stays on the router's
            # Anthropic API credential beside the untouched OpenAI model.
            during = await resolve(router.id)
            assert during.enabled_models == (
                "anthropic/claude-sonnet-5",
                "openai/gpt-5.6-luna",
            )
            assert set(during.model_configs) == set(during.enabled_models)
            assert set(during.model_prices) == set(during.enabled_models)
            assert during.provider_keys == {
                "anthropic": "sk-ant-api",
                "openai": "sk-openai",
            }
            assert during.provider_key_sources == {
                "anthropic": "user",
                "openai": "user",
            }
            assert during.provider_credentials == {}
            assert during.model_fallbacks == {}
            with pytest.raises(
                PersonalSubscriptionUnavailableError,
                match="none falls back to the API",
            ):
                await resolve(strict_router.id)

            # A non-owner cannot clear another user's hold.
            other = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_sub_api_fallback_other",
                    email="router-sub-api-fallback-other@example.test",
                    display_name="Other",
                ),
            )
            with pytest.raises(
                (OrganizationCredentialNotFoundError, OrganizationAccessError)
            ):
                await credential_service.mark_credential_available(
                    session,
                    organization_id,
                    "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                    user_id=other.user_id,
                )

            cleared = await credential_service.mark_credential_available(
                session,
                organization_id,
                "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                user_id=bootstrapped.user_id,
            )
            assert cleared.unavailable_until is None
            assert cleared.unavailable_reason is None
            after = await resolve(router.id)
            assert after.enabled_models == before.enabled_models
            assert set(after.provider_credentials) == set(before.provider_credentials)
            assert set((await resolve(strict_router.id)).provider_credentials) == {
                "anthropic/claude-opus-5"
            }

            # An expired hold clears itself.
            assert await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                until=datetime.now(tz=UTC) - timedelta(minutes=1),
                reason="stale",
            )
            expired = await resolve(router.id)
            assert set(expired.provider_credentials) == set(before.provider_credentials)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_hold_uses_another_subscription_before_dropping_the_model() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_sub_model_hold",
                    email="router-sub-model-hold@example.test",
                    display_name="Router Subscription Model Hold",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            credential_service = OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            )
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="sk-ant-oat-personal",
                refresh_token="anthropic-refresh",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            await credential_service.upsert_oauth_credential(
                session,
                organization_id,
                name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Model Hold Router",
                enabled_models=[
                    "anthropic/claude-opus-5",
                    "anthropic/claude-sonnet-5",
                ],
                provider_keys={"anthropic": "sk-ant-api"},
                subscription_providers=["anthropic"],
                subscription_api_fallback_models=["anthropic/claude-opus-5"],
            )
            opus_only = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Opus Router",
                enabled_models=["anthropic/claude-opus-5"],
                provider_keys={"anthropic": "sk-ant-api"},
                subscription_providers=["anthropic"],
            )

            async def resolve(router_id: str) -> ResolvedModelRouter:
                resolved = await router_service.resolve_router(
                    session,
                    router_id=router_id,
                    plaintext_api_key=routing_key.api_key,
                    client_harness="claude_code",
                )
                assert resolved is not None
                return resolved

            resets_at = datetime.now(tz=UTC) + timedelta(days=3)
            hold = await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                until=resets_at,
                reason="Claude Code seven day opus usage limit reached.",
                model="anthropic/claude-opus-5",
            )
            assert hold.updated and hold.next_available
            # An earlier reset never shortens a model hold.
            await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                until=datetime.now(tz=UTC) + timedelta(hours=1),
                reason="shorter",
                model="anthropic/claude-opus-5",
            )

            listed = await credential_service.list_credentials(
                session, organization_id, user_id=bootstrapped.user_id
            )
            held = next(
                c for c in listed if c.name == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN"
            )
            assert held.unavailable_until is None
            assert held.subscription_active
            assert held.model_holds == (
                SubscriptionModelHold(
                    model="anthropic/claude-opus-5",
                    display_name="Claude Opus 5",
                    unavailable_until=resets_at,
                    reason="Claude Code seven day opus usage limit reached.",
                ),
            )

            # Opus falls back to the API key; Sonnet stays on the plan.
            during = await resolve(router.id)
            assert during.enabled_models == router.enabled_models
            assert during.provider_keys == {"anthropic": "sk-ant-api"}
            assert list(during.provider_credentials) == ["anthropic/claude-sonnet-5"]
            assert during.model_fallbacks == {}
            with pytest.raises(
                PersonalSubscriptionUnavailableError,
                match="unavailable for every model",
            ):
                await resolve(opus_only.id)

            # Another plan can serve the held model without moving the
            # provider's other models off their current subscription.
            other_credential = dataclasses.replace(
                credential, access_token="sk-ant-oat-other"
            )
            other = await credential_service.upsert_oauth_credential(
                session,
                organization_id,
                name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN_2",
                credential=other_credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(other_credential)
                ),
                user_id=bootstrapped.user_id,
            )
            pooled = await resolve(router.id)
            assert pooled.enabled_models == router.enabled_models
            assert pooled.provider_keys == {"anthropic": "sk-ant-api"}
            assert pooled.provider_credentials["anthropic/claude-opus-5"] == {
                "apiKey": "sk-ant-oat-other",
                "subscription": "anthropic_claude_code",
                "credentialId": other.credential.id,
            }
            assert (
                pooled.provider_credentials["anthropic/claude-sonnet-5"]["apiKey"]
                == "sk-ant-oat-personal"
            )
            assert (
                await resolve(opus_only.id)
            ).enabled_models == opus_only.enabled_models
            retry = await router_service.next_subscription(
                session,
                user_id=bootstrapped.user_id,
                oauth_provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                model="anthropic/claude-opus-5",
            )
            assert retry is not None and retry.credential_id == other.credential.id
            assert (
                await router_service.next_subscription(
                    session,
                    user_id=bootstrapped.user_id,
                    oauth_provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                    model="anthropic/claude-opus-5",
                    link_grant_id="missing",
                )
                is None
            )
            # Exhausting that model on both plans removes only that model.
            await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                credential_id=other.credential.id,
                until=resets_at,
                reason="Model limit on the second plan",
                model="anthropic/claude-opus-5",
            )
            exhausted = await resolve(router.id)
            assert exhausted.enabled_models == during.enabled_models
            assert "anthropic/claude-opus-5" not in exhausted.provider_credentials

            cleared = await credential_service.mark_credential_available(
                session,
                organization_id,
                "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                user_id=bootstrapped.user_id,
            )
            assert cleared.model_holds == ()
            after = await resolve(router.id)
            assert after.enabled_models == router.enabled_models

            # A hold whose reset already passed holds nothing.
            await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                until=datetime.now(tz=UTC) - timedelta(minutes=1),
                reason="stale",
                model="anthropic/claude-opus-5",
            )
            assert (await resolve(opus_only.id)).enabled_models == (
                "anthropic/claude-opus-5",
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_router_subscription_settings_validate_and_persist() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    models = [
        "anthropic/claude-opus-5",
        "anthropic/claude-sonnet-5",
        "openai/gpt-5.6-luna",
    ]
    keys = {"anthropic": "sk-ant", "openai": "sk-openai"}
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_sub_settings",
                    email="router-sub-settings@example.test",
                    display_name="Router Subscription Settings",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            user_id = bootstrapped.user_id

            invalid: list[tuple[dict[str, object], str]] = [
                (
                    {"subscription_providers": ["fireworks"]},
                    "has no enabled models",
                ),
                (
                    {
                        "enabled_models": ["anthropic/claude-opus-5"],
                        "provider_keys": {"anthropic": "sk-ant"},
                        "subscription_providers": ["openai"],
                    },
                    "has no enabled models",
                ),
                (
                    {
                        "subscription_providers": ["anthropic"],
                        "subscription_api_fallback_models": ["openai/gpt-5.6-luna"],
                    },
                    "is not served by a subscription",
                ),
                (
                    {
                        "subscription_providers": ["anthropic"],
                        "subscription_api_fallback_models": [
                            "anthropic/claude-haiku-4-5"
                        ],
                    },
                    "must be one of the router's enabled models",
                ),
            ]
            for overrides, message in invalid:
                with pytest.raises(ValueError, match=message):
                    await router_service.create_router(
                        session,
                        organization_id,
                        user_id=user_id,
                        name="Invalid Subscription Router",
                        **{
                            "enabled_models": models,
                            "provider_keys": keys,
                            **overrides,
                        },
                    )

            created = await router_service.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Subscription Settings Router",
                enabled_models=models,
                provider_keys=keys,
                subscription_providers=["openai", "anthropic"],
                subscription_api_fallback_models=[
                    "openai/gpt-5.6-luna",
                    "anthropic/claude-opus-5",
                ],
            )
            assert created.subscription_providers == ("anthropic", "openai")
            # Fallback models follow the router's enabled-model order.
            assert created.subscription_api_fallback_models == (
                "anthropic/claude-opus-5",
                "openai/gpt-5.6-luna",
            )
            # The API credential behind each subscription is unchanged.
            assert created.provider_key_sources == {
                "anthropic": "user",
                "openai": "user",
            }
            bindings = await session.scalars(
                select(ModelRouterProviderCredentialBinding).where(
                    ModelRouterProviderCredentialBinding.router_id == created.id
                )
            )
            assert {binding.provider: binding.subscription for binding in bindings} == {
                "anthropic": True,
                "openai": True,
            }
            enabled = await session.scalars(
                select(ModelRouterEnabledModel).where(
                    ModelRouterEnabledModel.router_id == created.id
                )
            )
            assert {row.model_id: row.subscription_api_fallback for row in enabled} == {
                "anthropic/claude-opus-5": True,
                "anthropic/claude-sonnet-5": False,
                "openai/gpt-5.6-luna": True,
            }

            async def update(**kwargs: object) -> ModelRouterSummary:
                return await router_service.update_router(
                    session,
                    organization_id,
                    created.id,
                    user_id=user_id,
                    name=created.name,
                    **{"enabled_models": models, "provider_keys": {}, **kwargs},
                )

            # Omitted fields keep their stored values.
            kept = await update(fast_models=[])
            assert kept.subscription_providers == created.subscription_providers
            assert (
                kept.subscription_api_fallback_models
                == created.subscription_api_fallback_models
            )
            listed = await router_service.list_routers(
                session, organization_id, user_id=user_id
            )
            assert next(
                item for item in listed if item.id == created.id
            ).subscription_providers == ("anthropic", "openai")

            # Removing OpenAI's only model drops its subscription and fallback.
            pruned = await update(enabled_models=models[:2])
            assert pruned.subscription_providers == ("anthropic",)
            assert pruned.subscription_api_fallback_models == (
                "anthropic/claude-opus-5",
            )

            # An explicit empty list clears only that field.
            no_fallback = await update(
                enabled_models=models[:2], subscription_api_fallback_models=[]
            )
            assert no_fallback.subscription_providers == ("anthropic",)
            assert no_fallback.subscription_api_fallback_models == ()

            restored = await update(
                enabled_models=models[:2],
                subscription_api_fallback_models=["anthropic/claude-sonnet-5"],
            )
            assert restored.subscription_api_fallback_models == (
                "anthropic/claude-sonnet-5",
            )
            # Leaving the subscription takes its models' API fallback with it.
            cleared = await update(enabled_models=models[:2], subscription_providers=[])
            assert cleared.subscription_providers == ()
            assert cleared.subscription_api_fallback_models == ()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_deprecated_router_subscription_switches_translate() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    models = ["anthropic/claude-opus-5", "openai/gpt-5.6-luna"]
    keys = {"anthropic": "sk-ant", "openai": "sk-openai"}
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_sub_legacy",
                    email="router-sub-legacy@example.test",
                    display_name="Router Subscription Legacy",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            user_id = bootstrapped.user_id

            async def create(name: str, **kwargs: object) -> ModelRouterSummary:
                return await router_service.create_router(
                    session,
                    organization_id,
                    user_id=user_id,
                    name=name,
                    enabled_models=models,
                    provider_keys=keys,
                    **kwargs,
                )

            # Released CLIs send the router-wide switches: on means every
            # subscription-capable provider, and every model they serve.
            lenient = await create(
                "Lenient",
                personal_oauth_enabled=True,
                personal_oauth_fallback_enabled=True,
            )
            assert lenient.subscription_providers == ("anthropic", "openai")
            assert lenient.subscription_api_fallback_models == tuple(models)
            strict = await create(
                "Strict",
                personal_oauth_enabled=True,
                personal_oauth_fallback_enabled=False,
            )
            assert strict.subscription_providers == ("anthropic", "openai")
            assert strict.subscription_api_fallback_models == ()
            off = await create("Off", personal_oauth_enabled=False)
            assert off.subscription_providers == ()
            # Without either switch a router has no subscription.
            default = await create("Default")
            assert default.subscription_providers == ()
            # The new fields win over the deprecated switches.
            explicit = await create(
                "Explicit",
                subscription_providers=["openai"],
                subscription_api_fallback_models=[],
                personal_oauth_enabled=True,
                personal_oauth_fallback_enabled=True,
            )
            assert explicit.subscription_providers == ("openai",)
            assert explicit.subscription_api_fallback_models == ()

            # On update the fallback switch applies to the stored subscriptions.
            updated = await router_service.update_router(
                session,
                organization_id,
                strict.id,
                user_id=user_id,
                name=strict.name,
                enabled_models=models,
                provider_keys={},
                personal_oauth_fallback_enabled=True,
            )
            assert updated.subscription_providers == ("anthropic", "openai")
            assert updated.subscription_api_fallback_models == tuple(models)
            disabled = await router_service.update_router(
                session,
                organization_id,
                strict.id,
                user_id=user_id,
                name=strict.name,
                enabled_models=models,
                provider_keys={},
                personal_oauth_enabled=False,
            )
            assert disabled.subscription_providers == ()
            assert disabled.subscription_api_fallback_models == ()
    finally:
        await engine.dispose()


def test_chatgpt_subscriptions_execute_against_the_configured_backend(
    thinking_model_configs: dict[str, RouterModelExecutionConfig],
) -> None:
    config = thinking_model_configs["openai/test-model"]
    credentials = {
        "openai": routing_credentials.StoredProviderCredential(
            source="subscription",
            key="chatgpt-oauth",
            oauth_provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        )
    }
    default = routing_credentials.model_configs_for_credentials(
        {"openai/test-model": config}, credentials
    )
    local = routing_credentials.model_configs_for_credentials(
        {"openai/test-model": config},
        credentials,
        codex_backend_url="http://codex-mock:8080",
    )
    assert default["openai/test-model"].base_url == "https://chatgpt.com/backend-api"
    assert local["openai/test-model"].base_url == "http://codex-mock:8080"
    assert local["openai/test-model"].provider == "openai-codex"


@pytest.mark.parametrize(
    "plan_provider",
    ["opencode-go", "github-copilot", "vercel-token-pass"],
)
def test_flat_plans_are_always_served_by_their_subscription_without_api_fallback(
    plan_provider: str,
) -> None:
    from agent_host.application.routing import (
        _legacy_api_fallback_models,
        _normalize_subscription_api_fallback_models,
        _normalize_subscription_providers,
    )

    providers = ("fireworks", plan_provider)
    assert _normalize_subscription_providers(None, providers=providers) == (
        plan_provider,
    )
    assert _normalize_subscription_providers([], providers=providers) == (
        plan_provider,
    )
    assert _normalize_subscription_providers(None, providers=("fireworks",)) == ()
    # Released CLIs' router-wide fallback switch never covers plan models.
    assert _legacy_api_fallback_models(
        None,
        True,
        model_providers={"zai-org/GLM-5.3": plan_provider, "openai/gpt-5.5": "openai"},
        subscription_served=("zai-org/GLM-5.3", "openai/gpt-5.5"),
    ) == ["openai/gpt-5.5"]
    with pytest.raises(ValueError, match="no API credential"):
        _normalize_subscription_api_fallback_models(
            ["zai-org/GLM-5.3"],
            models=("zai-org/GLM-5.3",),
            model_providers={"zai-org/GLM-5.3": plan_provider},
            subscription_served=("zai-org/GLM-5.3",),
        )


def test_grok_plans_are_chosen_and_fall_back_to_the_xai_api() -> None:
    from agent_host.application.routing import (
        _normalize_subscription_api_fallback_models,
        _normalize_subscription_providers,
    )

    providers = ("openai", "xai")
    # Unlike a flat plan, a Grok plan serves only when chosen.
    assert _normalize_subscription_providers(None, providers=providers) == ()
    assert _normalize_subscription_providers(["xai"], providers=providers) == ("xai",)
    assert _normalize_subscription_api_fallback_models(
        ["xai/grok-4.7"],
        models=("xai/grok-4.7",),
        model_providers={"xai/grok-4.7": "xai"},
        subscription_served=("xai/grok-4.7",),
    ) == ("xai/grok-4.7",)


@pytest.mark.asyncio
async def test_subscription_models_keep_other_provider_models_on_the_api_key() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_sub_models",
                    email="router-sub-models@example.test",
                    display_name="Router Subscription Models",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            credential_service = OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            )
            credential = SubscriptionOAuthCredential(
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                access_token="sk-ant-oat-personal",
                refresh_token="anthropic-refresh",
                expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            )
            await credential_service.upsert_oauth_credential(
                session,
                organization_id,
                name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id=bootstrapped.user_id,
            )
            models = ["anthropic/claude-opus-5", "anthropic/claude-sonnet-5"]
            with pytest.raises(ValueError, match="is not served by a subscription"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Rejected Fallback",
                    enabled_models=models,
                    provider_keys={"anthropic": "sk-ant-api"},
                    subscription_providers=["anthropic"],
                    subscription_models=["anthropic/claude-opus-5"],
                    subscription_api_fallback_models=["anthropic/claude-sonnet-5"],
                )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Subscription Models Router",
                enabled_models=models,
                provider_keys={"anthropic": "sk-ant-api"},
                subscription_providers=["anthropic"],
                subscription_models=["anthropic/claude-opus-5"],
            )
            assert router.subscription_models == ("anthropic/claude-opus-5",)

            async def resolve() -> ResolvedModelRouter:
                resolved = await router_service.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=routing_key.api_key,
                    client_harness="claude_code",
                )
                assert resolved is not None
                return resolved

            # Opus runs on the subscription; Sonnet on the API key.
            resolved = await resolve()
            assert resolved.enabled_models == tuple(models)
            assert resolved.provider_keys == {"anthropic": "sk-ant-api"}
            assert resolved.provider_key_sources == {"anthropic": "user"}
            assert set(resolved.provider_credentials) == {"anthropic/claude-opus-5"}
            opus = resolved.provider_credentials["anthropic/claude-opus-5"]
            assert opus["apiKey"] == "sk-ant-oat-personal"
            assert opus["subscription"] == "anthropic_claude_code"

            # An unavailable subscription drops only the model it serves.
            assert await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                until=datetime.now(tz=UTC) + timedelta(hours=3),
                reason="limit",
            )
            during = await resolve()
            assert during.enabled_models == ("anthropic/claude-sonnet-5",)
            assert during.provider_credentials == {}
            assert during.provider_key_sources == {"anthropic": "user"}
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_model_fails_over_across_plans_then_to_the_api_key() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    cipher = InsecureTestCredentialCipher()
    organization_service, router_service = _services(
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher,
            oauth_client=_UnexpectedOAuthRefresh(),
        )
    )
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_cross_plan",
                    email="router-cross-plan@example.test",
                    display_name="Router Cross Plan",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", key_type="routing"),
                user_id=bootstrapped.user_id,
            )
            credential_service = OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            )
            stored: dict[SubscriptionOAuthProvider, str] = {}
            for provider, name, token in (
                (
                    SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                    "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                    "claude-plan",
                ),
                (
                    SubscriptionOAuthProvider.GITHUB_COPILOT,
                    "GITHUB_COPILOT_OAUTH_TOKEN",
                    "copilot-plan",
                ),
            ):
                credential = SubscriptionOAuthCredential(
                    provider=provider,
                    access_token=token,
                    refresh_token=f"{token}-refresh",
                    expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
                )
                result = await credential_service.upsert_oauth_credential(
                    session,
                    organization_id,
                    name=name,
                    credential=credential,
                    encrypted_value=await cipher.encrypt(
                        serialize_subscription_oauth_credential(credential)
                    ),
                    user_id=bootstrapped.user_id,
                )
                stored[provider] = result.credential.id
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Cross Plan Router",
                enabled_models=["anthropic/claude-opus-5", "google/gemini-4-argon"],
                provider_keys={"anthropic": "sk-ant-api", "google": "google-api"},
                # Google has no plan of its own; Copilot serves its models.
                subscription_providers=["anthropic", "google"],
                subscription_api_fallback_models=["anthropic/claude-opus-5"],
            )

            async def resolve(harness: str | None) -> ResolvedModelRouter:
                resolved = await router_service.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=routing_key.api_key,
                    client_harness=harness,
                )
                assert resolved is not None
                return resolved

            # Claude Code: the Claude plan, then Copilot, then the API key.
            claude_code = await resolve("claude_code")
            assert claude_code.provider_credentials["anthropic/claude-opus-5"] == {
                "apiKey": "claude-plan",
                "subscription": "anthropic_claude_code",
                "credentialId": stored[SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE],
            }
            assert claude_code.model_configs["anthropic/claude-opus-5"].provider == (
                "anthropic"
            )
            copilot, api = claude_code.model_fallbacks["anthropic/claude-opus-5"]
            assert copilot.subscription == SubscriptionOAuthProvider.GITHUB_COPILOT
            assert copilot.config.provider == "github-copilot"
            assert api.subscription is None
            assert api.config.provider == "anthropic"
            # Without API fallback Gemini runs on Copilot alone.
            assert (
                claude_code.provider_credentials["google/gemini-4-argon"][
                    "subscription"
                ]
                == "github_copilot"
            )
            assert claude_code.model_configs["google/gemini-4-argon"].provider == (
                "github-copilot"
            )
            assert "google/gemini-4-argon" not in claude_code.model_fallbacks
            # Only API credentials travel as provider keys.
            assert claude_code.provider_keys == {"anthropic": "sk-ant-api"}

            # Another client skips the Claude plan; Copilot serves first.
            generic = await resolve(None)
            assert (
                generic.provider_credentials["anthropic/claude-opus-5"]["subscription"]
                == "github_copilot"
            )
            (api,) = generic.model_fallbacks["anthropic/claude-opus-5"]
            assert api.subscription is None and api.config.provider == "anthropic"

            # A plan that is out drops from the candidates.
            await credential_service.mark_user_oauth_unavailable(
                session,
                user_id=bootstrapped.user_id,
                provider=SubscriptionOAuthProvider.GITHUB_COPILOT,
                until=datetime.now(tz=UTC) + timedelta(hours=1),
                reason="Copilot limit",
            )
            held = await resolve("claude_code")
            assert held.enabled_models == ("anthropic/claude-opus-5",)
            (api,) = held.model_fallbacks["anthropic/claude-opus-5"]
            assert api.subscription is None
    finally:
        await engine.dispose()


def test_subscription_providers_accept_any_provider_a_plan_serves() -> None:
    from agent_host.application.routing import (
        model_plan_providers,
        subscription_capable_providers,
    )

    assert model_plan_providers("moonshotai/Kimi-K3") == (
        "opencode-go",
        "github-copilot",
        "vercel-token-pass",
    )
    assert model_plan_providers("google/gemini-4-neon") == ()
    assert subscription_capable_providers(
        {
            "google/gemini-4-argon": "google",
            "google/gemini-4-neon": "google",
            "deepseek-ai/DeepSeek-V4-Pro-0813": "fireworks",
        }
    ) == {"google"}

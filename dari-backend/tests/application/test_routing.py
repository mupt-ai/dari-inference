from __future__ import annotations

import base64
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
import pytest

from agent_host.application import EvalNotFoundError, OrganizationService
from agent_host.application.routing import ModelRouterService, provider_for_model
from agent_host.contracts import BootstrapUserRequest, CreateOrganizationApiKeyRequest
from agent_host.db import Eval, EvalScore, ModelRouter, OrganizationApiKey, metadata
from agent_host.execution import InsecureTestCredentialCipher

NOW = datetime(2026, 6, 1, tzinfo=UTC)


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
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _services(
    managed_keys: dict[str, str] | None = None,
) -> tuple[OrganizationService, ModelRouterService]:
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
        auto_approve_new_users=True,
    )
    return organization_service, ModelRouterService(
        cipher=InsecureTestCredentialCipher(),
        organization_service=organization_service,
        managed_key_resolver=_FakeManagedKeyResolver(managed_keys),
    )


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
                CreateOrganizationApiKeyRequest(label="routing", scopes=("routing",)),
                user_id=bootstrapped.user_id,
            )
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
                    label="other routing", scopes=("routing",)
                ),
                user_id=other_bootstrapped.user_id,
            )
            platform_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="platform", scopes=("platform",)),
                user_id=bootstrapped.user_id,
            )
            benchmark = Eval(
                id="evl_router_benchmark",
                organization_id=organization_id,
                name="Router Benchmark",
                description="Scores for router model choices.",
                min_score=0,
                max_score=100,
                visibility="organization",
                source_kind="user_upload",
                created_by_user_id=bootstrapped.user_id,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            session.add(benchmark)
            session.add(
                EvalScore(
                    id="evr_router_benchmark_openrouter",
                    eval_id=benchmark.id,
                    row_index=0,
                    model_id="openrouter/google/gemini-2.5-pro",
                    score=92.0,
                    notes="best on internal QA",
                    metadata_json={},
                    created_at=NOW,
                )
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="  Service Router  ",
                enabled_models=[
                    " openai/gpt-4.1-mini ",
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-5",
                ],
                provider_keys={"OpenAI": " sk-openai ", "anthropic": "sk-anthropic"},
                eval_ids=[benchmark.id],
            )
            listed = await router_service.list_routers(
                session, organization_id, user_id=bootstrapped.user_id
            )
            found = await router_service.get_router(
                session, organization_id, router.id, user_id=bootstrapped.user_id
            )
            updated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Updated Router",
                enabled_models=["openrouter/google/gemini-2.5-pro"],
                provider_keys={"openrouter": "sk-openrouter", "openai": ""},
                eval_ids=[benchmark.id],
            )
            preserved_imports = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Updated Router Preserved",
                enabled_models=["openrouter/google/gemini-2.5-pro"],
                provider_keys={"openrouter": ""},
            )
            resolved = await router_service.resolve_router(
                session, router_id=router.id, plaintext_api_key=routing_key.api_key
            )
            platform_resolved = await router_service.resolve_router(
                session, router_id=router.id, plaintext_api_key=platform_key.api_key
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
            deleted = await router_service.delete_router(
                session, organization_id, router.id, user_id=bootstrapped.user_id
            )
            deleted_resolved = await router_service.resolve_router(
                session, router_id=router.id, plaintext_api_key=routing_key.api_key
            )
    finally:
        await engine.dispose()

    assert catalog[0].provider == "openai"
    assert any(model.id == "openai/gpt-5.5" for model in catalog[0].models)
    assert router.name == "Service Router"
    assert router.enabled_models == (
        "openai/gpt-4.1-mini",
        "anthropic/claude-sonnet-4-5",
    )
    assert router.providers == ("anthropic", "openai")
    assert [item.id for item in router.evals] == ["evl_router_benchmark"]
    assert [item.id for item in listed] == [router.id]
    assert found.id == router.id
    assert updated.enabled_models == ("openrouter/google/gemini-2.5-pro",)
    assert updated.providers == ("openrouter",)
    assert [item.id for item in preserved_imports.evals] == ["evl_router_benchmark"]
    assert resolved is not None
    assert resolved.organization_id == organization_id
    assert resolved.enabled_models == ("openrouter/google/gemini-2.5-pro",)
    assert resolved.provider_keys == {"openrouter": "sk-openrouter"}
    assert len(resolved.evals) == 1
    assert resolved.evals[0].name == "Router Benchmark"
    assert resolved.evals[0].scores[0].model_id == "openrouter/google/gemini-2.5-pro"
    assert resolved.evals[0].scores[0].score == 92.0
    assert platform_resolved is None
    assert other_org_resolved is None
    assert other_key_record is not None
    assert other_key_record.last_used_at is None
    assert missing_resolved is None
    assert org_resolved is not None
    assert org_resolved.provider_keys == {"openrouter": "sk-openrouter"}
    assert wrong_org_resolved is None
    assert missing_org_resolved is None
    assert deleted.deleted_at is not None
    assert deleted_resolved is None


@pytest.mark.asyncio
async def test_model_router_service_uses_active_global_eval_scores() -> None:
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
                CreateOrganizationApiKeyRequest(label="routing", scopes=("routing",)),
                user_id=bootstrapped.user_id,
            )
            public_eval = Eval(
                id="evl_public_swe_bench_pro_public",
                organization_id=None,
                name="SWE-Bench Pro Public",
                description="Public benchmark scores.",
                min_score=0,
                max_score=100,
                visibility="global",
                source_kind="dari_curated",
                created_by_user_id=None,
                created_at=NOW,
                updated_at=NOW,
                deleted_at=None,
            )
            session.add(public_eval)
            session.add_all(
                [
                    EvalScore(
                        id="evr_public_claude_sonnet",
                        eval_id=public_eval.id,
                        row_index=0,
                        model_id="anthropic/claude-sonnet-4-5",
                        score=43.6,
                        notes="active upstream row",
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
                        model_id="openai/gpt-4.1-mini",
                        score=42.0,
                        notes="stale upstream row",
                        metadata_json={
                            "public_benchmark": True,
                            "sync_status": "inactive",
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
                enabled_models=["anthropic/claude-sonnet-4-5"],
                provider_keys={},
                provider_key_sources={"anthropic": "managed"},
                eval_ids=[public_eval.id],
            )
            resolved = await router_service.resolve_router(
                session, router_id=router.id, plaintext_api_key=routing_key.api_key
            )
    finally:
        await engine.dispose()

    assert router.evals[0].id == "evl_public_swe_bench_pro_public"
    assert router.evals[0].row_count == 1
    assert resolved is not None
    assert resolved.evals[0].source_kind == "dari_curated"
    assert [score.model_id for score in resolved.evals[0].scores] == [
        "anthropic/claude-sonnet-4-5"
    ]


@pytest.mark.asyncio
async def test_model_router_service_uses_managed_provider_keys() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services(
        {
            "OPENAI_API_KEY": " managed-openai ",
            "OPENROUTER_API_KEY": "managed-openrouter",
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
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", scopes=("routing",)),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Managed Router",
                enabled_models=["openai/gpt-4.1-mini"],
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
                    "openai/gpt-4.1-mini",
                    "openrouter/google/gemini-2.5-pro",
                ],
                provider_keys={"openrouter": "sk-user-openrouter"},
                provider_key_sources={
                    "openai": "managed",
                    "openrouter": "user",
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
    assert updated.providers == ("openai", "openrouter")
    assert updated.provider_key_sources == {
        "openai": "managed",
        "openrouter": "user",
    }
    assert mixed_resolved is not None
    assert mixed_resolved.provider_keys == {
        "openai": "managed-openai",
        "openrouter": "sk-user-openrouter",
    }
    assert mixed_resolved.provider_key_sources == {
        "openai": "managed",
        "openrouter": "user",
    }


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
                    enabled_models=["openai/gpt-4.1-mini"],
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
                    enabled_models=["openai/gpt-4.1-mini"],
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
                ({"bad": "managed"}, "Unsupported routing provider"),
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
                        enabled_models=["openai/gpt-4.1-mini"],
                        provider_keys={},
                        provider_key_sources=provider_key_sources,
                    )

            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Router",
                enabled_models=["openai/gpt-4.1-mini"],
                provider_keys={"openai": "sk-openai"},
            )
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="resolve", scopes=("routing",)),
                user_id=bootstrapped.user_id,
            )
            record = await session.get(ModelRouter, router.id)
            assert record is not None
            stored_error_cases = [
                (b'{"bad":"sk-bad"}', "Unsupported routing provider"),
                (
                    b'{"openai":123}',
                    "must be a string or object",
                ),
                (b'{"openai":{}}', "is missing source"),
                (
                    b'{"openai":{"source":"other"}}',
                    "unsupported source",
                ),
                (
                    b'{"openai":{"source":"user"}}',
                    "provider key for OpenAI is missing",
                ),
                (b"{}", "At least one provider key"),
            ]
            for stored, message in stored_error_cases:
                record.provider_keys_ciphertext = base64.b64encode(stored).decode(
                    "ascii"
                )
                await session.commit()
                with pytest.raises(ValueError, match=message):
                    await router_service.resolve_router(
                        session,
                        router_id=router.id,
                        plaintext_api_key=routing_key.api_key,
                    )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_allows_unrelated_update_after_managed_key_removed() -> (
    None
):
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
        auto_approve_new_users=True,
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
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", scopes=("routing",)),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Mixed Router",
                enabled_models=[
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-5",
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
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-5",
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
async def test_model_router_service_reports_managed_key_removed_after_create() -> None:
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender(),
        auto_approve_new_users=True,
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
                    supabase_user_id="sup_router_managed_removed",
                    email="router-managed-removed@example.test",
                    display_name="Router Managed Removed",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="routing", scopes=("routing",)),
                user_id=bootstrapped.user_id,
            )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Managed Router",
                enabled_models=["openai/gpt-4.1-mini"],
                provider_keys={},
                provider_key_sources={"openai": "managed"},
            )
            managed_key_resolver._keys.clear()
            with pytest.raises(ValueError, match="Dari-managed OpenAI"):
                await router_service.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=routing_key.api_key,
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_model_router_service_preserves_existing_prefixed_models_on_update() -> (
    None
):
    engine, session_factory = await _build_sqlite_engine_and_factory()
    organization_service, router_service = _services()
    try:
        async with session_factory() as session:
            bootstrapped = await organization_service.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_router_existing_model_update",
                    email="router-existing-model-update@example.test",
                    display_name="Router Existing Model Update",
                ),
            )
            organization_id = bootstrapped.organizations[0].id
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Existing Model Router",
                enabled_models=["openai/gpt-4.1-mini"],
                provider_keys={"openai": "sk-openai"},
            )
            record = await session.get(ModelRouter, router.id)
            assert record is not None
            record.enabled_models = ["openai/catalog-removed-model"]
            await session.commit()

            updated = await router_service.update_router(
                session,
                organization_id,
                router.id,
                user_id=bootstrapped.user_id,
                name="Renamed Existing Model Router",
                enabled_models=["openai/catalog-removed-model"],
                provider_keys={"openai": ""},
            )
            with pytest.raises(ValueError, match="Unsupported routing model"):
                await router_service.update_router(
                    session,
                    organization_id,
                    router.id,
                    user_id=bootstrapped.user_id,
                    name="Bad Existing Model Router",
                    enabled_models=[
                        "openai/catalog-removed-model",
                        "openai/new-catalog-removed-model",
                    ],
                    provider_keys={"openai": ""},
                )
    finally:
        await engine.dispose()

    assert updated.name == "Renamed Existing Model Router"
    assert updated.enabled_models == ("openai/catalog-removed-model",)
    assert updated.providers == ("openai",)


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
            with pytest.raises(EvalNotFoundError):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-4.1-mini"],
                    provider_keys={"openai": "sk-openai"},
                    eval_ids=["evl_missing"],
                )
            with pytest.raises(ValueError, match="Router name"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name=" ",
                    enabled_models=["openai/gpt-4.1-mini"],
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
            with pytest.raises(ValueError, match="Unsupported routing provider"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-4.1-mini"],
                    provider_keys={"bad": "sk-bad"},
                )
            with pytest.raises(ValueError, match="At least one provider key"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-4.1-mini"],
                    provider_keys={"openai": ""},
                )
            with pytest.raises(ValueError, match="Provider key for OpenAI"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-4.1-mini"],
                    provider_keys={"anthropic": "sk-anthropic"},
                )
            with pytest.raises(ValueError, match="must be a string"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["openai/gpt-4.1-mini"],
                    provider_keys={"openai": 123},
                )
            router = await router_service.create_router(
                session,
                organization_id,
                user_id=bootstrapped.user_id,
                name="Router",
                enabled_models=["openai/gpt-4.1-mini"],
                provider_keys={"openai": "sk-openai"},
            )
            routing_key = await organization_service.create_api_key(
                session,
                organization_id,
                CreateOrganizationApiKeyRequest(label="resolve", scopes=("routing",)),
                user_id=bootstrapped.user_id,
            )
            record = await session.get(ModelRouter, router.id)
            assert record is not None
            record.provider_keys_ciphertext = base64.b64encode(b"[]").decode("ascii")
            await session.commit()
            with pytest.raises(ValueError, match="JSON object"):
                await router_service.resolve_router(
                    session,
                    router_id=router.id,
                    plaintext_api_key=routing_key.api_key,
                )
            record.provider_keys_ciphertext = base64.b64encode(
                b'{"openai":"sk-openai"}'
            ).decode("ascii")
            await session.commit()
            with pytest.raises(ValueError, match="Provider key for Anthropic"):
                await router_service.update_router(
                    session,
                    organization_id,
                    router.id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["anthropic/claude-sonnet-4-5"],
                    provider_keys={"anthropic": ""},
                )
    finally:
        await engine.dispose()


def test_provider_for_model() -> None:
    assert provider_for_model("openai/gpt-4.1-mini") == "openai"
    assert provider_for_model("anthropic/claude-sonnet-4-5") == "anthropic"
    assert provider_for_model("openrouter/google/gemini-2.5-pro") == "openrouter"
    with pytest.raises(ValueError, match="Unsupported routing model"):
        provider_for_model("gpt-4.1-mini")

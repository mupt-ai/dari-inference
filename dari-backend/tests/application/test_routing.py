from __future__ import annotations


import dataclasses
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select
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
    OrganizationService,
    RouterClientKeyConflictError,
)
from agent_host.application.routing import (
    ROUTER_OUTPUT_TOKEN_OVERRIDE_MAX,
    ModelRouterService,
    ModelRouterSummary,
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
)
from agent_host.db import (
    ModelRouterEnabledModel,
    ModelRouterProviderCredentialBinding,
    OrganizationCredential,
    RoutingModelCatalogEntry as RoutingModelCatalogRecord,
    metadata,
)
from agent_host.execution import (
    InsecureTestCredentialCipher,
)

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
    )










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




@pytest.mark.parametrize(
    "plan_provider",
    ["opencode-go", "github-copilot", "vercel-token-pass"],
)
def test_flat_plans_are_always_served_by_their_subscription_without_api_fallback(
    plan_provider: str,
) -> None:
    from agent_host.application.routing import (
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

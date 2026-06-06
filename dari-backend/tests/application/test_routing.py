from __future__ import annotations

import base64

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
import pytest

from agent_host.application import OrganizationService
from agent_host.application.routing import ModelRouterService, provider_for_model
from agent_host.contracts import BootstrapUserRequest, CreateOrganizationApiKeyRequest
from agent_host.db import ModelRouter, OrganizationApiKey, metadata
from agent_host.execution import InsecureTestCredentialCipher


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


def _services() -> tuple[OrganizationService, ModelRouterService]:
    organization_service = OrganizationService(
        invitation_email_sender=_UnexpectedInvitationEmailSender()
    )
    return organization_service, ModelRouterService(
        cipher=InsecureTestCredentialCipher(), organization_service=organization_service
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
            deleted = await router_service.delete_router(
                session, organization_id, router.id, user_id=bootstrapped.user_id
            )
            deleted_resolved = await router_service.resolve_router(
                session, router_id=router.id, plaintext_api_key=routing_key.api_key
            )
    finally:
        await engine.dispose()

    assert router.name == "Service Router"
    assert router.enabled_models == (
        "openai/gpt-4.1-mini",
        "anthropic/claude-sonnet-4-5",
    )
    assert router.providers == ("anthropic", "openai")
    assert [item.id for item in listed] == [router.id]
    assert found.id == router.id
    assert updated.enabled_models == ("openrouter/google/gemini-2.5-pro",)
    assert updated.providers == ("openrouter",)
    assert resolved is not None
    assert resolved.organization_id == organization_id
    assert resolved.enabled_models == ("openrouter/google/gemini-2.5-pro",)
    assert resolved.provider_keys == {"openrouter": "sk-openrouter"}
    assert platform_resolved is None
    assert other_org_resolved is None
    assert other_key_record is not None
    assert other_key_record.last_used_at is None
    assert missing_resolved is None
    assert deleted.deleted_at is not None
    assert deleted_resolved is None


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
            with pytest.raises(ValueError, match="Unsupported routing model"):
                await router_service.create_router(
                    session,
                    organization_id,
                    user_id=bootstrapped.user_id,
                    name="Router",
                    enabled_models=["bad-model"],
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

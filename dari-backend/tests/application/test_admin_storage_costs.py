from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from agent_host.application.admin import AdminService
from agent_host.application.cost_events import CostEventService
from agent_host.application.storage_bindings import (
    StorageBindingService,
    validate_storage_binding_service_account_key_credential,
)
from agent_host.contracts import CreateStorageBindingRequest
from agent_host.db import (
    COST_EVENT_KIND_E2B_SANDBOX_RUNTIME,
    COST_EVENT_KIND_LLM_CALL,
    Agent,
    CostEvent,
    Message,
    ModelRouter,
    ModelRouterEnabledModel,
    Organization,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
    OrganizationMembership,
    RoutingModelCatalogEntry,
    Session,
    User,
    Version,
    metadata,
)
from agent_host.domain import (
    MessageStatus,
    OrganizationRole,
    SessionStatus,
    StorageBindingProvider,
)


async def _build_session_factory() -> tuple[
    AsyncEngine, async_sessionmaker[AsyncSession]
]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _seed_admin_org(session: AsyncSession) -> None:
    now = datetime.now(tz=UTC)
    user = User(
        id="usr_admin",
        supabase_user_id="sup_admin",
        email="avyay@mupt.ai",
        display_name="Admin",
        created_at=now,
    )
    regular = User(
        id="usr_regular",
        supabase_user_id="sup_regular",
        email="regular@example.test",
        display_name="Regular",
        created_at=now,
    )
    organization = Organization(
        id="org_admin",
        name="Admin Org",
        slug="admin-org",
        created_by_user_id=user.id,
        outstanding_message_limit=3,
        created_at=now,
    )
    agent = Agent(
        id="agt_admin",
        name="admin-agent",
        organization_id=organization.id,
        active_version_id=None,
        created_at=now,
    )
    version = Version(
        id="ver_admin",
        agent_id=agent.id,
        source_snapshot_id=None,
        manifest_json={"name": "admin-agent", "entrypoint": "src/agent.ts:agent"},
        source_bundle_key="source-bundles/ver_admin.tar.gz",
        source_metadata=None,
        runtime_metadata_json=None,
        created_at=now,
    )
    session_record = Session(
        id="sess_admin",
        organization_id=organization.id,
        agent_id=agent.id,
        version_id=version.id,
        internet_access=False,
        status=SessionStatus.IDLE.value,
        created_by_user_id=user.id,
        created_at=now,
    )
    message = Message(
        id="msg_admin",
        session_id=session_record.id,
        sequence_number=1,
        parts=[{"type": "text", "text": "hi"}],
        message_metadata=None,
        status=MessageStatus.COMPLETED.value,
        attempt=1,
        output=None,
        created_at=now,
        completed_at=now,
    )
    session.add_all(
        [
            user,
            regular,
            organization,
            OrganizationMembership(
                organization_id=organization.id,
                user_id=user.id,
                role=OrganizationRole.OWNER,
                created_at=now,
            ),
            agent,
            version,
            session_record,
            message,
        ]
    )
    await session.flush()
    agent.active_version_id = version.id
    session_record.last_message_id = message.id
    session_record.last_message_status = message.status
    router = ModelRouter(
        id="rtr_admin",
        organization_id=organization.id,
        name="admin-router",
        provider_names=["openai"],
        provider_keys_ciphertext="e30=",
        provider_keys_kms_key_name="test-kms://local",
        created_by_user_id=user.id,
        created_at=now,
        updated_at=now,
    )
    session.add_all(
        [
            RoutingModelCatalogEntry(
                id="openai/gpt-admin",
                provider="openai",
                display_name="gpt-admin",
                input_cost_per_mtok=1,
                output_cost_per_mtok=2,
                created_at=now,
                updated_at=now,
            ),
            router,
        ]
    )
    await session.flush()
    session.add(
        ModelRouterEnabledModel(
            router_id=router.id,
            model_id="openai/gpt-admin",
            row_index=0,
        )
    )
    session.add_all(
        [
            OrganizationCreditGrant(
                id="ocg_admin",
                organization_id=organization.id,
                amount_usd=Decimal("15.00"),
                grant_kind="admin",
                source_type="admin",
                source_id=user.id,
                created_by_user_id=user.id,
                created_at=now,
            ),
            OrganizationBillingSubscription(
                id="obs_admin",
                organization_id=organization.id,
                provider="stripe",
                provider_subscription_id="sub_admin",
                status="active",
                cancel_at_period_end=True,
                current_period_end=now,
                created_at=now,
                updated_at=now,
            ),
            CostEvent(
                id="ce_llm",
                organization_id=organization.id,
                agent_id=agent.id,
                version_id=version.id,
                session_id=session_record.id,
                message_id=message.id,
                event_kind=COST_EVENT_KIND_LLM_CALL,
                provider="openrouter",
                managed=True,
                total_cost_usd=Decimal("1.50"),
                input_tokens=10,
                cached_input_tokens=2,
                reasoning_tokens=3,
                output_tokens=4,
                created_at=now,
            ),
            CostEvent(
                id="ce_sandbox",
                organization_id=organization.id,
                agent_id=agent.id,
                version_id=version.id,
                session_id=session_record.id,
                message_id=message.id,
                event_kind=COST_EVENT_KIND_E2B_SANDBOX_RUNTIME,
                provider="e2b",
                managed=True,
                total_cost_usd=Decimal("2.25"),
                duration_ms=5000,
                created_at=now,
            ),
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_admin_service_search_detail_update_and_credit_paths() -> None:
    engine, session_factory = await _build_session_factory()
    service = AdminService()
    try:
        async with session_factory() as session:
            await _seed_admin_org(session)

            with pytest.raises(PermissionError):
                await service.require_admin_user_id(
                    session,
                    supabase_user_id="sup_regular",
                    email="regular@example.test",
                )
            with pytest.raises(PermissionError, match="bootstrapped"):
                await service.require_admin_user_id(
                    session,
                    supabase_user_id="sup_missing",
                    email="avyay@mupt.ai",
                )
            assert (
                await service.require_admin_user_id(
                    session,
                    supabase_user_id="sup_admin",
                    email=" avyay@mupt.ai ",
                )
                == "usr_admin"
            )

            assert await service.search_organizations(session, query=" ") == []
            found = await service.search_organizations(
                session,
                query="Admin",
                limit=100,
            )
            detail = await service.get_organization_detail(
                session,
                organization_id="org_admin",
            )
            with pytest.raises(LookupError):
                await service.get_organization_detail(
                    session,
                    organization_id="org_missing",
                )
            with pytest.raises(ValueError):
                await service.update_organization_limits(
                    session,
                    organization_id="org_admin",
                    outstanding_message_limit=0,
                )
            with pytest.raises(LookupError):
                await service.update_organization_limits(
                    session,
                    organization_id="org_missing",
                    outstanding_message_limit=5,
                )
            updated = await service.update_organization_limits(
                session,
                organization_id="org_admin",
                outstanding_message_limit=9,
            )
            with pytest.raises(LookupError):
                await service.grant_credits(
                    session,
                    organization_id="org_missing",
                    amount_usd=Decimal("5"),
                    note=None,
                    expires_at=None,
                    created_by_user_id="usr_admin",
                )
            grant = await service.grant_credits(
                session,
                organization_id="org_admin",
                amount_usd=Decimal("7.50"),
                note="  promo ",
                expires_at=None,
                created_by_user_id="usr_admin",
            )
            with pytest.raises(LookupError):
                await service.update_router_retention(
                    session,
                    organization_id="org_admin",
                    router_id="rtr_missing",
                    zdr=True,
                )
            retention = await service.update_router_retention(
                session,
                organization_id="org_admin",
                router_id="rtr_admin",
                zdr=True,
            )

        assert found[0].id == "org_admin"
        assert found[0].credit_remaining_usd == Decimal("11.25")
        assert detail.users[0].session_count == 1
        assert detail.agents[0].total_cost_usd == Decimal("3.7500000000")
        assert detail.routers[0].name == "admin-router"
        assert detail.routers[0].enabled_models == ("openai/gpt-admin",)
        assert detail.routers[0].providers == ("openai",)
        assert retention.zdr is True
        assert updated.outstanding_message_limit == 9
        assert grant.note == "promo"
    finally:
        await engine.dispose()


class _CredentialResolver:
    def __init__(self, value: str) -> None:
        self.value = value

    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ) -> SimpleNamespace:
        del organization_id, name, touch_last_used
        return SimpleNamespace(value=self.value)


@pytest.mark.asyncio
async def test_storage_binding_service_crud_and_validation_paths() -> None:
    engine, session_factory = await _build_session_factory()
    valid_key = (
        '{"type":"service_account","client_email":"svc@example.test",'
        '"private_key":"-----BEGIN PRIVATE KEY-----\\nabc\\n-----END PRIVATE KEY-----"}'
    )
    service = StorageBindingService(credential_resolver=_CredentialResolver(valid_key))
    try:
        async with session_factory() as session:
            await _seed_admin_org(session)
            request = CreateStorageBindingRequest(
                provider=StorageBindingProvider.GCS,
                name="Workspace",
                bucket=" customer-bucket ",
                base_prefix="/base/prefix/",
                service_account_key_credential_name="GCS_SA_JSON",
            )
            created = await service.create_storage_binding(
                session,
                "org_admin",
                request,
                user_id="usr_admin",
            )
            listed = await service.list_storage_bindings(
                session,
                "org_admin",
                user_id="usr_admin",
            )
            fetched = await service.get_storage_binding(
                session,
                "org_admin",
                created.id,
                user_id="usr_admin",
            )
            deleted = await service.delete_storage_binding(
                session,
                "org_admin",
                created.id,
                user_id="usr_admin",
            )
            with pytest.raises(Exception, match="Unknown storage binding"):
                await service.get_storage_binding(
                    session,
                    "org_admin",
                    created.id,
                    user_id="usr_admin",
                )
            deleted_again = await service.delete_storage_binding(
                session,
                "org_admin",
                created.id,
                user_id="usr_admin",
            )

        assert listed[0].id == created.id
        assert fetched.name == "workspace"
        assert deleted.deleted_at is not None
        assert deleted_again.deleted_at == deleted.deleted_at
    finally:
        await engine.dispose()

    with pytest.raises(Exception, match="valid JSON"):
        await validate_storage_binding_service_account_key_credential(
            credential_resolver=_CredentialResolver("not json"),
            organization_id="org_admin",
            credential_name="GCS_SA_JSON",
        )
    with pytest.raises(Exception, match="JSON object"):
        await validate_storage_binding_service_account_key_credential(
            credential_resolver=_CredentialResolver("[]"),
            organization_id="org_admin",
            credential_name="GCS_SA_JSON",
        )
    with pytest.raises(Exception, match="missing required fields"):
        await validate_storage_binding_service_account_key_credential(
            credential_resolver=_CredentialResolver('{"type":"service_account"}'),
            organization_id="org_admin",
            credential_name="GCS_SA_JSON",
        )


@pytest.mark.asyncio
async def test_cost_event_service_summaries_and_access_edges() -> None:
    engine, session_factory = await _build_session_factory()
    service = CostEventService()
    try:
        async with session_factory() as session:
            await _seed_admin_org(session)

            organization = await service.get_organization_cost_summary(
                session,
                organization_id="org_admin",
                principal_id="org_admin",
            )
            assert organization.billing_plan == "pro"
            assert organization.credit_remaining_usd == Decimal("11.2500000000")
            await service.ensure_organization_has_remaining_credit(
                session,
                organization_id="org_admin",
            )

            agent = await service.get_agent_cost_summary(
                session,
                agent_id="agt_admin",
                principal_id="org_admin",
            )
            session_summary = await service.get_session_cost_summary(
                session,
                session_id="sess_admin",
                principal_id="org_admin",
            )
            with pytest.raises(Exception, match="not accessible"):
                await service.get_organization_cost_summary(
                    session,
                    organization_id="org_admin",
                    principal_id="org_other",
                )
            with pytest.raises(Exception, match="Unknown organization"):
                await service.ensure_organization_has_remaining_credit(
                    session,
                    organization_id="org_missing",
                )
            with pytest.raises(Exception, match="Unknown agent"):
                await service.get_agent_cost_summary(
                    session,
                    agent_id="agt_missing",
                    principal_id="org_admin",
                )
            with pytest.raises(Exception, match="Unknown session"):
                await service.get_session_cost_summary(
                    session,
                    session_id="sess_missing",
                    principal_id="org_admin",
                )

        assert agent.llm.event_count == 1
        assert agent.sandbox.duration_ms == 5000
        assert session_summary.total_cost_usd == Decimal("3.7500000000")
    finally:
        await engine.dispose()

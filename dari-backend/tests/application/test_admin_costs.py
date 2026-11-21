from __future__ import annotations

from datetime import UTC, datetime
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

from agent_host.application.admin import AdminService
from agent_host.application.cost_events import CostEventService
from agent_host.db import (
    COST_EVENT_KIND_LLM_CALL,
    CostEvent,
    ModelRouter,
    ModelRouterEnabledModel,
    Organization,
    OrganizationBillingSubscription,
    OrganizationCreditGrant,
    OrganizationMembership,
    RoutingModelCatalogEntry,
    RoutingRequest,
    User,
    metadata,
)
from agent_host.domain import OrganizationRole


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
        created_at=now,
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
        ]
    )
    await session.flush()
    router = ModelRouter(
        id="rtr_admin",
        organization_id=organization.id,
        name="admin-router",
        provider_names=["openai"],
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
            provider="openai",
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
                event_kind=COST_EVENT_KIND_LLM_CALL,
                provider="fireworks",
                managed=True,
                total_cost_usd=Decimal("3.75"),
                input_tokens=10,
                cached_input_tokens=2,
                reasoning_tokens=3,
                output_tokens=4,
                created_at=now,
            ),
            RoutingRequest(
                id="rr_admin",
                organization_id=organization.id,
                router_id=router.id,
                attributed_user_id=user.id,
                request_id="request-admin",
                stream=False,
                status="completed",
                message_count=1,
                has_tools=False,
                selected_model="openai/gpt-admin",
                selected_provider="openai",
                provider_total_cost_usd=Decimal("1.25"),
                selector_total_cost_usd=Decimal("0.25"),
                received_at=now,
                created_at=now,
            ),
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_admin_service_search_detail_and_credit_paths() -> None:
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
            with pytest.raises(LookupError):
                await service.organization_summary(
                    session, organization_id="org_missing"
                )
            summary = await service.organization_summary(
                session, organization_id="org_admin"
            )

        assert found[0].id == "org_admin"
        assert detail.organization.billing_plan == "pro"
        assert detail.organization.complimentary_pro is False
        assert summary.billing_plan == "pro"
        assert summary.complimentary_pro is False
        assert found[0].credit_remaining_usd == Decimal("11.25")
        assert detail.users[0].total_cost_usd == Decimal("1.5000000000")
        assert detail.routers[0].name == "admin-router"
        assert detail.routers[0].enabled_models == ("openai/gpt-admin",)
        assert detail.routers[0].providers == ("openai",)
        assert retention.zdr is True
        assert grant.note == "promo"
    finally:
        await engine.dispose()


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
            assert organization.llm.event_count == 1

            with pytest.raises(Exception, match="not accessible"):
                await service.get_organization_cost_summary(
                    session,
                    organization_id="org_admin",
                    principal_id="org_other",
                )
            with pytest.raises(Exception, match="Unknown organization"):
                await service.get_organization_cost_summary(
                    session,
                    organization_id="org_missing",
                    principal_id="org_missing",
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_credit_exhausted_counts_only_managed_spend() -> None:
    engine, session_factory = await _build_session_factory()
    service = CostEventService()
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            await _seed_admin_org(session)
            session.add(
                CostEvent(
                    id="ce_own_key",
                    organization_id="org_admin",
                    event_kind=COST_EVENT_KIND_LLM_CALL,
                    provider="openai",
                    managed=False,
                    total_cost_usd=Decimal("100"),
                    created_at=now,
                )
            )
            await session.commit()
            assert not await service.is_organization_credit_exhausted(
                session, organization_id="org_admin"
            )

            session.add(
                CostEvent(
                    id="ce_managed_rest",
                    organization_id="org_admin",
                    event_kind=COST_EVENT_KIND_LLM_CALL,
                    provider="fireworks",
                    managed=True,
                    total_cost_usd=Decimal("11.25"),
                    created_at=now,
                )
            )
            await session.commit()
            assert await service.is_organization_credit_exhausted(
                session, organization_id="org_admin"
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_admin_summary_marks_complimentary_subscriptions() -> None:
    engine, session_factory = await _build_session_factory()
    try:
        async with session_factory() as session:
            await _seed_admin_org(session)
            subscription = await session.scalar(
                select(OrganizationBillingSubscription).where(
                    OrganizationBillingSubscription.organization_id == "org_admin"
                )
            )
            assert subscription is not None
            subscription.complimentary = True
            await session.commit()

            listed = await AdminService().search_organizations(session, query="admin")

        assert listed[0].billing_plan == "pro"
        assert listed[0].complimentary_pro is True
    finally:
        await engine.dispose()

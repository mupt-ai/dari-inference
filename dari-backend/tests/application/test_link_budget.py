from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationCredentialService, OrganizationService
from agent_host.application.credentials import current_subscription_usage
from agent_host.application.errors import LinkGrantUnavailableError
from agent_host.application.link import (
    approve_link_grant,
    exchange_link_code,
    exchange_link_token,
    link_grant_budget_standings,
    list_link_grants,
    register_link_app,
    set_link_grant_budget,
)
from agent_host.application.link_budget import BudgetWindow, budget_charges
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import BootstrapUserRequest, SubscriptionOAuthProvider
from agent_host.db import OrganizationCredential, metadata
from agent_host.contracts.credentials import SubscriptionUsageWindow
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from credential_test_support import StaticProviderKeyChecker
from test_link import (
    CHALLENGE,
    REDIRECT_URI,
    _connect,
    _NoInvitations,
    _NoManagedKeys,
    _NoOAuthRefresh,
)

WEEK = 7 * 24 * 60
NOW = datetime.now(tz=UTC)
RESET = NOW + timedelta(days=3)


def _window(utilization: float, resets_at: datetime = RESET) -> BudgetWindow:
    return BudgetWindow(minutes=WEEK, utilization=utilization, resets_at=resets_at)


def test_a_grant_is_charged_the_rise_its_report_shows() -> None:
    # The rise within one window.
    assert budget_charges([_window(0.10)], [_window(0.25)]) == [
        (WEEK, RESET, pytest.approx(0.15))
    ]
    # A reset that moved by seconds is the same window.
    assert budget_charges(
        [_window(0.10)], [_window(0.20, RESET + timedelta(seconds=30))]
    )[0][2] == pytest.approx(0.10)
    # A window that reset since: everything used in the new one.
    later = RESET + timedelta(days=7)
    assert budget_charges([_window(0.90)], [_window(0.05, later)]) == [
        (WEEK, later, 0.05)
    ]
    # No baseline, no fall, and no older window: nothing.
    assert budget_charges([], [_window(0.40)]) == []
    assert budget_charges([_window(0.40)], [_window(0.30)]) == []
    assert budget_charges([_window(0.40, later)], [_window(0.50)]) == []


@pytest.mark.asyncio
async def test_a_grant_stops_at_its_budget_until_the_window_resets() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    cipher = InsecureTestCredentialCipher()
    organizations = OrganizationService(invitation_email_sender=_NoInvitations())
    credentials = OrganizationCredentialService(
        cipher=cipher, key_checker=StaticProviderKeyChecker()
    )
    routers = ModelRouterService(
        cipher=cipher,
        organization_service=organizations,
        managed_key_resolver=_NoManagedKeys(),
        organization_credential_resolver=OrganizationCredentialResolver(
            cipher=cipher, oauth_client=_NoOAuthRefresh()
        ),
    )
    try:
        async with factory() as session:
            boot = await organizations.bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_budget",
                    email="budget@example.test",
                    display_name="Budget",
                ),
            )
            organization_id = boot.organizations[0].id
            user_id = boot.user_id
            router = await routers.create_router(
                session,
                organization_id,
                user_id=user_id,
                name="Linked",
                enabled_models=["openai/gpt-5.6-terra"],
                provider_keys={"openai": "sk-openai-router"},
            )
            await routers.set_default_router(
                session, organization_id, router.id, user_id=user_id
            )
            codex = await _connect(
                session,
                cipher,
                organization_id=organization_id,
                user_id=user_id,
                provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                access_token="codex",
            )
            app, _ = await register_link_app(
                session,
                organization_id=organization_id,
                user_id=user_id,
                name="Bench",
                redirect_uris=[REDIRECT_URI],
            )
            code = await approve_link_grant(
                session,
                user_id=user_id,
                organization_id=organization_id,
                client_id=app.id,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
                credential_ids=[codex],
                budget=[(WEEK, 0.5)],
            )
            tokens = await exchange_link_code(
                session,
                client_id=app.id,
                code=code,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
            )
            [(grant, _)] = await list_link_grants(session, user_id=user_id)
            assert grant.budget == [{"window_minutes": WEEK, "max_share": 0.5}]

            async def report(
                utilization: float, *, linked: bool, resets_at: datetime = RESET
            ) -> None:
                await credentials.record_user_oauth_usage(
                    session,
                    user_id=user_id,
                    credential_id=codex,
                    utilization=utilization,
                    resets_at=resets_at,
                    windows=(
                        SubscriptionUsageWindow(
                            minutes=WEEK, utilization=utilization, resets_at=resets_at
                        ),
                    ),
                    link_grant_id=grant.id if linked else None,
                )

            async def resolve():
                return await routers.resolve_router(
                    session, router_id="default", plaintext_api_key=tokens.access_token
                )

            # The user's own use sets the baseline; only the grant's rises count.
            await report(0.10, linked=False)
            await report(0.40, linked=True)
            await report(0.45, linked=False)
            await session.refresh(grant)
            [standing] = (await link_grant_budget_standings(session, grant))[codex]
            assert standing.used_share == pytest.approx(0.30)
            assert standing.resets_at == RESET
            assert (await resolve()).provider_keys["openai"] == "codex"
            # The plan reports its windows on the grant's detail.
            record = await session.get(OrganizationCredential, codex)
            assert record is not None
            usage = current_subscription_usage(record)
            assert usage is not None and usage.windows[0].utilization == pytest.approx(
                0.45
            )

            # Past half of the week, the grant gets nothing until it resets.
            await report(0.70, linked=True)
            with pytest.raises(LinkGrantUnavailableError) as capped:
                await resolve()
            assert capped.value.code == "grant_budget_exhausted"
            assert capped.value.resets_at == RESET

            # The user lifts the budget; the app's tokens serve again.
            assert await set_link_grant_budget(
                session, user_id=user_id, grant_id=grant.id, budget=[]
            )
            assert (await resolve()).link_grant_id == grant.id
            assert not await set_link_grant_budget(
                session, user_id="someone-else", grant_id=grant.id, budget=[]
            )

            # A new window starts from nothing.
            assert await set_link_grant_budget(
                session, user_id=user_id, grant_id=grant.id, budget=[(WEEK, 0.5)]
            )
            await report(0.10, linked=True, resets_at=RESET + timedelta(days=7))
            await session.refresh(grant)
            standings = await link_grant_budget_standings(session, grant)
            assert (
                sum(s.used_share for s in standings[codex]) >= 0.5
            )  # old window still live

            # A child token serves several models, each at its own level.
            child = await exchange_link_token(
                session,
                client_id=app.id,
                subject_token=tokens.access_token,
                models=[("openai/gpt-5.6-terra", "high"), ("openai/gpt-5.6-sol", None)],
                expires_in=60,
                tags={},
            )
            assert await set_link_grant_budget(
                session, user_id=user_id, grant_id=grant.id, budget=[]
            )
            pinned = await routers.resolve_router(
                session, router_id="default", plaintext_api_key=child.access_token
            )
            assert pinned is not None
            assert set(pinned.enabled_models) == {
                "openai/gpt-5.6-terra",
                "openai/gpt-5.6-sol",
            }
            assert pinned.link_pins == [
                {"model": "openai/gpt-5.6-terra", "thinking": "high"},
                {"model": "openai/gpt-5.6-sol", "thinking": None},
            ]
    finally:
        await engine.dispose()

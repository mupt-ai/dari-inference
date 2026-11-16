from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationService
from agent_host.application.errors import LinkGrantUnavailableError
from agent_host.application.link import (
    LinkGrantError,
    approve_link_grant,
    exchange_link_code,
    exchange_link_token,
    link_grant_budget_standings,
    list_link_grants,
    register_link_app,
    set_link_grant_budget,
)
from agent_host.application.link_budget import parse_budget
from agent_host.application.routing import ModelRouterService
from agent_host.contracts import BootstrapUserRequest, SubscriptionOAuthProvider
from agent_host.db import LinkUsage, metadata
from agent_host.execution import (
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from test_link import (
    CHALLENGE,
    REDIRECT_URI,
    _connect,
    _NoInvitations,
    _NoManagedKeys,
    _NoOAuthRefresh,
)

FIVE_HOURS = 300
WEEK = 7 * 24 * 60


@pytest.mark.asyncio
async def test_a_grant_stops_at_its_token_budget_until_its_window_rolls_on() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    cipher = InsecureTestCredentialCipher()
    organizations = OrganizationService(invitation_email_sender=_NoInvitations())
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
                budget=[(WEEK, 1000)],
            )
            tokens = await exchange_link_code(
                session,
                client_id=app.id,
                code=code,
                redirect_uri=REDIRECT_URI,
                code_challenge=CHALLENGE,
            )
            [(grant, _)] = await list_link_grants(session, user_id=user_id)
            assert grant.budget == [{"window_minutes": WEEK, "max_tokens": 1000}]
            now = datetime.now(tz=UTC)

            def use(request_id: str, ago: timedelta, tokens: int) -> None:
                # Every kind of token counts: 100 input, then the rest split.
                session.add(
                    LinkUsage(
                        routing_request_id=request_id,
                        grant_id=grant.id,
                        received_at=now - ago,
                        tags={},
                        input_tokens=100,
                        output_tokens=tokens - 300,
                        cache_read_tokens=100,
                        cache_write_tokens=100,
                    )
                )

            async def resolve():
                return await routers.resolve_router(
                    session, router_id="default", plaintext_api_key=tokens.access_token
                )

            # Older than the week: never counted.
            use("req_old", timedelta(days=8), 5000)
            use("req_1", timedelta(days=3), 600)
            await session.commit()
            [standing] = await link_grant_budget_standings(session, grant)
            assert (standing.used_tokens, standing.resets_at) == (600, None)
            assert (await resolve()).provider_keys["openai"] == "codex"

            # At the cap, the whole grant is refused until enough of the
            # window rolls off: once req_1 ages out, 500 is under 1000.
            use("req_2", timedelta(days=1), 500)
            await session.commit()
            [standing] = await link_grant_budget_standings(session, grant)
            assert standing.used_tokens == 1100
            back = now - timedelta(days=3) + timedelta(minutes=WEEK)
            assert standing.resets_at == back
            with pytest.raises(LinkGrantUnavailableError) as capped:
                await resolve()
            assert capped.value.code == "grant_budget_exhausted"
            assert capped.value.resets_at == back

            # A five-hour cap counts only the last five hours.
            assert await set_link_grant_budget(
                session,
                user_id=user_id,
                grant_id=grant.id,
                budget=[(FIVE_HOURS, 400), (WEEK, 5000)],
            )
            await session.refresh(grant)
            standings = await link_grant_budget_standings(session, grant)
            assert [(s.used_tokens, s.resets_at) for s in standings] == [
                (0, None),
                (1100, None),
            ]
            assert (await resolve()).link_grant_id == grant.id

            # Only five-hour and weekly windows, with positive caps.
            for invalid in ([(60, 100)], [(WEEK, 0)], [(WEEK, 1), (WEEK, 2)]):
                with pytest.raises(LinkGrantError):
                    await set_link_grant_budget(
                        session, user_id=user_id, grant_id=grant.id, budget=invalid
                    )
            assert not await set_link_grant_budget(
                session, user_id="someone-else", grant_id=grant.id, budget=[]
            )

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


def test_a_share_of_plan_limit_from_before_token_caps_is_no_limit() -> None:
    assert parse_budget(
        [
            {"window_minutes": 10080, "max_share": 0.5},
            {"window_minutes": 300, "max_tokens": 1000},
        ]
    ) == [(300, 1000)]

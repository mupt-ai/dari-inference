"""The storage steps the gateway's Link runs on hosted Dari.

The rules (consent, budgets, rotation, races, reuse, child tokens, client
proof) are the gateway's and tested there; these check that each step is
atomic and stores or refuses exactly what it says.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import OrganizationCredentialService, OrganizationService
from agent_host.application.link import (
    LinkTokenIssue,
    authenticated_link_grant,
    delete_link_token,
    disable_link_app,
    end_link_grant,
    issue_link_tokens,
    link_app_record,
    link_token_record,
    list_link_grants,
    live_link_grant,
    personal_organization_id,
    update_link_grant,
)
from agent_host.contracts import BootstrapUserRequest
from agent_host.db import (
    LinkGrant,
    LinkToken,
    Organization,
    OrganizationMembership,
    metadata,
)
from agent_host.execution import InsecureTestCredentialCipher
from credential_test_support import StaticProviderKeyChecker
from link_test_support import app as link_app, approve, issue, redeem, token_hash
from test_link import _NoInvitations


@pytest.fixture
async def world():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            boot = await OrganizationService(
                invitation_email_sender=_NoInvitations()
            ).bootstrap_user(
                session,
                BootstrapUserRequest(
                    supabase_user_id="sup_storage",
                    email="storage@example.test",
                    display_name="Storage",
                ),
            )
            credentials = OrganizationCredentialService(
                cipher=InsecureTestCredentialCipher(),
                key_checker=StaticProviderKeyChecker(),
            )
            key = await credentials.add_user_api_key(
                session,
                user_id=boot.user_id,
                key=await credentials.accept_user_api_key(
                    provider="openai", api_key="sk-user"
                ),
            )
            app = await link_app(
                session,
                organization_id=boot.organizations[0].id,
                user_id=boot.user_id,
            )

            async def consent(**options) -> tuple[str | None, str]:
                return await approve(
                    session,
                    **(
                        {
                            "user_id": boot.user_id,
                            "client_id": app.id,
                            "credential_ids": [key.id],
                        }
                        | options
                    ),
                )

            yield {
                "session": session,
                "app": app,
                "key": key,
                "consent": consent,
                "organization_id": boot.organizations[0].id,
                "user_id": boot.user_id,
            }
    finally:
        await engine.dispose()


def _now() -> datetime:
    return datetime.now(tz=UTC)


@pytest.mark.asyncio
async def test_a_code_redeems_once_and_only_as_it_was_issued(world) -> None:
    session, app = world["session"], world["app"]
    grant_id, code = await world["consent"]()
    assert await redeem(session, client_id="lnk_other", code=code) is None
    assert (
        await redeem(
            session, client_id=app.id, code=code, now=_now() + timedelta(minutes=11)
        )
        is None
    )
    assert await redeem(session, client_id=app.id, code=code) == grant_id
    assert await redeem(session, client_id=app.id, code=code) is None

    # A revoked grant's code redeems nothing.
    pending, code = await world["consent"]()
    assert await end_link_grant(session, grant_id=pending, by="user", now=_now())
    assert await redeem(session, client_id=app.id, code=code) is None


@pytest.mark.asyncio
async def test_a_saved_grant_changes_in_place_only_for_its_user_and_app(
    world,
) -> None:
    session, app = world["session"], world["app"]
    grant_id, _ = await world["consent"](budget=[(10080, 500_000)])
    assert grant_id is not None
    grant = await session.get(LinkGrant, grant_id)
    assert grant.organization_id == await personal_organization_id(
        session, world["user_id"]
    )
    assert grant.budget == [{"window_minutes": 10080, "max_tokens": 500_000}]
    assert grant.save_history is False
    token = await issue(session, grant_id)

    # Update mode: the same grant and a new code; its tokens keep working.
    again, code = await world["consent"](grant_id=grant_id, budget=[])
    assert again == grant_id
    assert (await session.get(LinkGrant, grant_id)).budget is None
    assert await redeem(session, client_id=app.id, code=code) == grant_id
    assert await session.get(LinkToken, token_hash(token)) is not None

    # Another user's, another app's, or a revoked grant is not updated.
    other_app = await link_app(session, name="Other")
    for wrong in ({"user_id": "usr_other"}, {"client_id": other_app.id}):
        assert (await world["consent"](grant_id=grant_id, **wrong))[0] is None
    assert await end_link_grant(session, grant_id=grant_id, by="user", now=_now())
    assert (await world["consent"](grant_id=grant_id))[0] is None


@pytest.mark.asyncio
async def test_grants_list_and_update_only_while_live(world) -> None:
    session = world["session"]
    first, _ = await world["consent"]()
    second, _ = await world["consent"]()
    assert [g.id for g, _ in await list_link_grants(session, user_id=None)] == [
        first,
        second,
    ]
    assert await list_link_grants(session, user_id="usr_other") == []

    # Omitted fields stay; an empty budget is none.
    assert await update_link_grant(
        session, grant_id=first, credential_ids=None, budget=[(300, 80_000)]
    )
    assert await update_link_grant(
        session, grant_id=first, credential_ids=["cred_a"], budget=None
    )
    grant, _ = await live_link_grant(session, first)
    assert (grant.credential_ids, grant.budget) == (
        ["cred_a"],
        [{"window_minutes": 300, "max_tokens": 80_000}],
    )
    assert await update_link_grant(
        session, grant_id=first, credential_ids=None, budget=[]
    )
    assert (await session.get(LinkGrant, first)).budget is None

    assert await end_link_grant(session, grant_id=first, by="user", now=_now())
    assert await live_link_grant(session, first) is None
    assert not await update_link_grant(
        session, grant_id=first, credential_ids=["cred_b"], budget=None
    )
    assert [
        g.id for g, _ in await list_link_grants(session, user_id=world["user_id"])
    ] == [second]


@pytest.mark.asyncio
async def test_tokens_issue_all_or_none_and_rotate_once(world) -> None:
    session = world["session"]
    grant_id, _ = await world["consent"]()
    refresh = await issue(session, grant_id, "refresh", expires_in=None)

    def fresh(name: str) -> LinkTokenIssue:
        return LinkTokenIssue(
            token_hash=token_hash(name), kind="access", expires_at=_now()
        )

    async def rotate(name: str) -> str:
        return await issue_link_tokens(
            session,
            grant_id=grant_id,
            tokens=[fresh(name)],
            rotate=token_hash(refresh),
            now=_now(),
            forget_before=_now(),
        )

    assert await rotate("dlk_at_first") == "ok"
    assert (await session.get(LinkToken, token_hash(refresh))).rotated_at is not None
    # Another request rotating the same token stores nothing.
    assert await rotate("dlk_at_second") == "race"
    assert await session.get(LinkToken, token_hash("dlk_at_second")) is None

    # Ending the grant drops its refresh tokens, keeps the rest (so they read
    # as revoked), and happens once; a revoked grant gets no new tokens.
    access = await issue(session, grant_id)
    assert await end_link_grant(session, grant_id=grant_id, by="app", now=_now())
    assert not await end_link_grant(session, grant_id=grant_id, by="app", now=_now())
    assert await session.get(LinkToken, token_hash(refresh)) is None
    assert await session.get(LinkToken, token_hash(access)) is not None
    assert (
        await issue_link_tokens(
            session,
            grant_id=grant_id,
            tokens=[fresh("dlk_at_late")],
            rotate=None,
            now=_now(),
            forget_before=_now(),
        )
        == "revoked"
    )
    assert await session.get(LinkToken, token_hash("dlk_at_late")) is None


@pytest.mark.asyncio
async def test_a_token_record_and_the_grant_resolve_serves(world) -> None:
    session = world["session"]
    grant_id, _ = await world["consent"]()
    access = await issue(session, grant_id)
    child = await issue(
        session,
        grant_id,
        "child",
        pins=[{"model": "openai/gpt-5.5", "thinking": "high"}],
        tags={"run": "r1"},
    )

    token, grant, usable = await link_token_record(session, token_hash(child))
    assert (token.kind, token.pins, token.tags) == (
        "child",
        [{"model": "openai/gpt-5.5", "thinking": "high"}],
        {"run": "r1"},
    )
    assert grant.id == grant_id and usable
    token, _, _ = await link_token_record(session, token_hash(access))
    assert token.pins is None
    assert await link_token_record(session, token_hash("dlk_at_unknown")) is None

    served = await authenticated_link_grant(
        session, grant_id=grant_id, pins=[("openai/gpt-5.5", "high")], tags={"a": "b"}
    )
    assert served is not None
    assert served.credential_ids == frozenset({world["key"].id})
    assert (served.pins, served.tags) == ((("openai/gpt-5.5", "high"),), {"a": "b"})
    assert (
        await authenticated_link_grant(
            session, grant_id="lgr_unknown", pins=None, tags=None
        )
        is None
    )

    # Deleting a token forgets it.
    await delete_link_token(session, token_hash(child))
    assert await link_token_record(session, token_hash(child)) is None

    # A user who left the organization serves nothing.
    await session.execute(
        delete(OrganizationMembership).where(
            OrganizationMembership.user_id == world["user_id"]
        )
    )
    await session.commit()
    _, _, usable = await link_token_record(session, token_hash(access))
    assert not usable
    assert (
        await authenticated_link_grant(session, grant_id=grant_id, pins=None, tags=None)
        is None
    )


@pytest.mark.asyncio
async def test_a_deleted_organization_serves_no_grant(world) -> None:
    session = world["session"]
    grant_id, _ = await world["consent"]()
    access = await issue(session, grant_id)
    organization = await session.get(Organization, world["organization_id"])
    organization.deleted_at = _now()
    await session.commit()
    _, _, usable = await link_token_record(session, token_hash(access))
    assert not usable
    assert (
        await authenticated_link_grant(session, grant_id=grant_id, pins=None, tags=None)
        is None
    )


@pytest.mark.asyncio
async def test_a_disabled_app_has_no_record(world) -> None:
    session, app = world["session"], world["app"]
    record = await link_app_record(session, app.id)
    assert record is not None and record.client_secret_hash is None
    assert await disable_link_app(
        session, organization_id=world["organization_id"], client_id=app.id
    )
    assert await link_app_record(session, app.id) is None
    assert await link_app_record(session, "lnk_unknown") is None

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from agent_host.application import (
    OrganizationCredentialService,
    serialize_subscription_oauth_credential,
)
from agent_host.contracts import SubscriptionOAuthCredential, SubscriptionOAuthProvider
from agent_host.db import (
    Organization,
    OrganizationCredential,
    OrganizationMembership,
    User,
    metadata,
)
from agent_host.domain import OrganizationRole
from agent_host.execution import (
    ClaudeResetGrant,
    ClaudeSubscriptionRecovery,
    HttpClaudeResetClient,
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from agent_host.execution import claude_recovery
from credential_test_support import StaticProviderKeyChecker

CLAUDE = SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE
NOW = datetime.now(tz=UTC)


class FakeResetClient:
    def __init__(self) -> None:
        # Keyed by access token, which is unique per subscription in these tests.
        self.grants: dict[str, ClaudeResetGrant | None] = {}
        self.claimed: list[tuple[str, str, str]] = []
        # Scripted claim results, oldest first; "reset" once exhausted.
        self.results: list[str | Exception] = []

    async def usable_grant(self, token: str) -> ClaudeResetGrant | None:
        return self.grants.get(token)

    async def claim(
        self, token: str, grant: ClaudeResetGrant, *, request_id: str
    ) -> str:
        self.claimed.append((token, grant.grant_id, request_id))
        result = self.results.pop(0) if self.results else "reset"
        if isinstance(result, Exception):
            raise result
        return result


class UnusedOAuthClient:
    """Tokens in these tests never expire, so nothing refreshes."""

    async def refresh(self, credential):  # noqa: ANN001, ANN201
        raise AssertionError("unexpected token refresh")


async def setup(count: int, *, auto_reset: bool = True):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    cipher = InsecureTestCredentialCipher()
    ids: list[str] = []
    async with factory() as session:
        session.add_all(
            [
                User(
                    id="usr_owner",
                    supabase_user_id="sup_owner",
                    email="owner@example.test",
                    created_at=NOW,
                ),
                Organization(
                    id="org_123",
                    name="Test Org",
                    slug="test-org",
                    created_by_user_id="usr_owner",
                    created_at=NOW,
                ),
                OrganizationMembership(
                    organization_id="org_123",
                    user_id="usr_owner",
                    role=OrganizationRole.OWNER,
                    created_at=NOW,
                ),
            ]
        )
        await session.commit()
        for index in range(count):
            credential = SubscriptionOAuthCredential(
                provider=CLAUDE,
                access_token=f"token-{index}",
                refresh_token="refresh",
                expires_at=NOW + timedelta(hours=2),
                account_email=f"user{index}@example.test",
            )
            stored = await OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            ).upsert_oauth_credential(
                session,
                "org_123",
                name="ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id="usr_owner",
            )
            record = await session.get(OrganizationCredential, stored.credential.id)
            assert record is not None
            record.created_at = NOW + timedelta(seconds=index)
            record.auto_redeem_resets = auto_reset
            ids.append(record.id)
        await session.commit()
    client = FakeResetClient()
    recovery = ClaudeSubscriptionRecovery(
        resolver=OrganizationCredentialResolver(
            cipher=cipher, oauth_client=UnusedOAuthClient()
        ),
        reset_client=client,
    )
    return engine, factory, ids, client, recovery


async def hold(factory, credential_id: str, *, hours: float) -> None:
    async with factory() as session:
        await OrganizationCredentialService(
            cipher=InsecureTestCredentialCipher(),
            key_checker=StaticProviderKeyChecker(),
        ).mark_user_oauth_unavailable(
            session,
            user_id="usr_owner",
            provider=CLAUDE,
            until=NOW + timedelta(hours=hours),
            reason="Claude Code usage limit reached.",
            credential_id=credential_id,
        )


async def held(factory, credential_id: str) -> bool:
    async with factory() as session:
        record = await session.get(OrganizationCredential, credential_id)
        assert record is not None
        return record.unavailable_until is not None


async def reconcile(factory, recovery) -> bool:
    async with factory() as session:
        return await recovery.reconcile(session, user_id="usr_owner")


def grant(grant_id: str) -> ClaudeResetGrant:
    return ClaudeResetGrant(organization_uuid="org-uuid", grant_id=grant_id)


@pytest.mark.asyncio
async def test_held_pool_claims_one_reset_on_the_longest_outage() -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        client.grants = {"token-0": grant("g-a"), "token-1": grant("g-b")}
        await hold(factory, ids[0], hours=100)
        await hold(factory, ids[1], hours=2)

        assert await reconcile(factory, recovery) is True
        [(token, grant_id, request_id)] = client.claimed
        assert (token, grant_id) == ("token-0", "g-a")
        assert not await held(factory, ids[0])
        assert await held(factory, ids[1])

        # A repeat for the same outage reuses the request id, so Claude can
        # recognize it instead of spending a second reset.
        await hold(factory, ids[0], hours=100)
        assert await reconcile(factory, recovery) is True
        assert client.claimed[1][2] == request_id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_resets_stay_untouched_while_a_subscription_serves_or_owner_opted_out() -> (
    None
):
    engine, factory, ids, client, recovery = await setup(2)
    try:
        client.grants = {"token-0": grant("g-a"), "token-1": grant("g-b")}
        await hold(factory, ids[0], hours=5)
        assert await reconcile(factory, recovery) is True
        assert client.claimed == []
    finally:
        await engine.dispose()

    engine, factory, ids, client, recovery = await setup(1, auto_reset=False)
    try:
        client.grants = {"token-0": grant("g-a")}
        await hold(factory, ids[0], hours=5)
        assert await reconcile(factory, recovery) is False
        assert client.claimed == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_declined_claim_tries_the_next_subscription() -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        client.grants = {"token-0": grant("g-a"), "token-1": grant("g-b")}
        client.results = ["not_limited"]
        await hold(factory, ids[0], hours=100)
        await hold(factory, ids[1], hours=2)
        assert await reconcile(factory, recovery) is True
        assert [token for token, _, _ in client.claimed] == ["token-0", "token-1"]
        assert not await held(factory, ids[1])
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result", ["already_used", "unavailable", RuntimeError("claim timed out")]
)
async def test_an_unconfirmed_claim_never_spends_a_second_reset(result) -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        client.grants = {"token-0": grant("g-a"), "token-1": grant("g-b")}
        client.results = [result]
        await hold(factory, ids[0], hours=100)
        await hold(factory, ids[1], hours=2)
        assert await reconcile(factory, recovery) is False
        assert [token for token, _, _ in client.claimed] == ["token-0"]
        assert await held(factory, ids[0])
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_http_client_reads_the_next_grant_and_claims_it(monkeypatch) -> None:
    requests: list[tuple[str, str, dict[str, str], Any]] = []
    responses: dict[str, dict[str, Any]] = {
        "/api/oauth/usage?cedar_ember=1&skip_spend=1": {
            "five_hour": {"utilization": 100},
            "cedar_ember": {
                "eligible": True,
                "next_grant_id": "grant_1",
                "grants": [
                    {"id": "grant_0", "resets_left": 0, "usable_now": False},
                    {"id": "grant_1", "resets_left": 2, "usable_now": True},
                ],
            },
        },
        "/api/oauth/profile": {"organization": {"uuid": "org-uuid"}},
        "/api/organizations/org-uuid/reset_rate_limits": {
            "result": "reset",
            "resets_left": 1,
        },
    }

    def fake_read_json(request):
        path = request.full_url.removeprefix("https://claude.example.test")
        body = json.loads(request.data) if request.data else None
        requests.append(
            (request.get_method(), path, dict(request.header_items()), body)
        )
        return responses[path]

    monkeypatch.setattr(claude_recovery, "_read_json", fake_read_json)
    client = HttpClaudeResetClient("https://claude.example.test/")

    found = await client.usable_grant("tok")
    assert found == ClaudeResetGrant(organization_uuid="org-uuid", grant_id="grant_1")
    assert await client.claim("tok", found, request_id="req-1") == "reset"
    method, path, headers, body = requests[-1]
    assert (method, path, body) == (
        "POST",
        "/api/organizations/org-uuid/reset_rate_limits",
        {"program": "cedar_ember", "grant_id": "grant_1", "request_id": "req-1"},
    )
    assert headers["Authorization"] == "Bearer tok"
    assert headers["User-agent"].startswith("claude-cli/")

    # No usable grant: nothing to claim, and the profile is never read.
    responses["/api/oauth/usage?cedar_ember=1&skip_spend=1"]["cedar_ember"]["grants"][
        1
    ]["usable_now"] = False
    requests.clear()
    assert await client.usable_grant("tok") is None
    assert [path for _, path, _, _ in requests] == [
        "/api/oauth/usage?cedar_ember=1&skip_spend=1"
    ]


@pytest.mark.asyncio
async def test_http_client_reads_usage_windows_and_resets(monkeypatch) -> None:
    responses: dict[str, dict[str, Any]] = {
        "/api/oauth/usage?cedar_ember=1&skip_spend=1": {
            "five_hour": None,
            "seven_day": {
                "utilization": 19.0,
                "resets_at": "2099-11-22T03:00:00.274222+00:00",
            },
            "cedar_ember": {
                "eligible": True,
                "grants": [
                    {
                        "id": "launch",
                        "label": "New model launch: one Fable reset",
                        "clears": ["seven_day_overage_included"],
                        "resets_left": 1,
                        "ends_at": "2027-03-09T07:59:00+00:00",
                        "usable_now": True,
                    },
                    {
                        "id": "spent",
                        "label": "Spent",
                        "resets_left": 0,
                        "usable_now": False,
                    },
                    {
                        "id": "monthly",
                        "label": "One full limit reset (November 2026)",
                        "clears": ["seven_day", "seven_day_overage_included"],
                        "resets_left": 1,
                        "ends_at": "2026-12-10T22:00:00+00:00",
                        "usable_now": False,
                    },
                ],
            },
        },
    }
    reads: list[str] = []
    refuse = False

    def read(request):
        reads.append(request.full_url)
        if refuse:
            raise RuntimeError("Claude is limiting how often this account can be read.")
        return responses[request.full_url.removeprefix("https://claude.example.test")]

    monkeypatch.setattr(claude_recovery, "_read_json", read)

    async def profile_account(token):  # noqa: ANN001, ANN202
        return {"plan": "Ultra", "workspace_id": "org-me", "workspace_name": "Personal"}

    monkeypatch.setattr(claude_recovery, "profile_account", profile_account)
    client = HttpClaudeResetClient("https://claude.example.test")

    usage = await client.subscription_usage("tok")
    assert usage is not None
    assert [(w.label, w.utilization) for w in usage.windows] == [("Weekly", 0.19)]
    # The label follows the plan the usage is measured against.
    assert usage.account == {
        "plan": "Ultra",
        "workspace_id": "org-me",
        "workspace_name": "Personal",
    }
    assert [(r.id, r.label, r.usable) for r in await client.resets("tok")] == [
        ("monthly", "Weekly reset", False),
        ("launch", "Fable reset", True),
    ]
    # One report serves both reads.
    assert len(reads) == 1
    # A refused read falls back to the last report.
    monkeypatch.setattr(claude_recovery, "_REPORT_FRESH_SECONDS", 0)
    refuse = True
    assert [r.id for r in await client.resets("tok")] == ["monthly", "launch"]
    # Without a report to fall back on, the refusal is the answer.
    with pytest.raises(RuntimeError, match="limiting"):
        await client.resets("other")

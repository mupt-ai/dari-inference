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
    CodexSubscriptionRecovery,
    CodexUsage,
    HttpCodexUsageClient,
    InsecureTestCredentialCipher,
    OrganizationCredentialResolver,
)
from agent_host.execution import codex_recovery
from credential_test_support import StaticProviderKeyChecker

CODEX = SubscriptionOAuthProvider.OPENAI_CODEX
NOW = datetime.now(tz=UTC)


def epoch(delta: timedelta) -> int:
    return int((NOW + delta).timestamp())


def blocked(*windows: tuple[float, int | None], resets: int = 0) -> CodexUsage:
    return CodexUsage(
        allowed=False, limit_reached=True, windows=windows, available_resets=resets
    )


ALLOWED = CodexUsage(allowed=True, limit_reached=False, windows=(), available_resets=0)


class FakeUsageClient:
    def __init__(self) -> None:
        # Keyed by access token, which is unique per subscription in these tests.
        self.usages: dict[str, CodexUsage | Exception] = {}
        self.after_reset: dict[str, CodexUsage] = {}
        self.credits: dict[str, list[str]] = {}
        self.consumed: list[tuple[str, str, str]] = []
        # Scripted consume results, oldest first; "reset" once exhausted.
        self.outcomes: list[str | Exception] = []

    async def usage(self, token: str, account_id: str | None) -> CodexUsage:
        usage = self.usages[token]
        if isinstance(usage, Exception):
            raise usage
        return usage

    async def reset_credit_ids(self, token: str, account_id: str | None) -> list[str]:
        return self.credits.get(token, [])

    async def consume_reset(
        self,
        token: str,
        account_id: str | None,
        *,
        request_id: str,
        credit_id: str,
    ) -> str:
        self.consumed.append((token, request_id, credit_id))
        outcome = self.outcomes.pop(0) if self.outcomes else "reset"
        if isinstance(outcome, Exception):
            raise outcome
        if token in self.after_reset:
            self.usages[token] = self.after_reset[token]
        return outcome


class UnusedOAuthClient:
    """Tokens in these tests never expire, so nothing refreshes."""

    async def refresh(self, credential):  # noqa: ANN001, ANN201
        raise AssertionError("unexpected token refresh")


async def setup(count: int):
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
                provider=CODEX,
                access_token=f"token-{index}",
                refresh_token="refresh",
                expires_at=NOW + timedelta(hours=2),
                account_id=f"acct-{index}",
                account_email=f"user{index}@example.test",
            )
            stored = await OrganizationCredentialService(
                cipher=cipher, key_checker=StaticProviderKeyChecker()
            ).upsert_oauth_credential(
                session,
                "org_123",
                name="OPENAI_CODEX_OAUTH_TOKEN",
                credential=credential,
                encrypted_value=await cipher.encrypt(
                    serialize_subscription_oauth_credential(credential)
                ),
                user_id="usr_owner",
            )
            record = await session.get(OrganizationCredential, stored.credential.id)
            assert record is not None
            record.created_at = NOW + timedelta(seconds=index)
            ids.append(record.id)
        await session.commit()
    usage_client = FakeUsageClient()
    recovery = CodexSubscriptionRecovery(
        resolver=OrganizationCredentialResolver(
            cipher=cipher, oauth_client=UnusedOAuthClient()
        ),
        usage_client=usage_client,
    )
    return engine, factory, ids, usage_client, recovery


async def hold(factory, credential_id: str, *, hours: float = 1) -> None:
    async with factory() as session:
        await OrganizationCredentialService(
            cipher=InsecureTestCredentialCipher(),
            key_checker=StaticProviderKeyChecker(),
        ).mark_user_oauth_unavailable(
            session,
            user_id="usr_owner",
            provider=CODEX,
            until=NOW + timedelta(hours=hours),
            reason="ChatGPT usage limit reached.",
            credential_id=credential_id,
        )


async def held_until(factory, credential_id: str) -> datetime | None:
    async with factory() as session:
        record = await session.get(OrganizationCredential, credential_id)
        assert record is not None
        until = record.unavailable_until
        return until.replace(tzinfo=UTC) if until and until.tzinfo is None else until


async def reconcile(factory, recovery, credential_id: str) -> bool:
    async with factory() as session:
        return await recovery.reconcile(
            session, user_id="usr_owner", held_credential_id=credential_id
        )


def test_natural_recovery_waits_for_the_latest_exhausted_window() -> None:
    five_hour = epoch(timedelta(hours=2))
    weekly = epoch(timedelta(days=3))
    assert codex_recovery.natural_recovery(
        blocked((100.0, five_hour), (100.0, weekly)), NOW
    ) == datetime.fromtimestamp(weekly, tz=UTC)
    # A window with room left does not block the plan.
    assert codex_recovery.natural_recovery(
        blocked((100.0, five_hour), (40.0, weekly)), NOW
    ) == datetime.fromtimestamp(five_hour, tz=UTC)
    assert codex_recovery.natural_recovery(ALLOWED, NOW) is None
    assert codex_recovery.natural_recovery(blocked((100.0, None)), NOW) is None


@pytest.mark.asyncio
async def test_usage_report_extends_a_hold_to_the_weekly_reset_but_never_shortens() -> (
    None
):
    engine, factory, ids, client, recovery = await setup(2)
    try:
        weekly = epoch(timedelta(days=3))
        client.usages["token-0"] = blocked(
            (100.0, epoch(timedelta(hours=1))), (100.0, weekly)
        )
        await hold(factory, ids[0])
        assert await reconcile(factory, recovery, ids[0]) is True
        assert await held_until(factory, ids[0]) == datetime.fromtimestamp(
            weekly, tz=UTC
        )

        # An earlier report leaves the longer hold alone.
        client.usages["token-0"] = blocked((100.0, epoch(timedelta(minutes=5))))
        assert await reconcile(factory, recovery, ids[0]) is True
        assert await held_until(factory, ids[0]) == datetime.fromtimestamp(
            weekly, tz=UTC
        )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_exhausted_pool_readmits_a_subscription_codex_already_allows() -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        client.usages["token-0"] = ALLOWED
        client.usages["token-1"] = ALLOWED
        await hold(factory, ids[0])
        await hold(factory, ids[1])
        # The just-exhausted subscription's own report can lag its 429, so only
        # the other one comes back.
        assert await reconcile(factory, recovery, ids[1]) is True
        assert await held_until(factory, ids[0]) is None
        assert await held_until(factory, ids[1]) is not None
        assert client.consumed == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_exhausted_pool_redeems_a_banked_reset_on_the_longest_outage() -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        client.usages["token-0"] = blocked((100.0, epoch(timedelta(days=4))), resets=1)
        client.usages["token-1"] = blocked((100.0, epoch(timedelta(hours=2))), resets=1)
        client.credits = {"token-0": ["credit-a"], "token-1": ["credit-b"]}
        client.after_reset = {"token-0": ALLOWED, "token-1": ALLOWED}
        async with factory() as session:
            for credential_id in ids:
                record = await session.get(OrganizationCredential, credential_id)
                assert record is not None
                record.auto_redeem_resets = True
            await session.commit()
        await hold(factory, ids[0])
        await hold(factory, ids[1])

        assert await reconcile(factory, recovery, ids[1]) is True
        [(token, request_id, credit_id)] = client.consumed
        assert (token, credit_id) == ("token-0", "credit-a")
        assert await held_until(factory, ids[0]) is None

        # A repeat for the same outage reuses the request id, so Codex can
        # recognize it instead of spending a second credit.
        await hold(factory, ids[0])
        client.usages["token-0"] = blocked((100.0, epoch(timedelta(days=4))), resets=1)
        assert await reconcile(factory, recovery, ids[0]) is True
        assert client.consumed[1][1] == request_id
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_banked_resets_stay_untouched_unless_the_owner_turned_them_on() -> None:
    engine, factory, ids, client, recovery = await setup(1)
    try:
        client.usages["token-0"] = blocked((100.0, epoch(timedelta(days=4))), resets=2)
        client.credits = {"token-0": ["credit-a"]}
        await hold(factory, ids[0])
        assert await reconcile(factory, recovery, ids[0]) is False
        assert client.consumed == []
        assert await held_until(factory, ids[0]) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_usage_failures_leave_the_hold_as_reported() -> None:
    engine, factory, ids, client, recovery = await setup(1)
    try:
        client.usages["token-0"] = RuntimeError("Codex usage request failed.")
        await hold(factory, ids[0], hours=1)
        before = await held_until(factory, ids[0])
        assert await reconcile(factory, recovery, ids[0]) is False
        assert await held_until(factory, ids[0]) == before
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_http_client_reads_usage_credits_and_consumes(monkeypatch) -> None:
    requests: list[tuple[str, str, dict[str, str], Any]] = []
    responses = {
        "/wham/usage": {
            "account_id": "acct-1",
            "rate_limit": {
                "allowed": False,
                "limit_reached": True,
                "primary_window": {"used_percent": 100, "reset_at": 1_900_000_000},
                "secondary_window": {"used_percent": 42.5, "reset_at": None},
            },
            "rate_limit_reset_credits": {"available_count": 2},
        },
        "/wham/rate-limit-reset-credits": {
            "credits": [
                {
                    "id": "late",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "expires_at": "2027-01-01T00:00:00Z",
                },
                {"id": "used", "reset_type": "codex_rate_limits", "status": "redeemed"},
                {
                    "id": "soon",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "expires_at": "2026-11-01T00:00:00Z",
                },
            ]
        },
        "/wham/rate-limit-reset-credits/consume": {"code": "reset"},
    }

    def fake_read_json(request):
        path = request.full_url.removeprefix("https://codex.example.test")
        body = json.loads(request.data) if request.data else None
        requests.append(
            (request.get_method(), path, dict(request.header_items()), body)
        )
        return responses[path]

    monkeypatch.setattr(codex_recovery, "_read_json", fake_read_json)
    client = HttpCodexUsageClient("https://codex.example.test/")

    usage = await client.usage("tok", "acct-1")
    assert usage == CodexUsage(
        allowed=False,
        limit_reached=True,
        windows=((100.0, 1_900_000_000), (42.5, None)),
        available_resets=2,
    )
    assert await client.reset_credit_ids("tok", "acct-1") == ["soon", "late"]
    assert (
        await client.consume_reset(
            "tok", "acct-1", request_id="req-1", credit_id="soon"
        )
        == "reset"
    )
    method, path, headers, body = requests[-1]
    assert (method, path, body) == (
        "POST",
        "/wham/rate-limit-reset-credits/consume",
        {"redeem_request_id": "req-1", "credit_id": "soon"},
    )
    assert headers["Authorization"] == "Bearer tok"
    assert headers["Chatgpt-account-id"] == "acct-1"


async def two_redeemable(factory, client, ids) -> None:
    client.usages["token-0"] = blocked((100.0, epoch(timedelta(days=4))), resets=1)
    client.usages["token-1"] = blocked((100.0, epoch(timedelta(hours=2))), resets=1)
    client.credits = {"token-0": ["credit-a"], "token-1": ["credit-b"]}
    async with factory() as session:
        for credential_id in ids:
            record = await session.get(OrganizationCredential, credential_id)
            assert record is not None
            record.auto_redeem_resets = True
        await session.commit()
    await hold(factory, ids[0])
    await hold(factory, ids[1])


@pytest.mark.asyncio
async def test_a_fresh_reset_readmits_even_while_usage_lags() -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        await two_redeemable(factory, client, ids)
        # No after_reset entry: Codex's usage still reports the plan blocked.
        assert await reconcile(factory, recovery, ids[1]) is True
        assert [token for token, _, _ in client.consumed] == ["token-0"]
        assert await held_until(factory, ids[0]) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome", ["already_redeemed", "unknown", RuntimeError("consume timed out")]
)
async def test_an_unconfirmed_redemption_never_spends_a_second_credit(outcome) -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        await two_redeemable(factory, client, ids)
        client.outcomes = [outcome]
        assert await reconcile(factory, recovery, ids[1]) is False
        assert [token for token, _, _ in client.consumed] == ["token-0"]
        assert await held_until(factory, ids[0]) is not None
        assert await held_until(factory, ids[1]) is not None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_credit_codex_declines_moves_on_to_the_next_subscription() -> None:
    engine, factory, ids, client, recovery = await setup(2)
    try:
        await two_redeemable(factory, client, ids)
        client.outcomes = ["no_credit", "reset"]
        assert await reconcile(factory, recovery, ids[1]) is True
        assert [token for token, _, _ in client.consumed] == ["token-0", "token-1"]
        assert await held_until(factory, ids[1]) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_http_client_reads_usage_windows_and_resets(monkeypatch) -> None:
    from agent_host.execution import codex_recovery

    reset_at = int((datetime.now(tz=UTC) + timedelta(hours=6)).timestamp())
    responses: dict[str, dict[str, Any]] = {
        "/wham/usage": {
            "plan_type": "pro",
            "rate_limit": {
                "primary_window": {
                    "used_percent": 100,
                    "limit_window_seconds": 604800,
                    "reset_at": reset_at,
                },
                "secondary_window": None,
            },
        },
        "/wham/rate-limit-reset-credits": {
            "credits": [
                {
                    "id": "late",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "title": "Full reset",
                    "expires_at": "2026-12-12T22:27:22.163646Z",
                },
                {"id": "used", "reset_type": "codex_rate_limits", "status": "redeemed"},
                {
                    "id": "soon",
                    "reset_type": "codex_rate_limits",
                    "status": "available",
                    "is_supported_by_plan": False,
                    "expires_at": "2026-11-30T19:59:24Z",
                },
            ]
        },
    }
    monkeypatch.setattr(
        codex_recovery,
        "_read_json",
        lambda request: responses[
            request.full_url.removeprefix("https://codex.example.test")
        ],
    )
    client = HttpCodexUsageClient("https://codex.example.test")

    usage = await client.subscription_usage("tok", None)
    assert usage is not None
    # The label follows the plan the usage is measured against.
    assert usage.account == {"plan": "Pro", "workspace_name": "Personal"}
    # The window's own length names it: a weekly-only plan reads as Weekly.
    assert [(w.label, w.utilization) for w in usage.windows] == [("Weekly", 1.0)]
    assert [
        (r.id, r.label, r.expires_at.day, r.usable)
        for r in await client.resets("tok", None)
    ] == [
        ("soon", "Full reset", 30, False),
        ("late", "Full reset", 12, True),
    ]

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    SubscriptionUsage,
    SubscriptionUsageWindow,
)
from agent_host.application import live_user_subscriptions
from agent_host.db import (
    LocalSubscription,
    OrganizationBillingSubscription,
    OrganizationCredential,
    OrganizationMembership,
)
from agent_host.execution import (
    ClaudeResetGrant,
    SubscriptionOAuthProviderError,
    SubscriptionReset,
)
from tests.helpers import (
    build_test_client,
    install_recording_invitation_email_sender,
    install_test_supabase_user,
)


_DEVICE_CODE_PROVIDERS = {
    SubscriptionOAuthProvider.OPENAI_CODEX,
    SubscriptionOAuthProvider.META_MUSE,
    SubscriptionOAuthProvider.OPENCODE_GO,
}


class FakeSubscriptionOAuthClient:
    async def start(
        self,
        provider: SubscriptionOAuthProvider,
    ) -> SubscriptionOAuthAuthorization:
        return SubscriptionOAuthAuthorization(
            authorization_url=f"https://auth.example.test/{provider.value}",
            expires_at=datetime.now(tz=UTC) + timedelta(minutes=10),
            flow_payload={"provider": provider.value},
            user_code="ABCD-EFGH" if provider in _DEVICE_CODE_PROVIDERS else None,
        )

    async def complete(
        self,
        provider: SubscriptionOAuthProvider,
        *,
        flow_payload: dict[str, object],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        assert flow_payload == {"provider": provider.value}
        assert authorization_response == (
            "" if provider in _DEVICE_CODE_PROVIDERS else f"{provider.value}-code"
        )
        return SubscriptionOAuthCredential(
            provider=provider,
            access_token=f"{provider.value}-access",
            refresh_token=f"{provider.value}-refresh",
            expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
            account_id="acct_123",
        )

    async def refresh(
        self,
        credential: SubscriptionOAuthCredential,
    ) -> SubscriptionOAuthCredential:
        raise AssertionError(f"unexpected refresh for {credential.provider}")


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_owner_can_connect_subscription_credentials() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.payload",
            subject="sup_owner_123",
            email="owner@example.test",
            display_name="Owner",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )

        started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(user_token),
            json={"provider": "openai_codex"},
        )
        assert started.json()["user_code"] == "ABCD-EFGH"
        assert "flow_payload" not in started.json()
        completed = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(user_token),
            json={
                "session_token": started.json()["session_token"],
                "authorization_response": "",
            },
        )
        anthropic_started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(user_token),
            json={"provider": "anthropic_claude_code"},
        )
        anthropic_completed = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(user_token),
            json={
                "session_token": anthropic_started.json()["session_token"],
                "authorization_response": "anthropic_claude_code-code",
            },
        )
        muse_started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(user_token),
            json={"provider": "meta_muse"},
        )
        assert muse_started.json()["user_code"] == "ABCD-EFGH"
        muse_completed = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(user_token),
            json={
                "session_token": muse_started.json()["session_token"],
                "authorization_response": "",
            },
        )
        unsupported = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(user_token),
            json={"provider": "anthropic"},
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(user_token),
        )

    assert started.status_code == 201
    assert "access" not in started.text
    assert completed.status_code == 200
    assert completed.json()["name"] == "OPENAI_CODEX_OAUTH_TOKEN"
    assert completed.json()["credential_scope"] == "user"
    assert completed.json()["owner_user_id"] == bootstrap.json()["user_id"]
    assert anthropic_started.status_code == 201
    assert "access" not in anthropic_started.text
    assert anthropic_completed.status_code == 200
    assert anthropic_completed.json()["name"] == "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN"
    assert anthropic_completed.json()["credential_scope"] == "user"
    assert anthropic_completed.json()["owner_user_id"] == bootstrap.json()["user_id"]
    assert muse_completed.status_code == 200
    assert muse_completed.json()["name"] == "META_MUSE_OAUTH_TOKEN"
    assert muse_completed.json()["oauth_provider"] == "meta_muse"
    assert unsupported.status_code == 422
    listed_by_provider = {
        item["oauth_provider"]: item for item in listed.json()["credentials"]
    }
    assert set(listed_by_provider) == {
        "openai_codex",
        "anthropic_claude_code",
        "meta_muse",
    }
    assert all(
        item["credential_kind"] == "oauth" for item in listed_by_provider.values()
    )
    assert "access_token" not in listed.text


def test_non_admin_members_manage_personal_oauth_but_not_provider_credentials() -> None:
    with build_test_client() as client:
        install_recording_invitation_email_sender(client.app)
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.payload",
            subject="sup_owner_123",
            email="owner@example.test",
            display_name="Owner",
        )
        owner_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(owner_token),
        )
        organization_id = owner_bootstrap.json()["organizations"][0]["id"]
        owner_secret = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(owner_token),
            json={
                "label": "OpenAI Production",
                "provider": "openai",
                "auth": {"type": "api_key", "api_key": "sk-owner"},
            },
        )
        assert owner_secret.status_code == 201
        invitation = client.post(
            f"/v1/organizations/{organization_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "member@example.test", "role": "member"},
        )
        assert invitation.status_code == 201

        member_token = install_test_supabase_user(
            client.app,
            token="header.member.payload",
            subject="sup_member_123",
            email="member@example.test",
            display_name="Member",
        )
        member_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(member_token),
        )
        assert member_bootstrap.status_code == 200
        accepted = client.post(
            f"/v1/organizations/invitations/{invitation.json()['id']}/accept",
            headers=_auth_headers(member_token),
        )
        assert accepted.status_code == 200
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )

        listed_before_connect = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(member_token),
        )
        started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(member_token),
            json={"provider": "openai_codex"},
        )
        completed = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(member_token),
            json={
                "session_token": started.json()["session_token"],
                "authorization_response": "",
            },
        )
        listed_after_connect = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(member_token),
        )
        owner_listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(owner_token),
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(member_token),
            json={
                "label": "Member Key",
                "provider": "openai",
                "auth": {"type": "api_key", "api_key": "sk-test"},
            },
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/"
            f"{owner_secret.json()['id']}",
            headers=_auth_headers(member_token),
        )
        personal_deleted = client.delete(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_CODEX_OAUTH_TOKEN?scope=user",
            headers=_auth_headers(member_token),
        )
        unscoped_delete = client.delete(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_CODEX_OAUTH_TOKEN",
            headers=_auth_headers(member_token),
        )

    assert listed_before_connect.status_code == 200
    assert listed_before_connect.json() == {
        "credentials": [],
        "local_subscriptions": [],
        "autorouting_allowed": False,
        "aws_assume_role": None,
    }
    assert started.status_code == 201
    assert completed.status_code == 200
    assert completed.json()["credential_scope"] == "user"
    assert listed_after_connect.status_code == 200
    assert [item["id"] for item in listed_after_connect.json()["credentials"]] == [
        completed.json()["id"]
    ]
    assert [item["id"] for item in owner_listed.json()["credentials"]] == [
        owner_secret.json()["id"]
    ]
    assert created.status_code == 403
    assert deleted.status_code == 403
    assert unscoped_delete.status_code == 422
    assert personal_deleted.status_code == 200
    assert personal_deleted.json()["id"] == completed.json()["id"]


def test_legacy_provider_less_secrets_cannot_be_bound_but_can_be_deleted() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.legacy.payload",
            subject="sup_legacy_123",
            email="legacy@example.test",
            display_name="Legacy",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(token))
        user_id = bootstrap.json()["user_id"]
        organization_id = bootstrap.json()["organizations"][0]["id"]

        async def insert_legacy_secret() -> None:
            now = datetime.now(tz=UTC)
            async with client.app.state.db_session_factory() as session:
                session.add(
                    OrganizationCredential(
                        id="cred_legacy",
                        organization_id=organization_id,
                        owner_user_id=None,
                        scope="organization",
                        name="ACME_API_KEY",
                        credential_kind="secret",
                        ciphertext="legacy",
                        kms_key_name="test",
                        value_fingerprint="legacy",
                        created_by_user_id=user_id,
                        updated_by_user_id=user_id,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.commit()

        asyncio.run(insert_legacy_secret())
        router = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Legacy Router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_credential_ids": {"openai": "cred_legacy"},
                "model_sources": {"openai/gpt-5.6-sol": ["key"]},
            },
        )
        custom_model = client.post(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom",
            headers=_auth_headers(token),
            json={
                "id": "acme/legacy-model",
                "provider": "acme",
                "display_name": "Legacy Model",
                "native_model_id": "legacy-model",
                "base_url": "https://llm.acme.example/v1",
                "credential_id": "cred_legacy",
                "context_window": 128000,
                "cost": {"input": 0.2, "output": 0.8},
            },
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/cred_legacy",
            headers=_auth_headers(token),
        )

    assert router.status_code == 400
    assert "not a provider credential" in router.json()["detail"]
    assert custom_model.status_code == 400
    assert "not a provider credential" in custom_model.json()["detail"]
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None


def test_credential_list_reports_whether_autorouting_is_allowed() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.plan.payload",
            subject="sup_plan_123",
            email="plan@example.test",
            display_name="Plan",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        session_factory = client.app.state.db_session_factory

        def listed_allowed() -> bool:
            listed = client.get(
                f"/v1/organizations/{organization_id}/credentials",
                headers=_auth_headers(user_token),
            )
            assert listed.status_code == 200
            return listed.json()["autorouting_allowed"]

        async def set_complimentary(enabled: bool) -> None:
            async with session_factory() as session:
                if enabled:
                    session.add(
                        OrganizationBillingSubscription(
                            id=f"obs_comp_{organization_id}",
                            organization_id=organization_id,
                            provider="stripe",
                            provider_subscription_id=f"sub_comp_{organization_id}",
                            status="active",
                            cancel_at_period_end=False,
                            complimentary=True,
                        )
                    )
                else:
                    row = await session.get(
                        OrganizationBillingSubscription, f"obs_comp_{organization_id}"
                    )
                    assert row is not None
                    row.deleted_at = datetime.now(tz=UTC)
                await session.commit()

        async def start_pro() -> None:
            async with session_factory() as session:
                session.add(
                    OrganizationBillingSubscription(
                        id=f"obs_{organization_id}",
                        organization_id=organization_id,
                        provider="stripe",
                        provider_subscription_id=f"sub_{organization_id}",
                        status="active",
                        cancel_at_period_end=False,
                    )
                )
                await session.commit()

        free = listed_allowed()
        asyncio.run(set_complimentary(True))
        overridden = listed_allowed()
        asyncio.run(set_complimentary(False))
        asyncio.run(start_pro())
        pro = listed_allowed()

    assert free is False
    assert overridden is True
    assert pro is True


def test_local_subscriptions_are_listed_apart_and_read_only() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.local.payload",
            subject="sup_local_123",
            email="local@example.test",
            display_name="Local",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        resets_at = datetime.now(tz=UTC) + timedelta(hours=2)
        held_until = datetime.now(tz=UTC) + timedelta(days=2)

        async def seed() -> None:
            async with client.app.state.db_session_factory() as session:
                membership = await session.scalar(
                    select(OrganizationMembership).where(
                        OrganizationMembership.organization_id == organization_id
                    )
                )
                assert membership is not None
                session.add(
                    LocalSubscription(
                        id="lsub_1",
                        organization_id=organization_id,
                        owner_user_id=membership.user_id,
                        gateway_id="gw_1",
                        gateway_name="Laptop",
                        local_id="claude-1",
                        provider="anthropic_claude_code",
                        label="Work",
                        account_id="acct_laptop",
                        account_email="me@example.test",
                        plan="Max",
                        connected_at=datetime.now(tz=UTC),
                        model_holds={
                            "anthropic/claude-fable": {
                                "until": held_until.isoformat(),
                                "reason": "usage_limit",
                            }
                        },
                        usage=SubscriptionUsage(
                            utilization=0.42,
                            resets_at=resets_at,
                            windows=(
                                SubscriptionUsageWindow(
                                    minutes=300, utilization=0.42, resets_at=resets_at
                                ),
                            ),
                        ).metadata(observed_at=datetime.now(tz=UTC)),
                    )
                )
                await session.commit()

        asyncio.run(seed())
        listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(user_token),
        )
        renamed = client.put(
            f"/v1/organizations/{organization_id}/credentials/lsub_1/label",
            headers=_auth_headers(user_token),
            json={"label": "Home"},
        )
        removed = client.delete(
            f"/v1/organizations/{organization_id}/credentials/lsub_1?scope=user",
            headers=_auth_headers(user_token),
        )

    assert listed.status_code == 200
    assert listed.json()["credentials"] == []
    [local] = listed.json()["local_subscriptions"]
    assert local["gateway_name"] == "Laptop"
    assert local["account_id"] == "acct_laptop"
    assert local["provider"] == "anthropic_claude_code"
    assert local["usage"]["windows"][0]["label"] == "5 Hour"
    assert local["usage"]["windows"][0]["utilization"] == 0.42
    assert [hold["model"] for hold in local["model_holds"]] == [
        "anthropic/claude-fable"
    ]
    assert renamed.status_code == 409
    assert "dari accounts subscription" in renamed.json()["detail"]
    assert removed.status_code == 409


def test_listing_with_refresh_usage_reads_opencode_go_plans() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.planusage.payload",
            subject="sup_plan_usage_123",
            email="plan-usage@example.test",
            display_name="Plan Usage",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        for provider in ("meta_muse", "opencode_go", "anthropic_claude_code"):
            started = client.post(
                f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
                headers=_auth_headers(token),
                json={"provider": provider},
            )
            assert (
                client.post(
                    f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
                    headers=_auth_headers(token),
                    json={
                        "session_token": started.json()["session_token"],
                        "authorization_response": (
                            "anthropic_claude_code-code"
                            if provider == "anthropic_claude_code"
                            else ""
                        ),
                    },
                ).status_code
                == 200
            )

        now = datetime.now(tz=UTC).replace(microsecond=0)
        reader = client.app.state.subscription_usage_reader
        go_reads: list[tuple[str, str | None]] = []
        # Each read waits for the other to start, so they must run in parallel.
        both_started = asyncio.Event()

        async def started() -> None:
            if len(go_reads) + len(claude_reads) == 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=5)

        async def read_go_usage(
            access_token: str, workspace: str | None
        ) -> SubscriptionUsage:
            go_reads.append((access_token, workspace))
            await started()
            return SubscriptionUsage(
                utilization=0.75,
                resets_at=now + timedelta(days=20),
                windows=(
                    SubscriptionUsageWindow(300, 0.3, now + timedelta(hours=1)),
                    SubscriptionUsageWindow(10080, 0.5, now + timedelta(days=2)),
                    SubscriptionUsageWindow(43200, 0.75, now + timedelta(days=20)),
                ),
            )

        reader._read_go_usage = read_go_usage
        claude_reads: list[str] = []

        async def read_claude_usage(
            access_token: str, account_id: str | None
        ) -> SubscriptionUsage:
            claude_reads.append(access_token)
            await started()
            return SubscriptionUsage(
                utilization=0.19,
                resets_at=now + timedelta(days=3),
                windows=(
                    SubscriptionUsageWindow(10080, 0.19, now + timedelta(days=3)),
                ),
            )

        reader._read_claude_usage = read_claude_usage

        def listed(refresh: bool) -> dict[str, object]:
            response = client.get(
                f"/v1/organizations/{organization_id}/credentials",
                headers=_auth_headers(token),
                params={"refresh_usage": "true"} if refresh else None,
            )
            assert response.status_code == 200
            return {
                item["oauth_provider"]: item["usage"]
                for item in response.json()["credentials"]
            }

        # A plain listing never calls the providers.
        assert listed(refresh=False) == {
            "meta_muse": None,
            "opencode_go": None,
            "anthropic_claude_code": None,
        }
        assert go_reads == []

        usage = listed(refresh=True)
        assert go_reads == [("opencode_go-access", "acct_123")]
        assert claude_reads == ["anthropic_claude_code-access"]
        assert [
            (window["label"], window["utilization"])
            for window in usage["anthropic_claude_code"]["windows"]
        ] == [("Weekly", 0.19)]
        # Muse Code has no usage endpoint.
        assert usage["meta_muse"] is None
        assert [
            (window["minutes"], window["utilization"])
            for window in usage["opencode_go"]["windows"]
        ] == [(300, 0.3), (10080, 0.5), (43200, 0.75)]

        # Fresh readings are not read again.
        assert listed(refresh=True) == usage
        assert len(go_reads) == 1
        assert len(claude_reads) == 1


def test_a_failed_plan_usage_read_keeps_the_listing() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.planusagefail.payload",
            subject="sup_plan_usage_fail_123",
            email="plan-usage-fail@example.test",
            display_name="Plan Usage Fail",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(token),
            json={"provider": "opencode_go"},
        )
        client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(token),
            json={
                "session_token": started.json()["session_token"],
                "authorization_response": "",
            },
        )

        async def refused(
            access_token: str, workspace: str | None
        ) -> SubscriptionUsage:
            raise SubscriptionOAuthProviderError(
                "OpenCode Go usage read failed with provider status 403."
            )

        client.app.state.subscription_usage_reader._read_go_usage = refused
        response = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
            params={"refresh_usage": "true"},
        )
        assert response.status_code == 200
        [credential] = response.json()["credentials"]
        assert credential["oauth_provider"] == "opencode_go"
        assert credential["usage"] is None


class FakeResetClients:
    """ChatGPT and Claude each with one banked reset to spend."""

    def __init__(self) -> None:
        self.spent: list[tuple[str, str]] = []
        self.expires_at = datetime(2099, 12, 1, tzinfo=UTC)

    async def resets(
        self, token: str, account_id: str | None = None
    ) -> list[SubscriptionReset]:
        spent = {reset_id for _, reset_id in self.spent}
        return (
            [
                SubscriptionReset(
                    id=f"{token}-reset",
                    label="Full reset",
                    expires_at=self.expires_at,
                    usable=True,
                )
            ]
            if f"{token}-reset" not in spent
            else []
        )

    async def consume_reset(
        self, token: str, account_id: str | None, *, request_id: str, credit_id: str
    ) -> str:
        self.spent.append((token, credit_id))
        return "reset"

    def forget(self, token: str) -> None:
        pass

    async def organization_uuid(self, token: str) -> str:
        return "org-uuid"

    async def claim(
        self, token: str, grant: ClaudeResetGrant, *, request_id: str
    ) -> str:
        assert grant.organization_uuid == "org-uuid"
        self.spent.append((token, grant.grant_id))
        return "cooldown"

    async def subscription_usage(
        self, token: str, account_id: str | None = None
    ) -> SubscriptionUsage:
        resets_at = datetime.now(tz=UTC) + timedelta(days=7)
        return SubscriptionUsage(
            utilization=0.0,
            resets_at=resets_at,
            windows=(SubscriptionUsageWindow(10080, 0.0, resets_at),),
        )


def test_subscription_resets_list_and_spend_on_request() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.resets.payload",
            subject="sup_resets_123",
            email="resets@example.test",
            display_name="Resets",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(token))
        user_id = bootstrap.json()["user_id"]
        organization_id = bootstrap.json()["organizations"][0]["id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        fake = FakeResetClients()
        resets = client.app.state.subscription_resets
        resets._codex = fake
        resets._claude = fake
        for provider in ("openai_codex", "anthropic_claude_code", "opencode_go"):
            started = client.post(
                f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
                headers=_auth_headers(token),
                json={"provider": provider},
            )
            assert (
                client.post(
                    f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
                    headers=_auth_headers(token),
                    json={
                        "session_token": started.json()["session_token"],
                        "authorization_response": (
                            "anthropic_claude_code-code"
                            if provider == "anthropic_claude_code"
                            else ""
                        ),
                    },
                ).status_code
                == 200
            )
        base = f"/v1/organizations/{organization_id}/credentials"

        async def hold_codex() -> None:
            async with client.app.state.db_session_factory() as session:
                [record] = await live_user_subscriptions(
                    session,
                    user_id=user_id,
                    provider=SubscriptionOAuthProvider.OPENAI_CODEX,
                )
                record.unavailable_until = datetime.now(tz=UTC) + timedelta(hours=5)
                record.unavailable_reason = "ChatGPT usage limit reached."
                await session.commit()

        asyncio.run(hold_codex())

        listed = client.get(
            f"{base}/OPENAI_CODEX_OAUTH_TOKEN/resets", headers=_auth_headers(token)
        )
        assert listed.status_code == 200
        live = {
            "id": "openai_codex-access-reset",
            "label": "Full reset",
            "expires_at": "2099-12-01T00:00:00Z",
            "usable": True,
        }
        assert listed.json() == {"resets": [live], "read_at": None}
        # A refused list shows the last one, saying when it was read.
        refusing = fake.resets

        async def refused(
            token: str, account_id: str | None = None
        ) -> list[SubscriptionReset]:
            raise RuntimeError("Claude is limiting how often this account can be read.")

        fake.resets = refused
        stale = client.get(
            f"{base}/OPENAI_CODEX_OAUTH_TOKEN/resets", headers=_auth_headers(token)
        )
        assert stale.json()["resets"] == [live] and stale.json()["read_at"] is not None
        fake.resets = refusing
        unknown = client.post(
            f"{base}/OPENAI_CODEX_OAUTH_TOKEN/resets/nope/use",
            headers=_auth_headers(token),
        )
        assert unknown.json() == {"result": "unavailable"}
        used = client.post(
            f"{base}/OPENAI_CODEX_OAUTH_TOKEN/resets/openai_codex-access-reset/use",
            headers=_auth_headers(token),
        )
        assert used.json() == {"result": "reset"}
        # Using it again finds it gone, without asking ChatGPT.
        again = client.post(
            f"{base}/OPENAI_CODEX_OAUTH_TOKEN/resets/openai_codex-access-reset/use",
            headers=_auth_headers(token),
        )
        assert again.json() == {"result": "unavailable"}
        assert len(fake.spent) == 1
        # The spend dropped the stored list: a refused list now fails plainly.
        fake.resets = refused
        gone = client.get(
            f"{base}/OPENAI_CODEX_OAUTH_TOKEN/resets", headers=_auth_headers(token)
        )
        assert gone.status_code == 502
        fake.resets = refusing
        [codex] = [
            c
            for c in client.get(base, headers=_auth_headers(token)).json()[
                "credentials"
            ]
            if c["oauth_provider"] == "openai_codex"
        ]
        # The spent reset readmits the plan with its fresh usage.
        assert codex["unavailable_until"] is None
        assert [(w["label"], w["utilization"]) for w in codex["usage"]["windows"]] == [
            ("Weekly", 0)
        ]

        # Claude declined: its answer is passed through and nothing changes.
        declined = client.post(
            f"{base}/ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN/resets/anthropic_claude_code-access-reset/use",
            headers=_auth_headers(token),
        )
        assert declined.json() == {"result": "cooldown"}

        go = client.get(
            f"{base}/OPENCODE_GO_OAUTH_TOKEN/resets", headers=_auth_headers(token)
        )
        assert go.status_code == 400

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta


from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
    SubscriptionUsage,
    SubscriptionUsageWindow,
)
from agent_host.db import (
    OrganizationBillingSubscription,
    OrganizationCredential,
)
from agent_host.execution import SubscriptionOAuthProviderError
from tests.helpers import (
    build_test_client,
    install_recording_invitation_email_sender,
    install_test_supabase_user,
)


class FakeSubscriptionOAuthClient:
    async def start(
        self,
        provider: SubscriptionOAuthProvider,
    ) -> SubscriptionOAuthAuthorization:
        return SubscriptionOAuthAuthorization(
            authorization_url=f"https://auth.example.test/{provider.value}",
            expires_at=datetime.now(tz=UTC) + timedelta(minutes=10),
            flow_payload={"provider": provider.value},
            user_code=None,
        )

    async def complete(
        self,
        provider: SubscriptionOAuthProvider,
        *,
        flow_payload: dict[str, object],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        assert flow_payload == {"provider": provider.value}
        assert authorization_response == f"{provider.value}-code"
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

        pass_started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(user_token),
            json={"provider": "vercel_token_pass"},
        )
        assert "flow_payload" not in pass_started.json()
        pass_completed = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(user_token),
            json={
                "session_token": pass_started.json()["session_token"],
                "authorization_response": "vercel_token_pass-code",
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

    assert pass_started.status_code == 201
    assert "access" not in pass_started.text
    assert pass_completed.status_code == 200
    assert pass_completed.json()["name"] == "VERCEL_TOKEN_PASS_API_KEY"
    assert pass_completed.json()["credential_scope"] == "user"
    assert pass_completed.json()["owner_user_id"] == bootstrap.json()["user_id"]
    assert pass_completed.json()["cloud_removed"] is False
    assert unsupported.status_code == 422
    listed_by_provider = {
        item["oauth_provider"]: item for item in listed.json()["credentials"]
    }
    assert set(listed_by_provider) == {"vercel_token_pass"}
    assert all(
        item["credential_kind"] == "oauth" for item in listed_by_provider.values()
    )
    assert "access_token" not in listed.text


def test_plans_dari_may_not_hold_connect_only_on_the_users_computer() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.removed.payload",
            subject="sup_removed_123",
            email="removed@example.test",
            display_name="Removed",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        user_id = bootstrap.json()["user_id"]
        organization_id = bootstrap.json()["organizations"][0]["id"]
        service = client.app.state.organization_credential_oauth_service
        service._oauth_client = FakeSubscriptionOAuthClient()
        base = f"/v1/organizations/{organization_id}/credentials"

        refused = {
            provider: client.post(
                f"{base}/oauth/sessions",
                headers=_auth_headers(user_token),
                json={"provider": provider},
            )
            for provider in (
                "openai_codex",
                "anthropic_claude_code",
                "meta_muse",
                "xai_grok",
                "opencode_go",
            )
        }
        # A sign-in begun before this release cannot finish either.
        begun = asyncio.run(
            service._seal(
                {
                    "version": 1,
                    "provider": "openai_codex",
                    "organization_id": organization_id,
                    "user_id": user_id,
                    "expires_at": (
                        datetime.now(tz=UTC) + timedelta(minutes=5)
                    ).timestamp(),
                    "flow_payload": {"provider": "openai_codex"},
                }
            )
        )
        finished = client.post(
            f"{base}/oauth/sessions/complete",
            headers=_auth_headers(user_token),
            json={"session_token": begun, "authorization_response": ""},
        )

        # A Cloud plan connected before stays listed, marked, until it is deleted.
        async def connected_before() -> None:
            async with client.app.state.db_session_factory() as session:
                for name, provider in (
                    (
                        "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                        SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
                    ),
                    ("OPENCODE_GO_OAUTH_TOKEN", SubscriptionOAuthProvider.OPENCODE_GO),
                ):
                    await client.app.state.organization_credential_service.upsert_oauth_credential(
                        session,
                        organization_id,
                        name=name,
                        credential=SubscriptionOAuthCredential(
                            provider=provider,
                            access_token="old-access",
                            refresh_token="old-refresh",
                            expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
                            account_id=None,
                        ),
                        encrypted_value="sealed",
                        user_id=user_id,
                    )

        asyncio.run(connected_before())
        listed = client.get(base, headers=_auth_headers(user_token))
        disconnected = client.delete(
            f"{base}/ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN?scope=user",
            headers=_auth_headers(user_token),
        )

    for provider, response in refused.items():
        assert response.status_code == 400, provider
        assert "Connect it on your computer instead" in response.json()["detail"]
    assert (
        "`dari accounts subscription connect codex --on local`"
        in (refused["openai_codex"].json()["detail"])
    )
    assert (
        "`dari accounts subscription connect opencode-go --on local`"
        in (refused["opencode_go"].json()["detail"])
    )
    assert finished.status_code == 400
    listed_by_provider = {
        item["oauth_provider"]: item for item in listed.json()["credentials"]
    }
    assert set(listed_by_provider) == {"anthropic_claude_code", "opencode_go"}
    for old in listed_by_provider.values():
        assert old["cloud_removed"] is True
        assert old["subscription_active"] is False
    assert disconnected.status_code == 200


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
            json={"provider": "vercel_token_pass"},
        )
        completed = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(member_token),
            json={
                "session_token": started.json()["session_token"],
                "authorization_response": "vercel_token_pass-code",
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
            f"/v1/organizations/{organization_id}/credentials/VERCEL_TOKEN_PASS_API_KEY?scope=user",
            headers=_auth_headers(member_token),
        )
        unscoped_delete = client.delete(
            f"/v1/organizations/{organization_id}/credentials/VERCEL_TOKEN_PASS_API_KEY",
            headers=_auth_headers(member_token),
        )

    assert listed_before_connect.status_code == 200
    assert listed_before_connect.json() == {
        "credentials": [],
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


def test_listing_with_refresh_usage_reads_token_pass_plans() -> None:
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
        started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(token),
            json={"provider": "vercel_token_pass"},
        )
        assert (
            client.post(
                f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
                headers=_auth_headers(token),
                json={
                    "session_token": started.json()["session_token"],
                    "authorization_response": "vercel_token_pass-code",
                },
            ).status_code
            == 200
        )

        now = datetime.now(tz=UTC).replace(microsecond=0)
        reader = client.app.state.subscription_usage_reader
        pass_reads: list[str] = []

        async def read_token_pass_usage(
            access_token: str, account_id: str | None
        ) -> SubscriptionUsage:
            pass_reads.append(access_token)
            return SubscriptionUsage(
                utilization=0.19,
                resets_at=now + timedelta(days=3),
                windows=(
                    SubscriptionUsageWindow(43200, 0.19, now + timedelta(days=3)),
                ),
            )

        reader._read_token_pass_usage = read_token_pass_usage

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

        # A plain listing never calls the provider.
        assert listed(refresh=False) == {"vercel_token_pass": None}
        assert pass_reads == []

        usage = listed(refresh=True)
        assert pass_reads == ["vercel_token_pass-access"]
        assert [
            (window["label"], window["utilization"])
            for window in usage["vercel_token_pass"]["windows"]
        ] == [("Monthly", 0.19)]

        # Fresh readings are not read again.
        assert listed(refresh=True) == usage
        assert len(pass_reads) == 1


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
            json={"provider": "vercel_token_pass"},
        )
        client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(token),
            json={
                "session_token": started.json()["session_token"],
                "authorization_response": "vercel_token_pass-code",
            },
        )

        async def refused(
            access_token: str, account_id: str | None
        ) -> SubscriptionUsage:
            raise SubscriptionOAuthProviderError(
                "Vercel Token Pass usage read failed with provider status 403."
            )

        client.app.state.subscription_usage_reader._read_token_pass_usage = refused
        response = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
            params={"refresh_usage": "true"},
        )
        assert response.status_code == 200
        [credential] = response.json()["credentials"]
        assert credential["oauth_provider"] == "vercel_token_pass"
        assert credential["usage"] is None

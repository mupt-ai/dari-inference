from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from agent_host.contracts import (
    SubscriptionOAuthAuthorization,
    SubscriptionOAuthCredential,
    SubscriptionOAuthProvider,
)
from agent_host.db import OrganizationBillingSubscription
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
            user_code="ABCD-EFGH" if provider is SubscriptionOAuthProvider.OPENAI_CODEX else None,
        )

    async def complete(
        self,
        provider: SubscriptionOAuthProvider,
        *,
        flow_payload: dict[str, object],
        authorization_response: str,
    ) -> SubscriptionOAuthCredential:
        assert flow_payload == {"provider": provider.value}
        assert authorization_response == ("" if provider is SubscriptionOAuthProvider.OPENAI_CODEX else f"{provider.value}-code")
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


def test_owner_can_upsert_list_and_delete_credentials_without_plaintext_reads() -> None:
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

        created_by_id = client.post(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(user_token),
            json={"name": "ACME_API_KEY", "value": "sk-acme"},
        )
        created = client.put(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(user_token),
            json={"value": "sk-first"},
        )
        updated = client.put(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(user_token),
            json={"value": "sk-second"},
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(user_token),
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(user_token),
        )
        recreated = client.post(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(user_token),
            json={"name": "OPENAI_API_KEY", "value": "sk-third"},
        )

    assert created_by_id.status_code == 201
    assert created_by_id.json()["name"] == "ACME_API_KEY"
    assert "created" not in created_by_id.json()
    assert "value" not in created_by_id.json()

    assert created.status_code == 201
    assert created.json()["name"] == "OPENAI_API_KEY"
    assert created.json()["created"] is True
    assert "value" not in created.json()

    assert updated.status_code == 200
    assert updated.json()["created"] is False
    assert "value" not in updated.json()

    assert listed.status_code == 200
    assert listed.json()["credentials"] == [
        {
            "id": created_by_id.json()["id"],
            "name": "ACME_API_KEY",
            "label": None,
            "provider": None,
            "auth_scheme": None,
            "safe_metadata": {},
            "payload_version": 1,
            "credential_kind": "secret",
            "credential_scope": "organization",
            "owner_user_id": None,
            "oauth_provider": None,
            "created_by_user_id": created_by_id.json()["created_by_user_id"],
            "updated_by_user_id": created_by_id.json()["updated_by_user_id"],
            "created_at": created_by_id.json()["created_at"],
            "updated_at": created_by_id.json()["updated_at"],
            "last_used_at": None,
            "unavailable_until": None,
            "unavailable_reason": None,
            "deleted_at": None,
        },
        {
            "id": updated.json()["id"],
            "name": "OPENAI_API_KEY",
            "label": None,
            "provider": None,
            "auth_scheme": None,
            "safe_metadata": {},
            "payload_version": 1,
            "credential_kind": "secret",
            "credential_scope": "organization",
            "owner_user_id": None,
            "oauth_provider": None,
            "created_by_user_id": updated.json()["created_by_user_id"],
            "updated_by_user_id": updated.json()["updated_by_user_id"],
            "created_at": updated.json()["created_at"],
            "updated_at": updated.json()["updated_at"],
            "last_used_at": None,
            "unavailable_until": None,
            "unavailable_reason": None,
            "deleted_at": None,
        },
    ]

    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert "value" not in deleted.json()

    assert recreated.status_code == 201
    assert recreated.json()["id"] == updated.json()["id"]
    assert recreated.json()["deleted_at"] is None
    assert "value" not in recreated.json()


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
    assert unsupported.status_code == 422
    listed_by_provider = {
        item["oauth_provider"]: item for item in listed.json()["credentials"]
    }
    assert set(listed_by_provider) == {"openai_codex", "anthropic_claude_code"}
    assert all(
        item["credential_kind"] == "oauth" for item in listed_by_provider.values()
    )
    assert "access_token" not in listed.text


def test_non_admin_members_manage_personal_oauth_but_not_organization_secrets() -> None:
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
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(owner_token),
            json={"name": "OWNER_ONLY_API_KEY", "value": "sk-owner"},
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
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(member_token),
            json={"name": "ACME_API_KEY", "value": "sk-test"},
        )
        stored = client.put(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(member_token),
            json={"value": "sk-test"},
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(member_token),
        )
        personal_deleted = client.delete(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_CODEX_OAUTH_TOKEN?scope=user",
            headers=_auth_headers(member_token),
        )

    assert listed_before_connect.status_code == 200
    assert listed_before_connect.json() == {
        "credentials": [],
        "personal_subscriptions_allowed": False,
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
    assert stored.status_code == 403
    assert deleted.status_code == 403
    assert personal_deleted.status_code == 200
    assert personal_deleted.json()["id"] == completed.json()["id"]


def test_credential_list_reports_whether_personal_subscriptions_are_allowed() -> None:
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
            return listed.json()["personal_subscriptions_allowed"]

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


def test_subscription_usage_limit_hold_round_trips_through_the_api() -> None:
    internal_headers = {"X-Dari-Internal-Token": "test-routing-internal-token"}
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.holder.payload",
            subject="sup_holder_123",
            email="holder@example.test",
            display_name="Holder",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        user_id = bootstrap.json()["user_id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_auth_headers(token),
            json={"provider": "openai_codex"},
        )
        completed = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_auth_headers(token),
            json={
                "session_token": started.json()["session_token"],
                "authorization_response": "",
            },
        )
        assert completed.status_code == 200
        assert completed.json()["unavailable_until"] is None

        resets_at = (datetime.now(tz=UTC) + timedelta(hours=2)).replace(microsecond=0)
        unauthorized = client.post(
            "/internal/routing/subscriptions/unavailable",
            headers={"X-Dari-Internal-Token": "wrong"},
            json={
                "user_id": user_id,
                "oauth_provider": "openai_codex",
                "unavailable_until": resets_at.isoformat(),
                "reason": "ChatGPT usage limit reached.",
            },
        )
        assert unauthorized.status_code == 401
        held = client.post(
            "/internal/routing/subscriptions/unavailable",
            headers=internal_headers,
            json={
                "user_id": user_id,
                "oauth_provider": "openai_codex",
                "unavailable_until": resets_at.isoformat(),
                "reason": "ChatGPT usage limit reached.",
            },
        )
        assert held.status_code == 200
        assert held.json() == {"updated": True}
        unknown = client.post(
            "/internal/routing/subscriptions/unavailable",
            headers=internal_headers,
            json={
                "user_id": user_id,
                "oauth_provider": "anthropic_claude_code",
                "unavailable_until": resets_at.isoformat(),
                "reason": "Claude Code usage limit reached.",
            },
        )
        assert unknown.json() == {"updated": False}

        listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
        )
        [credential] = listed.json()["credentials"]
        assert datetime.fromisoformat(credential["unavailable_until"]) == resets_at
        assert credential["unavailable_reason"] == "ChatGPT usage limit reached."

        cleared = client.post(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_CODEX_OAUTH_TOKEN/mark-available",
            headers=_auth_headers(token),
        )
        assert cleared.status_code == 200
        assert cleared.json()["unavailable_until"] is None
        assert cleared.json()["unavailable_reason"] is None
        missing = client.post(
            f"/v1/organizations/{organization_id}/credentials/ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN/mark-available",
            headers=_auth_headers(token),
        )
        assert missing.status_code == 404

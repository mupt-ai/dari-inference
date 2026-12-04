from __future__ import annotations

import asyncio
from datetime import UTC, datetime


from agent_host.contracts import SubscriptionOAuthProvider
from agent_host.db import (
    OrganizationBillingSubscription,
    OrganizationCredential,
)
from tests.helpers import (
    build_test_client,
    install_recording_invitation_email_sender,
    install_test_supabase_user,
)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _store_subscription(
    client, *, user_id: str, provider: SubscriptionOAuthProvider, name: str
) -> str:
    """A subscription row as hosted Dari stored one before it stopped holding plans."""

    async def store() -> str:
        now = datetime.now(tz=UTC)
        async with client.app.state.db_session_factory() as session:
            record = OrganizationCredential(
                id=f"cred_{name.lower()}",
                organization_id=None,
                owner_user_id=user_id,
                scope="user",
                name=name,
                credential_kind="oauth",
                oauth_provider=provider.value,
                ciphertext="sealed",
                kms_key_name="test",
                value_fingerprint="fingerprint",
                safe_metadata={},
                created_by_user_id=user_id,
                updated_by_user_id=user_id,
                created_at=now,
                updated_at=now,
            )
            session.add(record)
            await session.commit()
            return record.id

    return asyncio.run(store())


def test_dari_holds_no_subscription_plans() -> None:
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
        base = f"/v1/organizations/{organization_id}/credentials"

        # Nothing connects a plan on Dari any more.
        connect = client.post(
            f"{base}/oauth/sessions",
            headers=_auth_headers(user_token),
            json={"provider": "vercel_token_pass"},
        )
        # A plan connected before stays listed, marked, until it is deleted.
        for name, provider in (
            (
                "ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN",
                SubscriptionOAuthProvider.ANTHROPIC_CLAUDE_CODE,
            ),
            ("VERCEL_TOKEN_PASS_API_KEY", SubscriptionOAuthProvider.VERCEL_TOKEN_PASS),
        ):
            _store_subscription(client, user_id=user_id, provider=provider, name=name)
        listed = client.get(base, headers=_auth_headers(user_token))
        disconnected = client.delete(
            f"{base}/ANTHROPIC_CLAUDE_CODE_OAUTH_TOKEN?scope=user",
            headers=_auth_headers(user_token),
        )

    assert connect.status_code in (404, 405)
    listed_by_provider = {
        item["oauth_provider"]: item for item in listed.json()["credentials"]
    }
    assert set(listed_by_provider) == {"anthropic_claude_code", "vercel_token_pass"}
    for old in listed_by_provider.values():
        assert old["cloud_removed"] is True
        assert old["subscription_active"] is False
    assert "sealed" not in listed.text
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
        listed_before_connect = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(member_token),
        )
        stored_id = _store_subscription(
            client,
            user_id=member_bootstrap.json()["user_id"],
            provider=SubscriptionOAuthProvider.VERCEL_TOKEN_PASS,
            name="VERCEL_TOKEN_PASS_API_KEY",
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
    assert listed_after_connect.status_code == 200
    assert [item["id"] for item in listed_after_connect.json()["credentials"]] == [
        stored_id
    ]
    assert [item["id"] for item in owner_listed.json()["credentials"]] == [
        owner_secret.json()["id"]
    ]
    assert created.status_code == 403
    assert deleted.status_code == 403
    assert unscoped_delete.status_code == 422
    assert personal_deleted.status_code == 200
    assert personal_deleted.json()["id"] == stored_id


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

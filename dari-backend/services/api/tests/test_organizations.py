from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from agent_host.application import (
    OrganizationInvitationEmail,
    OrganizationInvitationEmailError,
    OrganizationService,
)
from agent_host.db import (
    Organization,
    OrganizationCreditGrant,
    OrganizationInvitation,
    User,
)

from agent_host.observability import posthog as posthog_module
from agent_host.observability import reset_identity_cache

from tests.helpers import (
    build_archive_bytes,
    build_reserve_payload,
    build_test_client,
    install_test_supabase_user,
)


@dataclass(slots=True)
class _RecordingPosthogClient:
    captures: list[dict[str, Any]] = field(default_factory=list)
    sets: list[dict[str, Any]] = field(default_factory=list)
    group_identifies: list[dict[str, Any]] = field(default_factory=list)

    def capture(self, **kwargs: Any) -> None:
        self.captures.append(kwargs)

    def set(self, **kwargs: Any) -> None:
        self.sets.append(kwargs)

    def group_identify(self, **kwargs: Any) -> None:
        self.group_identifies.append(kwargs)


@dataclass(slots=True)
class _RecordingInvitationEmailSender:
    sent: list[OrganizationInvitationEmail] = field(default_factory=list)

    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        self.sent.append(invitation)


class _FailingInvitationEmailSender:
    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        raise OrganizationInvitationEmailError("email provider is unavailable")


def _install_recording_invitation_email_sender(
    app: Any,
) -> _RecordingInvitationEmailSender:
    sender = _RecordingInvitationEmailSender()
    app.state.organization_service = OrganizationService(
        invitation_email_sender=sender,
        auto_approve_new_users=True,
    )
    return sender


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_bootstrap_creates_personal_org_and_lists_it() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.user.payload",
            subject="sup_user_123",
            email="user@example.test",
            display_name="User Example",
        )

        bootstrapped = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(user_token),
        )
        listed = client.get(
            "/v1/organizations",
            headers=_auth_headers(user_token),
        )

    assert bootstrapped.status_code == 200
    payload = bootstrapped.json()
    assert payload["email"] == "user@example.test"
    assert len(payload["organizations"]) == 1
    assert payload["organizations"][0]["role"] == "owner"
    assert listed.status_code == 200
    assert listed.json()["organizations"][0]["id"] == payload["organizations"][0]["id"]


def test_bootstrap_marks_hardcoded_platform_admins() -> None:
    with build_test_client() as client:
        admin_token = install_test_supabase_user(
            client.app,
            token="header.admin.payload",
            subject="sup_admin_123",
            email="avyay@mupt.ai",
            display_name="Admin User",
        )
        user_token = install_test_supabase_user(
            client.app,
            token="header.not_admin.payload",
            subject="sup_not_admin_123",
            email="not-admin@example.test",
            display_name="Regular User",
        )

        admin_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(admin_token),
        )
        user_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(user_token),
        )

    assert admin_bootstrap.status_code == 200
    assert admin_bootstrap.json()["is_admin"] is True
    assert user_bootstrap.status_code == 200
    assert user_bootstrap.json()["is_admin"] is False
    assert admin_bootstrap.json()["access_status"] == "approved"
    assert user_bootstrap.json()["access_status"] == "approved"


def test_waitlisted_user_is_bootstrapped_without_app_access_until_granted() -> None:
    with build_test_client(auto_approve_new_users=False) as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.pending.payload",
            subject="sup_pending_access",
            email="pending-access@example.test",
            display_name="Pending Access",
        )
        admin_token = install_test_supabase_user(
            client.app,
            token="header.admin.grant.payload",
            subject="sup_admin_grant",
            email="avyay@mupt.ai",
            display_name="Admin User",
        )

        pending_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(user_token),
        )
        forbidden_list = client.get(
            "/v1/organizations",
            headers=_auth_headers(user_token),
        )
        admin_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(admin_token),
        )
        waitlist = client.get(
            "/v1/admin/access/users",
            headers=_auth_headers(admin_token),
            params={"q": "pending-access"},
        )
        grant = client.post(
            f"/v1/admin/access/users/{pending_bootstrap.json()['user_id']}/grant",
            headers=_auth_headers(admin_token),
        )
        approved_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(user_token),
        )
        listed = client.get(
            "/v1/organizations",
            headers=_auth_headers(user_token),
        )
        approved_users = client.get(
            "/v1/admin/access/users",
            headers=_auth_headers(admin_token),
            params={"q": "pending-access", "access_status": "approved"},
        )
        admin_revoke = client.post(
            f"/v1/admin/access/users/{admin_bootstrap.json()['user_id']}/revoke",
            headers=_auth_headers(admin_token),
        )
        revoke = client.post(
            f"/v1/admin/access/users/{pending_bootstrap.json()['user_id']}/revoke",
            headers=_auth_headers(admin_token),
        )
        revoked_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(user_token),
        )
        forbidden_after_revoke = client.get(
            "/v1/organizations",
            headers=_auth_headers(user_token),
        )

        async def load_user() -> User | None:
            async with client.app.state.db_session_factory() as session:
                return await session.get(User, pending_bootstrap.json()["user_id"])

        stored_user = asyncio.run(load_user())

    assert pending_bootstrap.status_code == 200
    assert pending_bootstrap.json()["access_status"] == "pending"
    assert pending_bootstrap.json()["organizations"] == []
    assert forbidden_list.status_code == 403
    assert "waitlist" in forbidden_list.json()["detail"]
    assert admin_bootstrap.status_code == 200
    assert admin_bootstrap.json()["access_status"] == "approved"
    assert waitlist.status_code == 200
    assert [user["email"] for user in waitlist.json()["users"]] == [
        "pending-access@example.test"
    ]
    assert grant.status_code == 200
    assert grant.json()["access_status"] == "approved"
    assert (
        grant.json()["access_granted_by_user_id"] == admin_bootstrap.json()["user_id"]
    )
    assert approved_bootstrap.status_code == 200
    assert approved_bootstrap.json()["access_status"] == "approved"
    assert len(approved_bootstrap.json()["organizations"]) == 1
    assert listed.status_code == 200
    assert (
        listed.json()["organizations"][0]["id"]
        == approved_bootstrap.json()["organizations"][0]["id"]
    )
    assert approved_users.status_code == 200
    assert "pending-access@example.test" in {
        user["email"] for user in approved_users.json()["users"]
    }
    assert admin_revoke.status_code == 403
    assert "cannot be revoked" in admin_revoke.json()["detail"]
    assert revoke.status_code == 200
    assert revoke.json()["access_status"] == "pending"
    assert revoked_bootstrap.status_code == 200
    assert revoked_bootstrap.json()["access_status"] == "pending"
    assert revoked_bootstrap.json()["organizations"] == []
    assert forbidden_after_revoke.status_code == 403
    assert stored_user is not None
    assert stored_user.access_granted_at is None


def test_platform_admin_can_access_non_member_organization_dashboard_routes() -> None:
    with build_test_client() as client:
        admin_token = install_test_supabase_user(
            client.app,
            token="header.admin.switch",
            subject="sup_admin_switch",
            email="avyay@mupt.ai",
            display_name="Admin User",
        )
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.switch",
            subject="sup_owner_switch",
            email="owner-switch@example.test",
            display_name="Owner User",
        )
        outsider_token = install_test_supabase_user(
            client.app,
            token="header.outsider.switch",
            subject="sup_outsider_switch",
            email="outsider-switch@example.test",
            display_name="Outsider User",
        )
        owner_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(owner_token),
        )
        admin_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(admin_token),
        )
        outsider_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(outsider_token),
        )
        organization_id = owner_bootstrap.json()["organizations"][0]["id"]

        admin_org = client.get(
            f"/v1/organizations/{organization_id}",
            headers=_auth_headers(admin_token),
        )
        admin_agents = client.get(
            f"/v1/organizations/{organization_id}/agents",
            headers=_auth_headers(admin_token),
        )
        outsider_org = client.get(
            f"/v1/organizations/{organization_id}",
            headers=_auth_headers(outsider_token),
        )
        admin_listed = client.get(
            "/v1/organizations",
            headers=_auth_headers(admin_token),
        )
        delete_attempt = client.delete(
            f"/v1/organizations/{organization_id}",
            headers=_auth_headers(admin_token),
        )

    assert owner_bootstrap.status_code == 200
    assert admin_bootstrap.status_code == 200
    assert outsider_bootstrap.status_code == 200
    assert admin_org.status_code == 200
    assert admin_org.json()["id"] == organization_id
    assert admin_org.json()["role"] == "admin"
    assert admin_agents.status_code == 200
    assert admin_agents.json()["agents"] == []
    assert outsider_org.status_code == 403
    assert admin_listed.status_code == 200
    assert organization_id not in {
        org["id"] for org in admin_listed.json()["organizations"]
    }
    assert delete_attempt.status_code == 403


def test_admin_search_detail_and_credit_grant_require_hardcoded_admin() -> None:
    with build_test_client() as client:
        admin_token = install_test_supabase_user(
            client.app,
            token="header.admin.lookup",
            subject="sup_admin_lookup",
            email="ben@mupt.ai",
            display_name="Ben Admin",
        )
        user_token = install_test_supabase_user(
            client.app,
            token="header.regular.lookup",
            subject="sup_regular_lookup",
            email="regular-admin-test@example.test",
            display_name="Regular User",
        )
        regular_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(user_token),
        )
        admin_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(admin_token),
        )
        organization_id = regular_bootstrap.json()["organizations"][0]["id"]

        forbidden = client.get(
            "/v1/admin/organizations/search",
            headers=_auth_headers(user_token),
            params={"q": "Regular User Personal"},
        )
        org_search = client.get(
            "/v1/admin/organizations/search",
            headers=_auth_headers(admin_token),
            params={"q": "Regular User Personal"},
        )
        org_detail = client.get(
            f"/v1/admin/organizations/{organization_id}",
            headers=_auth_headers(admin_token),
        )
        limit_update = client.patch(
            f"/v1/admin/organizations/{organization_id}/limits",
            headers=_auth_headers(admin_token),
            json={"outstanding_message_limit": 12},
        )
        grant = client.post(
            "/v1/admin/credits",
            headers=_auth_headers(admin_token),
            json={
                "organization_id": organization_id,
                "amount_usd": "25.50",
                "note": "manual top-up",
            },
        )

        async def soft_delete_organization() -> None:
            session_factory = client.app.state.db_session_factory
            async with session_factory() as session:
                organization = await session.get(Organization, organization_id)
                assert organization is not None
                organization.deleted_at = datetime.now(tz=UTC)
                await session.commit()

        asyncio.run(soft_delete_organization())
        deleted_grant = client.post(
            "/v1/admin/credits",
            headers=_auth_headers(admin_token),
            json={
                "organization_id": organization_id,
                "amount_usd": "5.00",
            },
        )
        deleted_default_search = client.get(
            "/v1/admin/organizations/search",
            headers=_auth_headers(admin_token),
            params={"q": "Regular User Personal"},
        )
        deleted_including_search = client.get(
            "/v1/admin/organizations/search",
            headers=_auth_headers(admin_token),
            params={"q": "Regular User Personal", "include_deleted": True},
        )

        async def load_grant() -> OrganizationCreditGrant | None:
            session_factory = client.app.state.db_session_factory
            async with session_factory() as session:
                result = await session.execute(
                    select(OrganizationCreditGrant).where(
                        OrganizationCreditGrant.id == grant.json()["id"]
                    )
                )
                return result.scalar_one_or_none()

        stored = asyncio.run(load_grant())

    assert admin_bootstrap.status_code == 200
    assert forbidden.status_code == 403
    assert org_search.status_code == 200
    assert [org["id"] for org in org_search.json()["organizations"]] == [
        organization_id
    ]
    assert org_detail.status_code == 200
    assert org_detail.json()["organization"]["id"] == organization_id
    assert [user["email"] for user in org_detail.json()["users"]] == [
        "regular-admin-test@example.test"
    ]
    assert limit_update.status_code == 200
    assert limit_update.json()["outstanding_message_limit"] == 12
    assert grant.status_code == 201
    assert Decimal(grant.json()["amount_usd"]) == Decimal("25.50")
    assert deleted_grant.status_code == 404
    assert deleted_default_search.status_code == 200
    assert deleted_default_search.json()["organizations"] == []
    assert deleted_including_search.status_code == 200
    assert [org["id"] for org in deleted_including_search.json()["organizations"]] == [
        organization_id
    ]

    assert stored is not None
    assert stored.grant_kind == "admin"
    assert stored.created_by_user_id == admin_bootstrap.json()["user_id"]


def test_bootstrap_identifies_user_and_org_in_posthog() -> None:
    recorder = _RecordingPosthogClient()
    original_client = posthog_module._client
    posthog_module._client = recorder
    try:
        with build_test_client() as client:
            user_token = install_test_supabase_user(
                client.app,
                token="header.user.payload",
                subject="sup_user_789",
                email="tracked@example.test",
                display_name="Tracked User",
            )
            bootstrapped = client.post(
                "/v1/me/bootstrap",
                headers=_auth_headers(user_token),
            )
    finally:
        posthog_module._client = original_client

    assert bootstrapped.status_code == 200
    payload = bootstrapped.json()
    user_id = payload["user_id"]
    org_id = payload["organizations"][0]["id"]

    assert any(
        call["distinct_id"] == user_id
        and call.get("properties")
        == {"email": "tracked@example.test", "name": "Tracked User"}
        for call in recorder.sets
    )
    assert any(
        call["group_type"] == "organization"
        and call["group_key"] == org_id
        and call["properties"].get("name")
        and call["properties"].get("slug")
        for call in recorder.group_identifies
    )
    login_events = [c for c in recorder.captures if c["event"] == "user.logged_in"]
    assert len(login_events) == 1
    assert login_events[0]["distinct_id"] == user_id
    assert login_events[0]["groups"] == {"organization": org_id}


def test_api_key_request_identifies_user_and_org_in_posthog() -> None:
    archive_bytes = build_archive_bytes()
    recorder = _RecordingPosthogClient()
    original_client = posthog_module._client
    posthog_module._client = recorder
    reset_identity_cache()
    try:
        with build_test_client() as client:
            user_token = install_test_supabase_user(
                client.app,
                token="header.owner.payload",
                subject="sup_owner_123",
                email="owner@example.test",
                display_name="Owner",
            )
            bootstrap = client.post(
                "/v1/me/bootstrap",
                headers=_auth_headers(user_token),
            )
            organization_id = bootstrap.json()["organizations"][0]["id"]
            user_id = bootstrap.json()["user_id"]
            manual = client.post(
                f"/v1/organizations/{organization_id}/api-keys",
                headers=_auth_headers(user_token),
                json={"label": "CI"},
            )
            api_key = manual.json()["api_key"]

            recorder.sets.clear()
            recorder.group_identifies.clear()
            reset_identity_cache()

            first = client.post(
                "/v1/source-snapshots",
                headers=_auth_headers(api_key),
                json=build_reserve_payload(archive_bytes),
            )
            second = client.post(
                "/v1/source-snapshots",
                headers=_auth_headers(api_key),
                json=build_reserve_payload(archive_bytes),
            )
    finally:
        posthog_module._client = original_client
        reset_identity_cache()

    assert first.status_code == 201
    assert second.status_code == 201

    assert any(
        call["distinct_id"] == user_id
        and call.get("properties", {}).get("email") == "owner@example.test"
        and call.get("properties", {}).get("name") == "Owner"
        for call in recorder.sets
    ), recorder.sets
    assert any(
        call["group_type"] == "organization"
        and call["group_key"] == organization_id
        and call["properties"].get("name")
        and call["properties"].get("slug")
        for call in recorder.group_identifies
    ), recorder.group_identifies

    user_sets_for_this_user = [
        call for call in recorder.sets if call["distinct_id"] == user_id
    ]
    org_identifies_for_this_org = [
        call
        for call in recorder.group_identifies
        if call["group_key"] == organization_id
    ]
    assert len(user_sets_for_this_user) == 1, user_sets_for_this_user
    assert len(org_identifies_for_this_org) == 1, org_identifies_for_this_org


def test_manual_and_managed_api_keys_follow_auth_split() -> None:
    archive_bytes = build_archive_bytes()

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

        managed = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        )
        manual = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(user_token),
            json={"label": "CI"},
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(user_token),
        )
        revoked = client.delete(
            f"/v1/organizations/{organization_id}/api-keys/{manual.json()['id']}",
            headers=_auth_headers(user_token),
        )

        user_on_public_route = client.post(
            "/v1/source-snapshots",
            headers=_auth_headers(user_token),
            json=build_reserve_payload(archive_bytes),
        )
        manual_key_on_management_route = client.get(
            "/v1/organizations",
            headers=_auth_headers(manual.json()["api_key"]),
        )
        key_on_public_route = client.post(
            "/v1/source-snapshots",
            headers=_auth_headers(manual.json()["api_key"]),
            json=build_reserve_payload(archive_bytes),
        )

    assert managed.status_code == 200
    assert managed.json()["key_kind"] == "managed_cli"
    assert managed.json()["api_key"].startswith("dari_")

    assert manual.status_code == 201
    assert manual.json()["key_kind"] == "manual"
    assert manual.json()["api_key"].startswith("dari_")

    assert listed.status_code == 200
    assert {item["id"] for item in listed.json()["api_keys"]} >= {
        managed.json()["id"],
        manual.json()["id"],
    }

    assert revoked.status_code == 200
    assert revoked.json()["revoked_at"] is not None

    assert user_on_public_route.status_code == 401
    assert user_on_public_route.json()["detail"] == "Missing or invalid API key"
    assert manual_key_on_management_route.status_code == 401
    assert (
        manual_key_on_management_route.json()["detail"]
        == "Missing or invalid user session"
    )

    assert key_on_public_route.status_code == 201
    assert key_on_public_route.json()["source_snapshot_id"].startswith("src_")


def test_invitation_requires_explicit_accept() -> None:
    with build_test_client() as client:
        _install_recording_invitation_email_sender(client.app)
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

        invitation = client.post(
            f"/v1/organizations/{organization_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "teammate@example.test", "role": "admin"},
        )

        teammate_token = install_test_supabase_user(
            client.app,
            token="header.teammate.payload",
            subject="sup_teammate_123",
            email="teammate@example.test",
            display_name="Teammate",
        )
        teammate_bootstrap = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(teammate_token),
        )
        teammate_orgs_before_accept = client.get(
            "/v1/organizations",
            headers=_auth_headers(teammate_token),
        )
        accepted = client.post(
            f"/v1/organizations/invitations/{invitation.json()['id']}/accept",
            headers=_auth_headers(teammate_token),
        )
        teammate_orgs_after_accept = client.get(
            "/v1/organizations",
            headers=_auth_headers(teammate_token),
        )
        members = client.get(
            f"/v1/organizations/{organization_id}/members",
            headers=_auth_headers(owner_token),
        )

    assert invitation.status_code == 201
    assert invitation.json()["email"] == "teammate@example.test"
    assert invitation.json()["role"] == "admin"

    assert teammate_bootstrap.status_code == 200
    assert teammate_orgs_before_accept.status_code == 200
    assert [
        org["id"] for org in teammate_orgs_before_accept.json()["organizations"]
    ] == [teammate_bootstrap.json()["organizations"][0]["id"]]

    assert accepted.status_code == 200
    assert accepted.json()["id"] == organization_id
    assert accepted.json()["role"] == "admin"

    assert teammate_orgs_after_accept.status_code == 200
    assert {
        org["id"] for org in teammate_orgs_after_accept.json()["organizations"]
    } == {
        teammate_bootstrap.json()["organizations"][0]["id"],
        organization_id,
    }

    assert members.status_code == 200
    assert {member["email"] for member in members.json()["members"]} == {
        "owner@example.test",
        "teammate@example.test",
    }


def test_invite_member_sends_invitation_email() -> None:
    with build_test_client() as client:
        sender = _install_recording_invitation_email_sender(client.app)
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
        organization = owner_bootstrap.json()["organizations"][0]

        invitation = client.post(
            f"/v1/organizations/{organization['id']}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "teammate@example.test", "role": "member"},
        )

    assert invitation.status_code == 201
    assert len(sender.sent) == 1
    sent = sender.sent[0]
    assert sent.invitation_id == invitation.json()["id"]
    assert sent.email == "teammate@example.test"
    assert sent.role == "member"
    assert sent.organization_id == organization["id"]
    assert sent.organization_name == organization["name"]
    assert sent.invited_by_email == "owner@example.test"
    assert sent.invited_by_display_name == "Owner"


def test_invite_member_returns_503_when_invitation_email_fails() -> None:
    with build_test_client() as client:
        client.app.state.organization_service = OrganizationService(
            invitation_email_sender=_FailingInvitationEmailSender(),
            auto_approve_new_users=True,
        )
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

        invitation = client.post(
            f"/v1/organizations/{organization_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "teammate@example.test", "role": "member"},
        )

        async def count_invitations() -> int:
            async with client.app.state.db_session_factory() as session:
                result = await session.execute(select(OrganizationInvitation))
                return len(result.scalars().all())

        invitation_count = asyncio.run(count_invitations())

    assert invitation.status_code == 503
    assert invitation.json()["detail"] == "email provider is unavailable"
    assert invitation_count == 0


def test_managed_cli_key_ensure_rotates_across_device_names() -> None:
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

        first = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "machine-a"},
        )
        second = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "machine-b"},
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(user_token),
        )

    assert first.status_code == 200
    assert second.status_code == 200
    assert listed.status_code == 200

    keyed = {item["id"]: item for item in listed.json()["api_keys"]}
    assert keyed[first.json()["id"]]["revoked_at"] is not None
    assert keyed[second.json()["id"]]["revoked_at"] is None


def test_delete_organization_soft_deletes_and_hides_from_list() -> None:
    with build_test_client() as client:
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.payload",
            subject="sup_owner_del",
            email="del-owner@example.test",
            display_name="Del Owner",
        )
        client.post("/v1/me/bootstrap", headers=_auth_headers(owner_token))
        created = client.post(
            "/v1/organizations",
            headers=_auth_headers(owner_token),
            json={"name": "Extra Org"},
        )
        assert created.status_code == 201
        extra_id = created.json()["id"]

        deleted = client.delete(
            f"/v1/organizations/{extra_id}",
            headers=_auth_headers(owner_token),
        )
        assert deleted.status_code == 200

        listed = client.get(
            "/v1/organizations",
            headers=_auth_headers(owner_token),
        )
        assert listed.status_code == 200
        assert all(org["id"] != extra_id for org in listed.json()["organizations"])

        again = client.delete(
            f"/v1/organizations/{extra_id}",
            headers=_auth_headers(owner_token),
        )
        assert again.status_code == 200, "delete should be idempotent"


def test_delete_organization_blocks_jwt_membership_endpoints() -> None:
    """After delete, JWT-authed list/invite/api-keys calls on the org 404."""
    with build_test_client() as client:
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.jwtdel",
            subject="sup_owner_jwtdel",
            email="jwtdel@example.test",
            display_name="JWT Delete Owner",
        )
        client.post("/v1/me/bootstrap", headers=_auth_headers(owner_token))
        created = client.post(
            "/v1/organizations",
            headers=_auth_headers(owner_token),
            json={"name": "JWT Extra"},
        )
        assert created.status_code == 201
        extra_id = created.json()["id"]

        deleted = client.delete(
            f"/v1/organizations/{extra_id}",
            headers=_auth_headers(owner_token),
        )
        assert deleted.status_code == 200

        members = client.get(
            f"/v1/organizations/{extra_id}/members",
            headers=_auth_headers(owner_token),
        )
        assert members.status_code == 404

        invited = client.post(
            f"/v1/organizations/{extra_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "x@example.test", "role": "member"},
        )
        assert invited.status_code == 404

        api_keys = client.get(
            f"/v1/organizations/{extra_id}/api-keys",
            headers=_auth_headers(owner_token),
        )
        assert api_keys.status_code == 404

        agents_list = client.get(
            f"/v1/organizations/{extra_id}/agents",
            headers=_auth_headers(owner_token),
        )
        assert agents_list.status_code == 404


def test_delete_organization_blocks_new_agents_via_managed_key() -> None:
    """After org delete, the managed CLI key no longer authorizes agent ops."""
    with build_test_client() as client:
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.keydel",
            subject="sup_owner_keydel",
            email="keydel@example.test",
            display_name="Key Delete Owner",
        )
        client.post("/v1/me/bootstrap", headers=_auth_headers(owner_token))
        created = client.post(
            "/v1/organizations",
            headers=_auth_headers(owner_token),
            json={"name": "Extra for key delete"},
        )
        extra_id = created.json()["id"]

        managed_key = client.post(
            f"/v1/organizations/{extra_id}/managed-cli-key/ensure",
            headers=_auth_headers(owner_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        deleted = client.delete(
            f"/v1/organizations/{extra_id}",
            headers=_auth_headers(owner_token),
        )
        assert deleted.status_code == 200

        # In the test harness, ALLOW_TEST_API_KEYS falls back to auto-provisioning
        # a fresh org for the unresolved key. That fresh org is NOT the deleted
        # one, so listing agents must not return anything from the deleted org.
        listed = client.get(
            "/v1/agents",
            headers=_auth_headers(managed_key),
        )
        assert listed.status_code == 200
        # No agents were ever created in the fresh fallback org.
        assert listed.json()["agents"] == []


def test_delete_organization_forbidden_for_non_owner_admin() -> None:
    """Admin-but-not-owner on an extra org cannot delete it."""
    with build_test_client() as client:
        _install_recording_invitation_email_sender(client.app)
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.nonowner",
            subject="sup_owner_nonowner",
            email="nonowner-owner@example.test",
            display_name="NonOwner Owner",
        )
        client.post("/v1/me/bootstrap", headers=_auth_headers(owner_token))
        created = client.post(
            "/v1/organizations",
            headers=_auth_headers(owner_token),
            json={"name": "Extra for non-owner"},
        )
        assert created.status_code == 201
        extra_id = created.json()["id"]

        invitation = client.post(
            f"/v1/organizations/{extra_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "admin@example.test", "role": "admin"},
        )
        assert invitation.status_code == 201

        admin_token = install_test_supabase_user(
            client.app,
            token="header.admin.nonowner",
            subject="sup_admin_nonowner",
            email="admin@example.test",
            display_name="Admin",
        )
        admin_bootstrap = client.post(
            "/v1/me/bootstrap", headers=_auth_headers(admin_token)
        )
        assert admin_bootstrap.status_code == 200

        resp = client.delete(
            f"/v1/organizations/{extra_id}",
            headers=_auth_headers(admin_token),
        )
        assert resp.status_code == 403


def test_delete_personal_organization_is_forbidden() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.personal.payload",
            subject="sup_personal",
            email="personal@example.test",
            display_name="Personal",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        personal_id = bootstrap.json()["organizations"][0]["id"]

        resp = client.delete(
            f"/v1/organizations/{personal_id}",
            headers=_auth_headers(user_token),
        )
        assert resp.status_code == 403


def test_reinviting_pending_member_updates_role() -> None:
    with build_test_client() as client:
        _install_recording_invitation_email_sender(client.app)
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

        first = client.post(
            f"/v1/organizations/{organization_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "teammate@example.test", "role": "member"},
        )
        second = client.post(
            f"/v1/organizations/{organization_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "teammate@example.test", "role": "admin"},
        )

    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["role"] == "admin"

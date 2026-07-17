from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi.testclient import TestClient

from tests.helpers import (
    build_test_client,
    install_recording_invitation_email_sender,
    install_test_supabase_user,
)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@dataclass(frozen=True, slots=True)
class _RoleTestAccount:
    organization_id: str
    owner_token: str
    owner_user_id: str
    admin_token: str
    admin_user_id: str
    member_token: str
    member_user_id: str
    second_owner_token: str
    second_owner_user_id: str


def _bootstrap(
    client: TestClient,
    *,
    token: str,
    subject: str,
    email: str,
) -> dict[str, Any]:
    install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email,
        display_name=email.split("@", maxsplit=1)[0].replace("-", " ").title(),
    )
    response = client.post("/v1/me/bootstrap", headers=_headers(token))
    assert response.status_code == 200
    return response.json()


def _invite_and_accept(
    client: TestClient,
    *,
    organization_id: str,
    owner_token: str,
    invitee_token: str,
    email: str,
    role: str,
) -> None:
    invitation = client.post(
        f"/v1/organizations/{organization_id}/invitations",
        headers=_headers(owner_token),
        json={"email": email, "role": role},
    )
    assert invitation.status_code == 201
    accepted = client.post(
        f"/v1/organizations/invitations/{invitation.json()['id']}/accept",
        headers=_headers(invitee_token),
    )
    assert accepted.status_code == 200


def _seed_role_test_account(client: TestClient) -> _RoleTestAccount:
    install_recording_invitation_email_sender(client.app)
    owner_token = "role.owner.token"
    admin_token = "role.admin.token"
    member_token = "role.member.token"
    second_owner_token = "role.second-owner.token"
    owner = _bootstrap(
        client,
        token=owner_token,
        subject="sup_role_owner",
        email="role-owner@example.test",
    )
    admin = _bootstrap(
        client,
        token=admin_token,
        subject="sup_role_admin",
        email="role-admin@example.test",
    )
    member = _bootstrap(
        client,
        token=member_token,
        subject="sup_role_member",
        email="role-member@example.test",
    )
    second_owner = _bootstrap(
        client,
        token=second_owner_token,
        subject="sup_role_second_owner",
        email="role-second-owner@example.test",
    )
    created = client.post(
        "/v1/organizations",
        headers=_headers(owner_token),
        json={"name": "Role Test Team"},
    )
    assert created.status_code == 201
    organization_id = created.json()["id"]
    _invite_and_accept(
        client,
        organization_id=organization_id,
        owner_token=owner_token,
        invitee_token=admin_token,
        email=admin["email"],
        role="admin",
    )
    _invite_and_accept(
        client,
        organization_id=organization_id,
        owner_token=owner_token,
        invitee_token=member_token,
        email=member["email"],
        role="member",
    )
    _invite_and_accept(
        client,
        organization_id=organization_id,
        owner_token=owner_token,
        invitee_token=second_owner_token,
        email=second_owner["email"],
        role="member",
    )
    return _RoleTestAccount(
        organization_id=organization_id,
        owner_token=owner_token,
        owner_user_id=owner["user_id"],
        admin_token=admin_token,
        admin_user_id=admin["user_id"],
        member_token=member_token,
        member_user_id=member["user_id"],
        second_owner_token=second_owner_token,
        second_owner_user_id=second_owner["user_id"],
    )


def _change_role(
    client: TestClient,
    account: _RoleTestAccount,
    *,
    actor_token: str,
    target_user_id: str,
    role: str,
    expected_role: str,
):
    return client.patch(
        f"/v1/organizations/{account.organization_id}/members/{target_user_id}",
        headers=_headers(actor_token),
        json={"role": role, "expected_role": expected_role},
    )


def test_owner_can_manage_roles_and_demote_self_when_another_owner_remains() -> None:
    with build_test_client() as client:
        account = _seed_role_test_account(client)

        promoted_admin = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.member_user_id,
            role="admin",
            expected_role="member",
        )
        promoted_owner = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.second_owner_user_id,
            role="owner",
            expected_role="member",
        )
        demoted_owner = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.second_owner_user_id,
            role="admin",
            expected_role="owner",
        )
        restored_owner = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.second_owner_user_id,
            role="owner",
            expected_role="admin",
        )
        demoted_admin = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.member_user_id,
            role="member",
            expected_role="admin",
        )
        demoted_self = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.owner_user_id,
            role="admin",
            expected_role="owner",
        )
        owner_organizations = client.get(
            "/v1/organizations",
            headers=_headers(account.owner_token),
        )

    assert promoted_admin.status_code == 200
    assert promoted_owner.status_code == 200
    assert demoted_owner.status_code == 200
    assert restored_owner.status_code == 200
    assert demoted_admin.status_code == 200
    assert demoted_self.status_code == 200
    assert demoted_self.json()["role"] == "admin"
    team = next(
        organization
        for organization in owner_organizations.json()["organizations"]
        if organization["id"] == account.organization_id
    )
    assert team["role"] == "admin"


def test_last_and_personal_owners_cannot_be_demoted() -> None:
    with build_test_client() as client:
        account = _seed_role_test_account(client)
        personal_organization = next(
            organization
            for organization in client.get(
                "/v1/organizations",
                headers=_headers(account.owner_token),
            ).json()["organizations"]
            if organization["is_personal"]
        )

        last_owner = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.owner_user_id,
            role="member",
            expected_role="owner",
        )
        personal_members = client.get(
            f"/v1/organizations/{personal_organization['id']}/members",
            headers=_headers(account.owner_token),
        )
        personal_owner = personal_members.json()["members"][0]
        personal_demotion = client.patch(
            f"/v1/organizations/{personal_organization['id']}/members/{account.owner_user_id}",
            headers=_headers(account.owner_token),
            json={"role": "admin", "expected_role": "owner"},
        )

    expected_conflict_detail = (
        "This role change is no longer allowed. Review the latest roles and try again."
    )
    assert last_owner.status_code == 409
    assert last_owner.json()["detail"] == expected_conflict_detail
    assert personal_members.status_code == 200
    assert personal_owner["is_personal_owner"] is True
    assert personal_demotion.status_code == 409
    assert personal_demotion.json()["detail"] == expected_conflict_detail


def test_admin_can_promote_members_and_demote_only_themselves() -> None:
    with build_test_client() as client:
        account = _seed_role_test_account(client)

        unchanged_self = _change_role(
            client,
            account,
            actor_token=account.admin_token,
            target_user_id=account.admin_user_id,
            role="admin",
            expected_role="admin",
        )
        pending_owner_invitation = client.post(
            f"/v1/organizations/{account.organization_id}/invitations",
            headers=_headers(account.owner_token),
            json={"email": "pending-owner@example.test", "role": "owner"},
        )
        rewritten_owner_invitation = client.post(
            f"/v1/organizations/{account.organization_id}/invitations",
            headers=_headers(account.admin_token),
            json={"email": "pending-owner@example.test", "role": "member"},
        )
        invited_member = client.post(
            f"/v1/organizations/{account.organization_id}/invitations",
            headers=_headers(account.admin_token),
            json={"email": "admin-invited-member@example.test", "role": "member"},
        )
        invited_admin = client.post(
            f"/v1/organizations/{account.organization_id}/invitations",
            headers=_headers(account.admin_token),
            json={"email": "admin-invited-admin@example.test", "role": "admin"},
        )
        invited_owner = client.post(
            f"/v1/organizations/{account.organization_id}/invitations",
            headers=_headers(account.admin_token),
            json={"email": "admin-invited-owner@example.test", "role": "owner"},
        )
        member_attempt = _change_role(
            client,
            account,
            actor_token=account.second_owner_token,
            target_user_id=account.member_user_id,
            role="admin",
            expected_role="member",
        )
        promoted = _change_role(
            client,
            account,
            actor_token=account.admin_token,
            target_user_id=account.member_user_id,
            role="admin",
            expected_role="member",
        )
        other_admin_demotion = _change_role(
            client,
            account,
            actor_token=account.admin_token,
            target_user_id=account.member_user_id,
            role="member",
            expected_role="admin",
        )
        owner_demotion = _change_role(
            client,
            account,
            actor_token=account.admin_token,
            target_user_id=account.owner_user_id,
            role="member",
            expected_role="owner",
        )
        self_demotion = _change_role(
            client,
            account,
            actor_token=account.admin_token,
            target_user_id=account.admin_user_id,
            role="member",
            expected_role="admin",
        )

    assert unchanged_self.status_code == 200
    assert unchanged_self.json()["role"] == "admin"
    assert pending_owner_invitation.status_code == 201
    assert rewritten_owner_invitation.status_code == 403
    assert invited_member.status_code == 201
    assert invited_admin.status_code == 201
    assert invited_owner.status_code == 403
    assert member_attempt.status_code == 403
    assert promoted.status_code == 200
    assert other_admin_demotion.status_code == 403
    assert owner_demotion.status_code == 403
    assert self_demotion.status_code == 200
    assert self_demotion.json()["role"] == "member"


def test_role_updates_reject_stale_roles_and_keep_platform_staff_at_admin_level() -> (
    None
):
    with build_test_client() as client:
        account = _seed_role_test_account(client)
        platform_admin_token = "role.platform-admin.token"
        _bootstrap(
            client,
            token=platform_admin_token,
            subject="sup_role_platform_admin",
            email="avyay@mupt.ai",
        )

        stale_update = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id=account.member_user_id,
            role="admin",
            expected_role="admin",
        )
        staff_no_op = _change_role(
            client,
            account,
            actor_token=platform_admin_token,
            target_user_id=account.member_user_id,
            role="member",
            expected_role="member",
        )
        staff_promotion = _change_role(
            client,
            account,
            actor_token=platform_admin_token,
            target_user_id=account.member_user_id,
            role="admin",
            expected_role="member",
        )
        staff_owner_change = _change_role(
            client,
            account,
            actor_token=platform_admin_token,
            target_user_id=account.owner_user_id,
            role="member",
            expected_role="owner",
        )
        missing_member = _change_role(
            client,
            account,
            actor_token=account.owner_token,
            target_user_id="usr_missing",
            role="member",
            expected_role="admin",
        )

    assert stale_update.status_code == 409
    assert stale_update.json()["detail"] == (
        "This role change is no longer allowed. Review the latest roles and try again."
    )
    assert staff_no_op.status_code == 200
    assert staff_no_op.json()["role"] == "member"
    assert staff_promotion.status_code == 200
    assert staff_owner_change.status_code == 403
    assert staff_owner_change.json()["detail"] == (
        "You don't have permission to change this member's role."
    )
    assert missing_member.status_code == 404
    assert missing_member.json()["detail"] == (
        "This organization or member is no longer available."
    )

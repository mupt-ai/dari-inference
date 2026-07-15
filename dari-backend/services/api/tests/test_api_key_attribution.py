from __future__ import annotations

from agent_host.application import OrganizationInvitationEmail, OrganizationService

from tests.helpers import build_test_client, install_test_supabase_user


class _AcceptingInvitationEmailSender:
    async def send_organization_invitation(
        self,
        invitation: OrganizationInvitationEmail,
    ) -> None:
        pass


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_api_key_attribution_assigns_and_clears_a_teammate() -> None:
    with build_test_client() as client:
        client.app.state.organization_service = OrganizationService(
            invitation_email_sender=_AcceptingInvitationEmailSender(),
        )
        owner_token = install_test_supabase_user(
            client.app,
            token="header.attribution.owner",
            subject="sup_attribution_owner",
            email="attribution-owner@example.test",
            display_name="Attribution Owner",
        )
        teammate_token = install_test_supabase_user(
            client.app,
            token="header.attribution.teammate",
            subject="sup_attribution_teammate",
            email="attributed-teammate@example.test",
            display_name="Attributed Teammate",
        )
        owner = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(owner_token),
        ).json()
        teammate = client.post(
            "/v1/me/bootstrap",
            headers=_auth_headers(teammate_token),
        ).json()
        organization_id = owner["organizations"][0]["id"]

        invitation = client.post(
            f"/v1/organizations/{organization_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": teammate["email"], "role": "member"},
        )
        accepted = client.post(
            f"/v1/organizations/invitations/{invitation.json()['id']}/accept",
            headers=_auth_headers(teammate_token),
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(owner_token),
            json={"label": "Attributed Key"},
        )
        attributed = client.put(
            f"/v1/organizations/{organization_id}/api-keys/{created.json()['id']}/attribution",
            headers=_auth_headers(owner_token),
            json={"user_id": teammate["user_id"]},
        )
        member_attempt = client.put(
            f"/v1/organizations/{organization_id}/api-keys/{created.json()['id']}/attribution",
            headers=_auth_headers(teammate_token),
            json={"user_id": teammate["user_id"]},
        )
        omitted_user_attempt = client.put(
            f"/v1/organizations/{organization_id}/api-keys/{created.json()['id']}/attribution",
            headers=_auth_headers(owner_token),
            json={},
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(owner_token),
        )
        cleared = client.put(
            f"/v1/organizations/{organization_id}/api-keys/{created.json()['id']}/attribution",
            headers=_auth_headers(owner_token),
            json={"user_id": None},
        )

    assert invitation.status_code == 201
    assert accepted.status_code == 200
    assert created.status_code == 201
    assert created.json()["attributed_to_user_id"] == owner["user_id"]
    assert attributed.status_code == 200
    assert attributed.json()["attributed_to_user_id"] == teammate["user_id"]
    assert member_attempt.status_code == 403
    assert omitted_user_attempt.status_code == 422
    assert listed.status_code == 200
    listed_key = next(
        item for item in listed.json()["api_keys"] if item["id"] == created.json()["id"]
    )
    assert listed_key["attributed_to_user_id"] == teammate["user_id"]
    assert cleared.status_code == 200
    assert cleared.json()["attributed_to_user_id"] is None

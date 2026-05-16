from __future__ import annotations

import json

from tests.helpers import (
    build_test_client,
    install_recording_invitation_email_sender,
    install_test_supabase_user,
)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _build_gcs_service_account_key_json() -> str:
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "customer-project",
            "private_key_id": "key-id",
            "private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
            "client_email": "sandbox-mounter@customer-project.iam.gserviceaccount.com",
            "client_id": "1234567890",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


def test_owner_can_create_list_get_and_delete_storage_bindings() -> None:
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
        credential = client.put(
            f"/v1/organizations/{organization_id}/credentials/GCS_SA_JSON",
            headers=_auth_headers(user_token),
            json={"value": _build_gcs_service_account_key_json()},
        )
        assert credential.status_code == 201

        created = client.post(
            f"/v1/organizations/{organization_id}/storage-bindings",
            headers=_auth_headers(user_token),
            json={
                "provider": "gcs",
                "name": "workspace",
                "bucket": "customer-bucket",
                "base_prefix": "customers/acme",
                "service_account_key_credential_name": "GCS_SA_JSON",
            },
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/storage-bindings",
            headers=_auth_headers(user_token),
        )
        fetched = client.get(
            f"/v1/organizations/{organization_id}/storage-bindings/{created.json()['id']}",
            headers=_auth_headers(user_token),
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/storage-bindings/{created.json()['id']}",
            headers=_auth_headers(user_token),
        )

    assert created.status_code == 201
    assert created.json()["provider"] == "gcs"
    assert created.json()["name"] == "workspace"
    assert created.json()["bucket"] == "customer-bucket"
    assert created.json()["base_prefix"] == "customers/acme"
    assert created.json()["service_account_key_credential_name"] == "GCS_SA_JSON"
    assert created.json()["deleted_at"] is None

    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["storage_bindings"]] == [
        created.json()["id"]
    ]

    assert fetched.status_code == 200
    assert fetched.json()["id"] == created.json()["id"]

    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None


def test_non_admin_members_cannot_manage_storage_bindings() -> None:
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
        invitation = client.post(
            f"/v1/organizations/{organization_id}/invitations",
            headers=_auth_headers(owner_token),
            json={"email": "member@example.test", "role": "member"},
        )
        assert invitation.status_code == 201
        credential = client.put(
            f"/v1/organizations/{organization_id}/credentials/GCS_SA_JSON",
            headers=_auth_headers(owner_token),
            json={"value": _build_gcs_service_account_key_json()},
        )
        assert credential.status_code == 201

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

        created = client.post(
            f"/v1/organizations/{organization_id}/storage-bindings",
            headers=_auth_headers(member_token),
            json={
                "provider": "gcs",
                "name": "workspace",
                "bucket": "customer-bucket",
                "base_prefix": "customers/acme",
                "service_account_key_credential_name": "GCS_SA_JSON",
            },
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/storage-bindings",
            headers=_auth_headers(member_token),
        )

    assert created.status_code == 403
    assert listed.status_code == 403


def test_create_storage_binding_rejects_missing_credential_reference() -> None:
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

        created = client.post(
            f"/v1/organizations/{organization_id}/storage-bindings",
            headers=_auth_headers(user_token),
            json={
                "provider": "gcs",
                "name": "workspace",
                "bucket": "customer-bucket",
                "base_prefix": "customers/acme",
                "service_account_key_credential_name": "GCS_SA_JSON",
            },
        )

    assert created.status_code == 400
    assert "Missing credentials for this organization" in created.json()["detail"]

from __future__ import annotations

from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
    ensure_test_manifest_sandbox_credential,
    install_recording_invitation_email_sender,
    install_test_supabase_user,
)

_MANIFEST_SANDBOX = {"secrets": ["E2B_API_KEY"]}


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
            "created_by_user_id": created_by_id.json()["created_by_user_id"],
            "updated_by_user_id": created_by_id.json()["updated_by_user_id"],
            "created_at": created_by_id.json()["created_at"],
            "updated_at": created_by_id.json()["updated_at"],
            "last_used_at": None,
            "deleted_at": None,
        },
        {
            "id": updated.json()["id"],
            "name": "OPENAI_API_KEY",
            "created_by_user_id": updated.json()["created_by_user_id"],
            "updated_by_user_id": updated.json()["updated_by_user_id"],
            "created_at": updated.json()["created_at"],
            "updated_at": updated.json()["updated_at"],
            "last_used_at": None,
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


def test_non_admin_members_cannot_manage_credentials() -> None:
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

        listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(member_token),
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

    assert listed.status_code == 403
    assert created.status_code == 403
    assert stored.status_code == 403
    assert deleted.status_code == 403


def test_publish_rejects_unresolved_flue_runtime_credential() -> None:
    archive_bytes = build_archive_bytes(
        secrets=["OPENAI_API_KEY"],
        sandbox=_MANIFEST_SANDBOX,
    )

    with build_test_client() as client:
        owner_token = install_test_supabase_user(
            client.app,
            token="header.owner.payload",
            subject="sup_owner_123",
            email="owner@example.test",
            display_name="Owner",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(owner_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(owner_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        response = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )

    assert response.status_code == 400
    assert "OPENAI_API_KEY" in response.text

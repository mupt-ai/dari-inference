from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _install_fake_execution_backend_validator(client) -> None:
    async def fake_validate_create_request(organization_id, request):  # noqa: ANN001
        del organization_id
        del request

    client.app.state.execution_backend_service._control_plane.validate_create_request = fake_validate_create_request


def test_owner_can_create_list_get_and_delete_execution_backends() -> None:
    with build_test_client() as client:
        _install_fake_execution_backend_validator(client)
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
            f"/v1/organizations/{organization_id}/execution-backends",
            headers=_auth_headers(user_token),
            json={
                "name": "Primary E2B",
                "provider": "e2b",
                "config": {"api_key_credential_name": "E2B_DEV_API_KEY"},
            },
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/execution-backends",
            headers=_auth_headers(user_token),
        )
        fetched = client.get(
            f"/v1/organizations/{organization_id}/execution-backends/{created.json()['id']}",
            headers=_auth_headers(user_token),
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/execution-backends/{created.json()['id']}",
            headers=_auth_headers(user_token),
        )

    assert created.status_code == 201
    assert created.json()["provider"] == "e2b"
    assert created.json()["status"] == "ready"
    assert created.json()["deleted_at"] is None

    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["execution_backends"]] == [
        created.json()["id"]
    ]

    assert fetched.status_code == 200
    assert fetched.json()["id"] == created.json()["id"]

    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None


def test_non_admin_members_cannot_manage_execution_backends() -> None:
    with build_test_client() as client:
        _install_fake_execution_backend_validator(client)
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

        created = client.post(
            f"/v1/organizations/{organization_id}/execution-backends",
            headers=_auth_headers(member_token),
            json={
                "name": "Primary E2B",
                "provider": "e2b",
                "config": {"api_key_credential_name": "E2B_DEV_API_KEY"},
            },
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/execution-backends",
            headers=_auth_headers(member_token),
        )

    assert created.status_code == 403
    assert listed.status_code == 403


def test_create_execution_backend_rejects_unsupported_provider() -> None:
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
            f"/v1/organizations/{organization_id}/execution-backends",
            headers=_auth_headers(user_token),
            json={
                "name": "Modal Sandbox",
                "provider": "modal",
                "config": {"api_key_credential_name": "MODAL_API_KEY"},
            },
        )

    assert created.status_code == 400
    assert "not supported yet" in created.json()["detail"]


def test_create_execution_backend_rejects_inline_api_key_config() -> None:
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
            f"/v1/organizations/{organization_id}/execution-backends",
            headers=_auth_headers(user_token),
            json={
                "name": "Primary E2B",
                "provider": "e2b",
                "config": {"api_key": "e2b_api_123"},
            },
        )

    assert created.status_code == 400
    assert created.json()["detail"] == (
        "Execution backend config contains unsupported fields: 'api_key'."
    )


def test_create_execution_backend_rejects_missing_credential_reference() -> None:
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
            f"/v1/organizations/{organization_id}/execution-backends",
            headers=_auth_headers(user_token),
            json={
                "name": "Primary E2B",
                "provider": "e2b",
                "config": {"api_key_credential_name": "E2B_DEV_API_KEY"},
            },
        )

    assert created.status_code == 400
    assert "Missing credentials for this organization" in created.json()["detail"]

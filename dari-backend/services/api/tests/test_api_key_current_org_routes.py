from __future__ import annotations

import json

from tests.helpers import build_test_client, install_recording_invitation_email_sender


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


def test_organization_route_missing_auth_errors_match_route_auth_mode() -> None:
    with build_test_client() as client:
        current = client.get("/v1/organizations/current/credentials")
        explicit = client.get("/v1/organizations/org_missing/credentials")
        explicit_with_key = client.get(
            "/v1/organizations/org_missing/credentials",
            headers=_auth_headers("platform-management-key"),
        )

    assert current.status_code == 401
    assert current.json()["detail"] == "Missing or invalid API key"
    assert explicit.status_code == 401
    assert explicit.json()["detail"] == "Missing or invalid user session"
    assert explicit_with_key.status_code == 401
    assert explicit_with_key.json()["detail"] == "Missing or invalid user session"


def test_current_org_routes_accept_platform_api_key() -> None:
    headers = _auth_headers("platform-management-key")
    with build_test_client() as client:
        install_recording_invitation_email_sender(client.app)

        members = client.get("/v1/organizations/current/members", headers=headers)
        invitation = client.post(
            "/v1/organizations/current/invitations",
            headers=headers,
            json={"email": "teammate@example.test", "role": "member"},
        )

        issued_key = client.post(
            "/v1/organizations/current/api-keys",
            headers=headers,
            json={"label": "ci", "key_type": "management"},
        )
        assert issued_key.status_code == 201
        legacy_scopes_key = client.post(
            "/v1/organizations/current/api-keys",
            headers=headers,
            json={"label": "legacy router", "scopes": ["routing"]},
        )
        api_keys = client.get("/v1/organizations/current/api-keys", headers=headers)
        revoked_key = client.delete(
            f"/v1/organizations/current/api-keys/{issued_key.json()['id']}",
            headers=headers,
        )

        credential = client.put(
            "/v1/organizations/current/credentials/GCS_STORAGE_TEAM_KEY",
            headers=headers,
            json={"value": _build_gcs_service_account_key_json()},
        )
        credentials = client.get(
            "/v1/organizations/current/credentials", headers=headers
        )

        eval_card = client.post(
            "/v1/organizations/current/evals",
            headers=headers,
            json={
                "name": "CLI Benchmark",
                "scores": [{"model_id": "openai/gpt-4.1-mini", "score": 77}],
            },
        )
        assert eval_card.status_code == 201
        evals = client.get("/v1/organizations/current/evals", headers=headers)
        fetched_eval = client.get(
            f"/v1/organizations/current/evals/{eval_card.json()['id']}", headers=headers
        )

        storage_binding = client.post(
            "/v1/organizations/current/storage-bindings",
            headers=headers,
            json={
                "provider": "gcs",
                "name": "team",
                "bucket": "customer-bucket",
                "base_prefix": "dari",
                "service_account_key_credential_name": "GCS_STORAGE_TEAM_KEY",
            },
        )
        assert storage_binding.status_code == 201
        storage_bindings = client.get(
            "/v1/organizations/current/storage-bindings", headers=headers
        )
        fetched_storage_binding = client.get(
            f"/v1/organizations/current/storage-bindings/{storage_binding.json()['id']}",
            headers=headers,
        )
        deleted_storage_binding = client.delete(
            f"/v1/organizations/current/storage-bindings/{storage_binding.json()['id']}",
            headers=headers,
        )
        deleted_credential = client.delete(
            "/v1/organizations/current/credentials/GCS_STORAGE_TEAM_KEY",
            headers=headers,
        )

    assert members.status_code == 200
    assert members.json()["members"][0]["role"] == "owner"
    assert invitation.status_code == 201
    assert invitation.json()["email"] == "teammate@example.test"

    assert legacy_scopes_key.status_code == 422
    assert api_keys.status_code == 200
    assert any(
        item["id"] == issued_key.json()["id"] for item in api_keys.json()["api_keys"]
    )
    assert revoked_key.status_code == 200
    assert revoked_key.json()["revoked_at"] is not None

    assert credential.status_code == 201
    assert credentials.status_code == 200
    assert credentials.json()["credentials"][0]["name"] == "GCS_STORAGE_TEAM_KEY"

    assert evals.status_code == 200
    assert any(item["id"] == eval_card.json()["id"] for item in evals.json()["evals"])
    assert fetched_eval.status_code == 200
    assert fetched_eval.json()["scores"][0]["model_id"] == "openai/gpt-4.1-mini"

    assert storage_bindings.status_code == 200
    assert storage_bindings.json()["storage_bindings"][0]["name"] == "team"
    assert fetched_storage_binding.status_code == 200
    assert fetched_storage_binding.json()["bucket"] == "customer-bucket"
    assert deleted_storage_binding.status_code == 200
    assert deleted_storage_binding.json()["deleted_at"] is not None
    assert deleted_credential.status_code == 200
    assert deleted_credential.json()["deleted_at"] is not None

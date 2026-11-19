"""Tests for the internal routes behind the routing service's Activity."""

from __future__ import annotations

import asyncio

from tests.helpers import build_test_client, install_test_supabase_user

INTERNAL_HEADERS = {"X-Dari-Internal-Token": "test-routing-internal-token"}


def _signed_in_org(client, *, name: str) -> tuple[str, str]:
    token = install_test_supabase_user(
        client.app,
        token=f"header.activity.{name}",
        subject=f"sup_activity_{name}",
        email=f"activity-{name}@example.test",
        display_name=name,
    )
    bootstrapped = client.post(
        "/v1/me/bootstrap", headers={"Authorization": f"Bearer {token}"}
    )
    return token, bootstrapped.json()["organizations"][0]["id"]


def test_activity_caller_is_an_admin_of_the_organization() -> None:
    with build_test_client() as client:
        token, organization_id = _signed_in_org(client, name="owner")
        outsider_token, _ = _signed_in_org(client, name="outsider")

        def caller(organization_ref: str, caller_token: str):  # noqa: ANN202
            return client.post(
                "/internal/routing/activity/caller",
                headers=INTERNAL_HEADERS,
                json={"organization_ref": organization_ref, "token": caller_token},
            )

        admitted = caller(organization_id, token)
        anonymous = caller(organization_id, "")
        outsider = caller(organization_id, outsider_token)
        missing = caller("org_missing", token)
        without_internal_token = client.post(
            "/internal/routing/activity/caller",
            json={"organization_ref": organization_id, "token": token},
        )

    assert admitted.status_code == 200
    assert admitted.json() == {"organization_id": organization_id}
    assert anonymous.status_code == 401
    assert anonymous.json()["detail"] == "Missing or invalid user session"
    assert outsider.status_code == 403
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Unknown organization 'org_missing'."
    assert without_internal_token.status_code == 401


def test_activity_blob_read_serves_stored_bytes() -> None:
    with build_test_client() as client:
        asyncio.run(
            client.app.state.object_store.write_object(
                bucket="test-routing-logs",
                object_key="routing/org_a/rreq_a/client_request.json",
                content_type="application/json",
                payload=b'{"messages":[]}',
            )
        )

        def read(object_key: str):  # noqa: ANN202
            return client.post(
                "/internal/routing/activity/blobs/read",
                headers=INTERNAL_HEADERS,
                json={"bucket": "test-routing-logs", "object_key": object_key},
            )

        stored = read("routing/org_a/rreq_a/client_request.json")
        missing = read("routing/org_a/rreq_a/client_response.json")

    assert stored.status_code == 200
    assert stored.content == b'{"messages":[]}'
    assert missing.status_code == 404

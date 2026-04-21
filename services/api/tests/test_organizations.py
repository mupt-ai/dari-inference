from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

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
    identifies: list[dict[str, Any]] = field(default_factory=list)
    group_identifies: list[dict[str, Any]] = field(default_factory=list)

    def capture(self, **kwargs: Any) -> None:
        self.captures.append(kwargs)

    def identify(self, **kwargs: Any) -> None:
        self.identifies.append(kwargs)

    def group_identify(self, **kwargs: Any) -> None:
        self.group_identifies.append(kwargs)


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
        and call.get("groups") == {"organization": org_id}
        for call in recorder.identifies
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

            recorder.identifies.clear()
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
        for call in recorder.identifies
    ), recorder.identifies
    assert any(
        call["group_type"] == "organization"
        and call["group_key"] == organization_id
        and call["properties"].get("name")
        and call["properties"].get("slug")
        for call in recorder.group_identifies
    ), recorder.group_identifies

    user_identifies_for_this_user = [
        call for call in recorder.identifies if call["distinct_id"] == user_id
    ]
    org_identifies_for_this_org = [
        call
        for call in recorder.group_identifies
        if call["group_key"] == organization_id
    ]
    assert len(user_identifies_for_this_user) == 1, user_identifies_for_this_user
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


def test_bootstrap_accepts_pending_email_invitation() -> None:
    with build_test_client() as client:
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
        teammate_orgs = client.get(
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
    assert teammate_orgs.status_code == 200
    assert teammate_orgs.json()["organizations"] == [
        {
            "id": organization_id,
            "name": teammate_bootstrap.json()["organizations"][0]["name"],
            "slug": teammate_bootstrap.json()["organizations"][0]["slug"],
            "role": "admin",
            "created_at": teammate_bootstrap.json()["organizations"][0]["created_at"],
        }
    ]

    assert members.status_code == 200
    assert {member["email"] for member in members.json()["members"]} == {
        "owner@example.test",
        "teammate@example.test",
    }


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


def test_reinviting_pending_member_updates_role() -> None:
    with build_test_client() as client:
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

from __future__ import annotations

import asyncio

from tests.helpers import (
    build_archive_bytes,
    build_manifest_payload,
    build_test_client,
    create_ready_source_snapshot,
    ensure_test_execution_backend,
    install_test_supabase_user,
)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _send_user_message_event_and_get_message(
    client,
    *,
    session_id: str,
    api_key: str,
    text: str = "hello",
):
    accepted = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=_auth_headers(api_key),
        json={
            "events": [
                {
                    "type": "user.message",
                    "content": [{"type": "text", "text": text}],
                }
            ]
        },
    )
    assert accepted.status_code == 202
    message_id = accepted.json()["events"][0]["message_id"]
    message = client.get(
        f"/v1/sessions/{session_id}/messages/{message_id}",
        headers=_auth_headers(api_key),
    )
    return accepted, message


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
            "id": updated.json()["id"],
            "name": "OPENAI_API_KEY",
            "created_by_user_id": updated.json()["created_by_user_id"],
            "updated_by_user_id": updated.json()["updated_by_user_id"],
            "created_at": updated.json()["created_at"],
            "updated_at": updated.json()["updated_at"],
            "last_used_at": None,
            "deleted_at": None,
        }
    ]

    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert "value" not in deleted.json()


def test_non_admin_members_cannot_manage_credentials() -> None:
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

        listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(member_token),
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
    assert stored.status_code == 403
    assert deleted.status_code == 403


def test_sync_message_fails_when_manifest_declares_missing_credential() -> None:
    archive_bytes = build_archive_bytes(
        secrets=["OPENAI_API_KEY"],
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
        execution_backend_id = ensure_test_execution_backend(
            client.app,
            api_key=managed_key,
        )
        agent = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(
                    secrets=["OPENAI_API_KEY"],
                ),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        ).json()
        session = client.post(
            f"/v1/agents/{agent['id']}/sessions",
            headers=_auth_headers(managed_key),
        ).json()

        accepted, message = _send_user_message_event_and_get_message(
            client,
            session_id=session["id"],
            api_key=managed_key,
        )

    assert accepted.status_code == 202
    assert message.status_code == 200
    payload = message.json()
    assert payload["status"] == "failed"
    assert payload["output"] == {
        "error": {
            "message": "Missing credentials for this organization: OPENAI_API_KEY"
        }
    }


def test_sync_message_uses_stored_credentials_and_updates_last_used_at() -> None:
    archive_bytes = build_archive_bytes(
        secrets=["OPENAI_API_KEY"],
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
        owner_user_id = bootstrap.json()["user_id"]
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(owner_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        stored = client.put(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(owner_token),
            json={"value": "sk-live"},
        )
        assert stored.status_code == 201

        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        execution_backend_id = ensure_test_execution_backend(
            client.app,
            api_key=managed_key,
        )
        agent = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(
                    secrets=["OPENAI_API_KEY"],
                ),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        ).json()
        session = client.post(
            f"/v1/agents/{agent['id']}/sessions",
            headers=_auth_headers(managed_key),
        ).json()
        accepted, message = _send_user_message_event_and_get_message(
            client,
            session_id=session["id"],
            api_key=managed_key,
        )

        async def fetch_last_used_at() -> str | None:
            async with client.app.state.db_session_factory() as db_session:
                credentials = await client.app.state.organization_credential_service.list_credentials(
                    db_session,
                    organization_id,
                    user_id=owner_user_id,
                )
                openai_credential = next(
                    item for item in credentials if item.name == "OPENAI_API_KEY"
                )
                return (
                    openai_credential.last_used_at.isoformat()
                    if openai_credential.last_used_at
                    else None
                )

        last_used_at = asyncio.run(fetch_last_used_at())

    assert accepted.status_code == 202
    assert message.status_code == 200
    assert message.json()["status"] == "completed"
    assert last_used_at is not None


def test_sync_message_fails_when_manifest_declares_missing_llm_credential() -> None:
    llm = {
        "model": "gpt-4.1-mini",
        "base_url": "https://openai-compatible.example/v1",
        "api_key_secret": "COMPAT_API_KEY",
    }
    archive_bytes = build_archive_bytes(llm=llm)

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
        execution_backend_id = ensure_test_execution_backend(
            client.app,
            api_key=managed_key,
        )
        agent = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(llm=llm),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        ).json()
        session = client.post(
            f"/v1/agents/{agent['id']}/sessions",
            headers=_auth_headers(managed_key),
        ).json()

        accepted, message = _send_user_message_event_and_get_message(
            client,
            session_id=session["id"],
            api_key=managed_key,
        )

    assert accepted.status_code == 202
    assert message.status_code == 200
    assert message.json()["status"] == "failed"
    assert message.json()["output"] == {
        "error": {
            "message": "Missing credentials for this organization: COMPAT_API_KEY"
        }
    }


def test_sync_message_uses_stored_llm_credential_reference() -> None:
    llm = {
        "model": "gpt-4.1-mini",
        "base_url": "https://openai-compatible.example/v1",
        "api_key_secret": "COMPAT_API_KEY",
    }
    archive_bytes = build_archive_bytes(llm=llm)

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
        owner_user_id = bootstrap.json()["user_id"]
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(owner_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        stored = client.put(
            f"/v1/organizations/{organization_id}/credentials/COMPAT_API_KEY",
            headers=_auth_headers(owner_token),
            json={"value": "sk-live"},
        )
        assert stored.status_code == 201

        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        execution_backend_id = ensure_test_execution_backend(
            client.app,
            api_key=managed_key,
        )
        agent = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "manifest": build_manifest_payload(llm=llm),
                "source_snapshot_id": source_snapshot_id,
                "execution_backend_id": execution_backend_id,
            },
        ).json()
        session = client.post(
            f"/v1/agents/{agent['id']}/sessions",
            headers=_auth_headers(managed_key),
        ).json()
        accepted, message = _send_user_message_event_and_get_message(
            client,
            session_id=session["id"],
            api_key=managed_key,
        )

        async def fetch_last_used_at() -> str | None:
            async with client.app.state.db_session_factory() as db_session:
                credentials = await client.app.state.organization_credential_service.list_credentials(
                    db_session,
                    organization_id,
                    user_id=owner_user_id,
                )
                return (
                    credentials[0].last_used_at.isoformat()
                    if credentials[0].last_used_at
                    else None
                )

        last_used_at = asyncio.run(fetch_last_used_at())

    assert accepted.status_code == 202
    assert message.status_code == 200
    assert message.json()["status"] == "completed"
    assert last_used_at is not None

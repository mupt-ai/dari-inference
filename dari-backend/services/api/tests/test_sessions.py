from __future__ import annotations

import asyncio
import json

from sqlalchemy import select

from agent_host.contracts import SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME
from agent_host.db import Session as SessionRecord
from agent_host.db import SessionSecret
from agent_host.execution import (
    InsecureTestCredentialCipher,
    ManagedCredentialResolver,
    ManagedKeyConfig,
    OrganizationCredentialResolver,
    SessionRuntimeEnvironmentResolver,
)

from tests.helpers import (
    build_archive_bytes,
    build_test_client,
    create_ready_source_snapshot,
    ensure_test_manifest_sandbox_credential,
    ensure_test_organization_credential,
    install_test_supabase_user,
)

_MANIFEST_SANDBOX = {"provider": "e2b", "provider_api_key_secret": "E2B_API_KEY"}


def test_get_session_returns_the_stored_session_record() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        session_created = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert session_created.status_code == 201
        session_payload = session_created.json()

        response = client.get(
            f"/v1/sessions/{session_payload['id']}",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 200
    assert response.json() == session_payload


def test_create_session_uses_manifest_default_and_accepts_internet_override() -> None:
    archive_bytes = build_archive_bytes(
        sandbox={
            "provider": "e2b",
            "provider_api_key_secret": "E2B_API_KEY",
            "internet_access": True,
        }
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]

        default_session = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        override_session = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"internet_access": False},
        )

    assert default_session.status_code == 201
    assert default_session.json()["internet_access"] is True
    assert override_session.status_code == 201
    assert override_session.json()["internet_access"] is False


def test_create_session_persists_created_by_user_id() -> None:
    """Sessions created via a managed CLI key are attributed to the CLI user."""
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.payload",
            subject="sup_owner_456",
            email="owner@example.test",
            display_name="Owner",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        user_id = bootstrap.json()["user_id"]
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers=_auth_headers(managed_key),
        )
        assert session_created.status_code == 201
        session_id = session_created.json()["id"]

        async def _load_session() -> SessionRecord | None:
            async with client.app.state.db_session_factory() as db_session:
                return await db_session.get(SessionRecord, session_id)

        session_row = asyncio.run(_load_session())

    assert session_row is not None
    assert session_row.created_by_user_id == user_id
    assert session_row.organization_id == organization_id


def test_get_session_returns_403_for_non_owner() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app, api_key="owner-key")
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key="owner-key",
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer owner-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        created_payload = created.json()

        session_created = client.post(
            f"/v1/agents/{created_payload['id']}/sessions",
            headers={"Authorization": "Bearer owner-key"},
        )
        assert session_created.status_code == 201
        session_payload = session_created.json()

        response = client.get(
            f"/v1/sessions/{session_payload['id']}",
            headers={"Authorization": "Bearer other-key"},
        )

    assert response.status_code == 403


def test_get_session_returns_404_for_unknown_session() -> None:
    with build_test_client() as client:
        response = client.get(
            "/v1/sessions/sess_missing",
            headers={"Authorization": "Bearer test-api-key"},
        )

    assert response.status_code == 404


def test_list_organization_agent_sessions_returns_message_counts() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.sessions",
            subject="sup_owner_sessions",
            email="sessions-owner@example.test",
            display_name="Sessions Owner",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        first_session = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers=_auth_headers(managed_key),
        ).json()
        second_session = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers=_auth_headers(managed_key),
        ).json()

        for prompt in ("Summarize this ticket.", "Draft the response."):
            sent = client.post(
                f"/v1/sessions/{first_session['id']}/events",
                headers=_auth_headers(managed_key),
                json={
                    "type": "user.message",
                    "content": [{"type": "text", "text": prompt}],
                },
            )
            assert sent.status_code == 202

        response = client.get(
            f"/v1/organizations/{organization_id}/agents/{agent_id}/sessions",
            headers=_auth_headers(user_token),
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["agent"]["id"] == agent_id
    sessions_by_id = {session["id"]: session for session in payload["sessions"]}
    assert {
        session_id: session["message_count"]
        for session_id, session in sessions_by_id.items()
    } == {
        first_session["id"]: 2,
        second_session["id"]: 0,
    }
    assert sessions_by_id[first_session["id"]]["created_at"] is not None
    assert sessions_by_id[first_session["id"]]["last_message_created_at"] is not None
    assert sessions_by_id[second_session["id"]]["created_at"] is not None
    assert sessions_by_id[second_session["id"]]["last_message_created_at"] is None


def test_get_organization_agent_session_detail_returns_prompt_and_events() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.session-detail",
            subject="sup_owner_session_detail",
            email="session-detail-owner@example.test",
            display_name="Session Detail Owner",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        session_created = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers=_auth_headers(managed_key),
        ).json()

        sent = client.post(
            f"/v1/sessions/{session_created['id']}/events",
            headers=_auth_headers(managed_key),
            json={
                "type": "user.message",
                "content": [{"type": "text", "text": "Hello detail view."}],
            },
        )
        assert sent.status_code == 202

        response = client.get(
            f"/v1/organizations/{organization_id}/agents/{agent_id}/sessions/{session_created['id']}",
            headers=_auth_headers(user_token),
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["agent"]["id"] == agent_id
    assert payload["session"]["id"] == session_created["id"]
    assert payload["system_prompt"] == "You are a managed API test bundle.\n"
    items = payload["timeline"]["items"]
    user_item = next(item for item in items if item["type"] == "user_message")
    assert user_item["content"] == [{"type": "text", "text": "Hello detail view."}]
    assistant_items = [item for item in items if item["type"] == "assistant_message"]
    if assistant_items:
        assert assistant_items[0]["message_id"] == user_item["message_id"]
        assert assistant_items[0]["status"] in {"queued", "running", "completed"}


def test_stream_organization_agent_session_events_uses_user_auth() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.owner.session-stream",
            subject="sup_owner_session_stream",
            email="session-stream-owner@example.test",
            display_name="Session Stream Owner",
        )
        bootstrap = client.post("/v1/me/bootstrap", headers=_auth_headers(user_token))
        organization_id = bootstrap.json()["organizations"][0]["id"]
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        session_created = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers=_auth_headers(managed_key),
        ).json()

        sent = client.post(
            f"/v1/sessions/{session_created['id']}/events",
            headers=_auth_headers(managed_key),
            json={
                "type": "user.message",
                "content": [{"type": "text", "text": "Hello stream view."}],
            },
        )
        assert sent.status_code == 202

        response = client.get(
            f"/v1/organizations/{organization_id}/agents/{agent_id}/sessions/{session_created['id']}/stream?replay_once=true",
            headers={
                **_auth_headers(user_token),
                "Accept": "text/event-stream",
            },
        )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse_events(response.text)
    assert events[0][1] == "user.message"
    event_data = events[0][2]["data"]
    assert isinstance(event_data, dict)
    assert event_data["content"] == [{"type": "text", "text": "Hello stream view."}]
    assert event_data["message_id"] == events[0][2]["message_id"]
    assert "assistant.message_completed" in [event_type for _, event_type, _ in events]


def test_get_session_transcript_returns_timeline_for_api_key() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app, api_key="owner-key")
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key="owner-key",
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers("owner-key"),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        agent_id = created.json()["id"]
        session_created = client.post(
            f"/v1/agents/{agent_id}/sessions",
            headers=_auth_headers("owner-key"),
        ).json()

        sent = client.post(
            f"/v1/sessions/{session_created['id']}/events",
            headers=_auth_headers("owner-key"),
            json={
                "type": "user.message",
                "content": [{"type": "text", "text": "Hello public transcript."}],
            },
        )
        assert sent.status_code == 202

        response = client.get(
            f"/v1/sessions/{session_created['id']}/transcript",
            headers=_auth_headers("owner-key"),
        )
        forbidden = client.get(
            f"/v1/sessions/{session_created['id']}/transcript",
            headers=_auth_headers("other-key"),
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["agent"]["id"] == agent_id
    assert payload["session"]["id"] == session_created["id"]
    assert "system_prompt" not in payload
    items = payload["timeline"]["items"]
    user_item = next(item for item in items if item["type"] == "user_message")
    assert user_item["content"] == [
        {"type": "text", "text": "Hello public transcript."}
    ]
    assert forbidden.status_code == 403


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _parse_sse_events(body: str) -> list[tuple[str, str, dict[str, object]]]:
    events: list[tuple[str, str, dict[str, object]]] = []
    for chunk in body.strip().split("\n\n"):
        if not chunk.strip():
            continue
        event_id = ""
        event_type = ""
        data: dict[str, object] = {}
        for line in chunk.splitlines():
            if line.startswith("id: "):
                event_id = line.removeprefix("id: ")
            elif line.startswith("event: "):
                event_type = line.removeprefix("event: ")
            elif line.startswith("data: "):
                data = json.loads(line.removeprefix("data: "))
        events.append((event_id, event_type, data))
    return events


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


def test_create_session_accepts_runtime_secrets_without_echoing_values() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"secrets": {"EXTERNAL_API_TOKEN": "token-123"}},
        )
        assert session_created.status_code == 201
        session_id = session_created.json()["id"]

        async def _load_secret() -> SessionSecret | None:
            async with client.app.state.db_session_factory() as db_session:
                rows = await db_session.execute(
                    select(SessionSecret).where(SessionSecret.session_id == session_id)
                )
                return rows.scalar_one_or_none()

        stored_secret = asyncio.run(_load_secret())

    assert "secrets" not in session_created.json()
    assert stored_secret is not None
    assert stored_secret.name == "EXTERNAL_API_TOKEN"
    assert stored_secret.ciphertext != "token-123"


def test_runtime_environment_includes_session_secrets() -> None:
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        env={"APP_ENV": "test"},
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"secrets": {"EXTERNAL_API_TOKEN": "token-123"}},
        )
        assert session_created.status_code == 201
        cipher = InsecureTestCredentialCipher()
        credential_resolver = OrganizationCredentialResolver(
            client.app.state.db_session_factory,
            cipher=cipher,
        )
        runtime_resolver = SessionRuntimeEnvironmentResolver(
            client.app.state.db_session_factory,
            credential_resolver=credential_resolver,
            credential_cipher=cipher,
        )

        environment = asyncio.run(
            runtime_resolver.build_sandbox_environment(session_created.json()["id"])
        )

    assert environment["APP_ENV"] == "test"
    assert environment["EXTERNAL_API_TOKEN"] == "token-123"


def test_runtime_environment_excludes_session_llm_secret_by_default() -> None:
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        env={"APP_ENV": "test"},
        llm={
            "provider": "baseten",
            "model": "deepseek-ai/DeepSeek-V4-Pro",
            "api_key_secret": "BASETEN_API_KEY",
        },
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        ensure_test_organization_credential(
            client.app,
            name="BASETEN_API_KEY",
            value="org-llm-key",
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "secrets": {
                    "EXTERNAL_API_TOKEN": "token-123",
                    "BASETEN_API_KEY": "runtime-llm-key",
                }
            },
        )
        assert session_created.status_code == 201
        cipher = InsecureTestCredentialCipher()
        credential_resolver = OrganizationCredentialResolver(
            client.app.state.db_session_factory,
            cipher=cipher,
        )
        runtime_resolver = SessionRuntimeEnvironmentResolver(
            client.app.state.db_session_factory,
            credential_resolver=credential_resolver,
            credential_cipher=cipher,
        )

        session_id = session_created.json()["id"]
        environment = asyncio.run(
            runtime_resolver.build_sandbox_environment(session_id)
        )
        llm_api_key = asyncio.run(runtime_resolver.resolve_llm_api_key(session_id))

    assert environment["APP_ENV"] == "test"
    assert environment["EXTERNAL_API_TOKEN"] == "token-123"
    assert "BASETEN_API_KEY" not in environment
    assert llm_api_key == "runtime-llm-key"


def test_runtime_environment_never_exports_declared_llm_secret() -> None:
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        secrets=["BASETEN_API_KEY"],
        llm={
            "provider": "baseten",
            "model": "deepseek-ai/DeepSeek-V4-Pro",
            "api_key_secret": "BASETEN_API_KEY",
        },
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        ensure_test_organization_credential(
            client.app,
            name="BASETEN_API_KEY",
            value="org-llm-key",
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"secrets": {"BASETEN_API_KEY": "runtime-llm-key"}},
        )
        assert session_created.status_code == 201
        cipher = InsecureTestCredentialCipher()
        credential_resolver = OrganizationCredentialResolver(
            client.app.state.db_session_factory,
            cipher=cipher,
        )
        runtime_resolver = SessionRuntimeEnvironmentResolver(
            client.app.state.db_session_factory,
            credential_resolver=credential_resolver,
            credential_cipher=cipher,
        )

        session_id = session_created.json()["id"]
        environment = asyncio.run(
            runtime_resolver.build_sandbox_environment(session_id)
        )
        llm_api_key = asyncio.run(runtime_resolver.resolve_llm_api_key(session_id))

    assert "BASETEN_API_KEY" not in environment
    assert llm_api_key == "runtime-llm-key"


def test_runtime_environment_excludes_org_llm_secret_when_sandbox_declares_it() -> None:
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        secrets=["BASETEN_API_KEY"],
        llm={
            "provider": "baseten",
            "model": "deepseek-ai/DeepSeek-V4-Pro",
            "api_key_secret": "BASETEN_API_KEY",
        },
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        ensure_test_organization_credential(
            client.app,
            name="BASETEN_API_KEY",
            value="org-llm-key",
        )
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        assert session_created.status_code == 201
        cipher = InsecureTestCredentialCipher()
        credential_resolver = OrganizationCredentialResolver(
            client.app.state.db_session_factory,
            cipher=cipher,
        )
        runtime_resolver = SessionRuntimeEnvironmentResolver(
            client.app.state.db_session_factory,
            credential_resolver=credential_resolver,
            credential_cipher=cipher,
        )

        session_id = session_created.json()["id"]
        environment = asyncio.run(
            runtime_resolver.build_sandbox_environment(session_id)
        )
        llm_api_key = asyncio.run(runtime_resolver.resolve_llm_api_key(session_id))

    assert "BASETEN_API_KEY" not in environment
    assert llm_api_key == "org-llm-key"


def test_runtime_environment_uses_runtime_llm_api_key_override() -> None:
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        env={"APP_ENV": "test"},
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"llm_api_key": "runtime-forced-llm-key"},
        )
        assert session_created.status_code == 201
        cipher = InsecureTestCredentialCipher()
        credential_resolver = OrganizationCredentialResolver(
            client.app.state.db_session_factory,
            cipher=cipher,
        )
        runtime_resolver = SessionRuntimeEnvironmentResolver(
            client.app.state.db_session_factory,
            credential_resolver=credential_resolver,
            credential_cipher=cipher,
        )

        session_id = session_created.json()["id"]
        environment = asyncio.run(
            runtime_resolver.build_sandbox_environment(session_id)
        )
        llm_credential = asyncio.run(
            runtime_resolver.resolve_llm_credential(session_id)
        )

    assert "llm_api_key" not in session_created.json()
    assert environment["APP_ENV"] == "test"
    assert SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME not in environment
    assert llm_credential.value == "runtime-forced-llm-key"
    assert llm_credential.managed is False


def test_create_session_selects_manifest_llm_option() -> None:
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        llm={
            "default": "fast",
            "options": {
                "fast": {"provider": "baseten", "model": "deepseek-ai/DeepSeek-V4-Pro"},
                "claude": {"provider": "anthropic", "model": "claude-sonnet-4-5"},
            },
        },
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"llm_id": "claude"},
        )
        assert session_created.status_code == 201
        cipher = InsecureTestCredentialCipher()
        organization_resolver = OrganizationCredentialResolver(
            client.app.state.db_session_factory,
            cipher=cipher,
        )
        credential_resolver = ManagedCredentialResolver(
            organization_resolver,
            ManagedKeyConfig(anthropic_api_key="test-managed-anthropic-key"),
        )
        runtime_resolver = SessionRuntimeEnvironmentResolver(
            client.app.state.db_session_factory,
            credential_resolver=credential_resolver,
            credential_cipher=cipher,
        )

        llm_credential = asyncio.run(
            runtime_resolver.resolve_llm_credential(session_created.json()["id"])
        )

    assert session_created.json()["llm_id"] == "claude"
    assert llm_credential.name == "ANTHROPIC_API_KEY"
    assert llm_credential.value == "test-managed-anthropic-key"
    assert llm_credential.managed is True


def test_create_session_rejects_unknown_llm_option() -> None:
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        llm={
            "default": "fast",
            "options": {
                "fast": {"provider": "baseten", "model": "deepseek-ai/DeepSeek-V4-Pro"},
            },
        },
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"llm_id": "missing"},
        )

    assert session_created.status_code == 400
    assert "Unknown llm_id" in session_created.json()["detail"]


def test_create_session_requires_runtime_key_for_custom_llm_endpoint_without_secret() -> (
    None
):
    archive_bytes = build_archive_bytes(
        sandbox=_MANIFEST_SANDBOX,
        llm={
            "default": "compatible",
            "options": {
                "compatible": {
                    "model": "custom-model",
                    "base_url": "https://llm.example.com/v1",
                },
            },
        },
    )

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201
        missing_key = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
        )
        with_key = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"llm_api_key": "runtime-compatible-key"},
        )

    assert missing_key.status_code == 400
    assert "requires llm_api_key" in missing_key.json()["detail"]
    assert with_key.status_code == 201
    assert with_key.json()["llm_id"] == "compatible"


def test_create_session_rejects_runtime_secret_reserved_for_llm_override() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "secrets": {SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME: "runtime-llm-key"}
            },
        )

    assert session_created.status_code == 422
    assert "reserved" in session_created.text


def test_create_session_rejects_invalid_runtime_secret_name() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

    with build_test_client() as client:
        ensure_test_manifest_sandbox_credential(client.app)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
        )
        created = client.post(
            "/v1/agents",
            headers={"Authorization": "Bearer test-api-key"},
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers={"Authorization": "Bearer test-api-key"},
            json={"secrets": {"not-valid": "token-123"}},
        )

    assert session_created.status_code == 422
    assert "Session secret names" in session_created.text


def test_create_session_accepts_storage_binding_id() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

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
        binding = client.post(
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
        assert binding.status_code == 201
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers=_auth_headers(managed_key),
            json={"storage_binding_id": binding.json()["id"]},
        )
        fetched = client.get(
            f"/v1/sessions/{session_created.json()['id']}",
            headers=_auth_headers(managed_key),
        )

    assert session_created.status_code == 201
    assert session_created.json()["storage_binding_id"] == binding.json()["id"]
    assert fetched.status_code == 200
    assert fetched.json()["storage_binding_id"] == binding.json()["id"]


def test_create_session_uses_manifest_storage_binding_name_by_default() -> None:
    archive_bytes = build_archive_bytes(
        sandbox={
            **_MANIFEST_SANDBOX,
            "storage_binding": "workspace",
        }
    )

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
        binding = client.post(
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
        assert binding.status_code == 201
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers=_auth_headers(managed_key),
        )

    assert session_created.status_code == 201
    assert session_created.json()["storage_binding_id"] == binding.json()["id"]


def test_create_session_rejects_storage_binding_with_invalidated_credential() -> None:
    archive_bytes = build_archive_bytes(sandbox=_MANIFEST_SANDBOX)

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
        binding = client.post(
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
        assert binding.status_code == 201
        invalidated = client.put(
            f"/v1/organizations/{organization_id}/credentials/GCS_SA_JSON",
            headers=_auth_headers(user_token),
            json={"value": "not-json"},
        )
        assert invalidated.status_code == 200
        managed_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_auth_headers(user_token),
            json={"device_name": "test-machine"},
        ).json()["api_key"]

        ensure_test_manifest_sandbox_credential(client.app, api_key=managed_key)
        source_snapshot_id = create_ready_source_snapshot(
            client=client,
            archive_bytes=archive_bytes,
            api_key=managed_key,
        )
        created = client.post(
            "/v1/agents",
            headers=_auth_headers(managed_key),
            json={
                "name": "support-agent",
                "source_snapshot_id": source_snapshot_id,
            },
        )
        assert created.status_code == 201

        session_created = client.post(
            f"/v1/agents/{created.json()['id']}/sessions",
            headers=_auth_headers(managed_key),
            json={"storage_binding_id": binding.json()["id"]},
        )

    assert session_created.status_code == 400
    assert (
        "Storage binding service account key credential must contain valid JSON."
        in session_created.json()["detail"]
    )

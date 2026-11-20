"""Tests for the internal routes behind the routing service's Activity."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select

from agent_host.db.models import RoutingGitEvent, RoutingRequest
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


def _rows(client, model):  # noqa: ANN001, ANN202
    async def load():  # noqa: ANN202
        async with client.app.state.db_session_factory() as session:
            return (await session.execute(select(model))).scalars().all()

    return asyncio.run(load())


def _add_session_step(client, *, organization_id: str, request_id: str) -> None:  # noqa: ANN001
    async def add():  # noqa: ANN202
        async with client.app.state.db_session_factory() as session:
            session.add(
                RoutingRequest(
                    id=request_id,
                    organization_id=organization_id,
                    request_id=request_id,
                    source_protocol="anthropic_messages",
                    agent_session_id="hconv_a",
                    stream=False,
                    status="completed",
                    message_count=1,
                    has_tools=True,
                    received_at=RECEIVED_AT,
                    created_at=RECEIVED_AT,
                )
            )
            await session.commit()

    asyncio.run(add())


RECEIVED_AT = datetime(2026, 11, 1, tzinfo=UTC)


def test_activity_stores_git_events() -> None:
    with build_test_client() as client:
        _, organization_id = _signed_in_org(client, name="committer")
        _add_session_step(client, organization_id=organization_id, request_id="rreq_a")

        def post(path: str, body: dict):  # noqa: ANN202
            response = client.post(
                f"/internal/routing/activity/{path}",
                headers=INTERNAL_HEADERS,
                json=body,
            )
            assert response.status_code == 204
            return response

        events = {
            "organization_id": organization_id,
            "routing_request_id": "rreq_a",
            "events": [
                {"kind": "opened", "repository": "acme/web", "number": 7, "ordinal": 4}
            ],
        }
        post("git-events", events)
        # A step that already has events keeps them.
        post("git-events", {**events, "events": [{**events["events"][0], "number": 8}]})
        commit = {
            "kind": "commit",
            "repository": "acme/web",
            "branch": "fix",
            "commit_sha": "f" * 40,
            "ordinal": 0,
        }
        session_commits = {
            "organization_id": organization_id,
            "source_protocol": "anthropic_messages",
            "agent_session_id": "hconv_a",
            "events": [commit],
        }
        post("git-events/session", session_commits)
        # A commit the session already has is kept once.
        post("git-events/session", session_commits)
        stored_events = _rows(client, RoutingGitEvent)

    assert sorted(
        (e.kind, e.routing_request_id, e.agent_session_id, e.number, e.commit_sha)
        for e in stored_events
    ) == [
        ("commit", None, "hconv_a", None, "f" * 40),
        ("opened", "rreq_a", "hconv_a", 7, None),
    ]
    assert [
        e.occurred_at.replace(tzinfo=UTC) for e in stored_events if e.kind == "opened"
    ] == [RECEIVED_AT]

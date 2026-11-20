"""Tests for the internal routes behind the routing service's Activity."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select

from agent_host.db import CostEvent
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
    assert admitted.json()["organization_id"] == organization_id
    assert admitted.json()["user_id"].startswith("usr_")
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


def _imported_report(request_id: str) -> dict[str, object]:
    """One imported request as the gateway reports it: no router, no costs."""
    return {
        "request_id": request_id,
        "client_request_id": None,
        "api_key_id": None,
        "attributed_user_id": None,
        "source_protocol": "anthropic_messages",
        "request_kind": "user_message",
        "received_at": "2026-03-02T01:00:00Z",
        "completed_at": "2026-03-02T01:00:04Z",
        "stream": False,
        "zdr": False,
        "status": "completed",
        "conversation_id": "session-1",
        "agent_session_id": "session-1",
        "message_count": 1,
        "has_tools": False,
        "selected_model": "anthropic/claude-opus-4-8",
        "selected_provider": "anthropic",
        "provider_key_source": None,
        "total_latency_ms": 4000,
        "client_request_json": '{"sourceProtocol":"anthropic_messages","items":[]}',
        "client_request_format": "interaction_request_v1",
        "client_response_json": '{"type":"message","content":[]}',
        "provider_call": {
            "stop_reason": "stop",
            "usage": {
                "input_tokens": 10,
                "cache_read_tokens": 100,
                "cache_write_tokens": 20,
                "output_tokens": 5,
                "total_tokens": 135,
                "pricing_known": False,
            },
        },
    }


def test_imported_requests_land_under_one_imported_router_unbilled() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _signed_in_org(client, name="importer")
        user_id = client.post(
            "/internal/routing/activity/caller",
            headers=INTERNAL_HEADERS,
            json={"organization_ref": organization_id, "token": token},
        ).json()["user_id"]

        def imported(report: dict[str, object], headers=INTERNAL_HEADERS):  # noqa: ANN001, ANN202
            return client.post(
                "/internal/routing/activity/imports",
                headers=headers,
                json={
                    "organization_id": organization_id,
                    "user_id": user_id,
                    "request": report,
                },
            )

        first = imported(_imported_report("imp_1"))
        again = imported(_imported_report("imp_1"))
        # A report that claims a billable selector decision and a cost is
        # stored without them.
        billable = _imported_report("imp_2")
        billable["selector"] = {
            "selector_model": "openai/gpt-5.4-nano",
            "candidate_models": ["anthropic/claude-opus-4-8"],
        }
        billable["billing_terminal_outcome"] = "completed"
        billable["billing_provider_attempts"] = []
        billable["provider_call"]["usage"] |= {  # type: ignore[index]
            "total_cost_usd": "1.50",
            "pricing_known": True,
        }
        second = imported(billable)
        malformed = imported({**_imported_report("imp_3"), "status": "imported"})
        without_internal_token = imported(_imported_report("imp_4"), headers={})
        listed = client.get(
            f"/v1/organizations/{organization_id}/routers",
            headers={"Authorization": f"Bearer {token}"},
        )

        async def stored():  # noqa: ANN202
            async with client.app.state.db_session_factory() as session:
                requests = list(
                    await session.scalars(
                        select(RoutingRequest).order_by(RoutingRequest.request_id)
                    )
                )
                fees = list(await session.scalars(select(CostEvent)))
                return requests, fees

        requests, fees = asyncio.run(stored())

    assert first.status_code == 200
    assert first.json()["created"] is True
    assert again.json() == {"id": first.json()["id"], "created": False}
    assert second.json()["created"] is True
    assert malformed.status_code == 422
    assert "status" in malformed.json()["detail"]
    assert without_internal_token.status_code == 401

    assert listed.status_code == 200
    imported_routers = [r for r in listed.json()["routers"] if r["name"] == "Imported"]
    assert len(imported_routers) == 1
    assert [r.request_id for r in requests] == ["imp_1", "imp_2"]
    for request in requests:
        assert request.router_id == imported_routers[0]["id"]
        assert request.organization_id == organization_id
        assert request.provider_input_tokens == 10
        assert request.provider_total_tokens == 135
        assert request.provider_total_cost_usd is None
        assert request.provider_pricing_known is False
        assert request.selector_model is None
        assert request.billing_terminal_outcome is None
        assert request.request_blob_key is not None
    assert fees == []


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


def test_import_route_maps_service_outcomes_to_statuses() -> None:
    from types import SimpleNamespace

    from fastapi import HTTPException
    from pydantic import BaseModel, ValidationError

    from app.routes.internal.activity import (
        ActivityImportPayload,
        import_activity_request,
    )

    class _Strict(BaseModel):
        status: int

    try:
        _Strict.model_validate({"status": "x"})
    except ValidationError as exc:
        invalid = exc

    class _Service:
        def __init__(self, outcome: object) -> None:
            self.outcome = outcome

        async def record_imported_request(self, session, **_: object):  # noqa: ANN001, ANN201
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

    payload = ActivityImportPayload(
        organization_id="org_1", user_id="usr_1", request={"request_id": "imp_1"}
    )

    def status(service: object) -> int:
        try:
            asyncio.run(import_activity_request(payload, None, service))  # type: ignore[arg-type]
        except HTTPException as exc:
            return exc.status_code
        return 200

    assert status(None) == 503
    assert status(_Service(invalid)) == 422
    assert status(_Service(ValueError("Organization or user does not exist."))) == 400
    stored = asyncio.run(
        import_activity_request(
            payload,
            None,
            _Service(SimpleNamespace(id="rreq_1", created=True)),  # type: ignore[arg-type]
        )
    )
    assert stored.model_dump() == {"id": "rreq_1", "created": True}


def test_blob_read_route_streams_chunks_or_404s() -> None:
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.routes.internal.activity import ActivityBlobPayload, read_activity_blob

    def request_with(chunks: list[bytes] | None):  # noqa: ANN202
        async def read_object_chunks(**_: str):  # noqa: ANN202
            if chunks is None:
                raise FileNotFoundError
            for chunk in chunks:
                yield chunk

        store = SimpleNamespace(read_object_chunks=read_object_chunks)
        return SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(object_store=store))
        )

    payload = ActivityBlobPayload(bucket="b", object_key="k")

    async def read(chunks: list[bytes] | None) -> bytes:
        response = await read_activity_blob(payload, request_with(chunks))  # type: ignore[arg-type]
        return b"".join([chunk async for chunk in response.body_iterator])  # type: ignore[misc]

    assert asyncio.run(read([b"ab", b"cd"])) == b"abcd"
    assert asyncio.run(read([])) == b""
    try:
        asyncio.run(read(None))
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("expected a 404")


def test_git_events_route_skips_steps_without_a_session() -> None:
    from types import SimpleNamespace

    from app.routes.internal.activity import (
        ActivityGitEventsPayload,
        save_activity_git_events,
    )

    class _Session:
        def __init__(self, step: object) -> None:
            self.step = step
            self.added: list[object] = []

        async def execute(self, _statement: object):  # noqa: ANN201
            return SimpleNamespace(one_or_none=lambda: self.step)

        def add_all(self, rows: object) -> None:
            self.added.extend(rows)  # type: ignore[arg-type]

    payload = ActivityGitEventsPayload(
        organization_id="org_1", routing_request_id="rreq_1", events=[]
    )
    for step in (
        None,
        SimpleNamespace(agent_session_id=None, source_protocol="anthropic_messages"),
        SimpleNamespace(agent_session_id="hconv_a", source_protocol=None),
    ):
        session = _Session(step)
        asyncio.run(save_activity_git_events(payload, session))  # type: ignore[arg-type]
        assert session.added == []

"""Tests for the internal route that stores imported Activity requests."""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from agent_host.db import CostEvent
from agent_host.db.models import RoutingRequest
from tests.helpers import build_test_client, install_test_supabase_user

INTERNAL_HEADERS = {"X-Dari-Internal-Token": "test-routing-internal-token"}


def _signed_in_org(client, *, name: str) -> tuple[str, str, str]:
    """Bootstrap a signed-in user: their token, user ID, and organization ID."""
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
    body = bootstrapped.json()
    return token, body["user_id"], body["organizations"][0]["id"]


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
        token, user_id, organization_id = _signed_in_org(client, name="importer")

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

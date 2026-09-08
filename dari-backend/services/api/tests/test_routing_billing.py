from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select

from agent_host.application import (
    RoutingBillingAdmissionService,
    RoutingBillingService,
)
from agent_host.db import (
    OrganizationBillingState,
    RoutingRequestLease,
)

from tests.helpers import build_test_client, install_test_supabase_user


INTERNAL_HEADERS = {"X-Dari-Internal-Token": "test-routing-internal-token"}


def _bootstrap_organization(client) -> tuple[str, str]:
    token = install_test_supabase_user(
        client.app,
        token="header.routing.billing",
        subject="sup_routing_billing",
        email="routing-billing@example.test",
    )
    response = client.post(
        "/v1/me/bootstrap",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    organization_id = response.json()["organizations"][0]["id"]
    key = client.post(
        f"/v1/organizations/{organization_id}/api-keys",
        headers={"Authorization": f"Bearer {token}"},
        json={"label": "Billing test", "key_type": "routing"},
    )
    assert key.status_code == 201
    return organization_id, key.json()["api_key"]


def _active_billing_state(
    *,
    organization_id: str,
    balance_usd: Decimal,
    cutover_at: datetime,
) -> OrganizationBillingState:
    return OrganizationBillingState(
        organization_id=organization_id,
        balance_usd=balance_usd,
        billing_policy_version="savings_v1",
        activated_at=cutover_at,
    )


def _install_active_admission(
    client,
    *,
    organization_id: str,
    balance_usd: Decimal = Decimal("20"),
) -> None:
    async def prepare_active_billing() -> None:
        async with client.app.state.db_session_factory() as session:
            session.add(
                _active_billing_state(
                    organization_id=organization_id,
                    balance_usd=balance_usd,
                    cutover_at=datetime(2000, 1, 1, tzinfo=UTC),
                )
            )
            await session.commit()

    asyncio.run(prepare_active_billing())
    billing_service = RoutingBillingService(deployment_policy="savings_v1")
    client.app.state.routing_billing_service = billing_service
    client.app.state.routing_billing_admission_service = (
        RoutingBillingAdmissionService(
            session_factory=client.app.state.db_session_factory,
            billing=billing_service,
        )
    )


def test_resolve_returns_a_pair_only_for_nested_admission() -> None:
    with build_test_client() as client:
        _organization_id, api_key = _bootstrap_organization(client)
        ordinary = client.post(
            "/internal/routing/routers/default/resolve",
            headers=INTERNAL_HEADERS,
            json={"api_key": api_key},
        )
        admitting = client.post(
            "/internal/routing/routers/default/resolve",
            headers=INTERNAL_HEADERS,
            json={
                "api_key": api_key,
                "admission": {
                    "request_id": "request-admission",
                    "kind": "routed_inference",
                },
            },
        )

    assert ordinary.status_code == 200
    assert "billing_policy_version" not in ordinary.json()
    assert "admitted_at" not in ordinary.json()
    assert admitting.status_code == 200
    assert admitting.json()["billing_policy_version"] == "legacy"
    assert datetime.fromisoformat(admitting.json()["admitted_at"]).tzinfo is not None


def test_active_resolve_enforces_balance_and_concurrency_with_stable_402() -> None:
    with build_test_client() as client:
        organization_id, api_key = _bootstrap_organization(client)
        _install_active_admission(client, organization_id=organization_id)

        responses = [
            client.post(
                "/internal/routing/routers/default/resolve",
                headers=INTERNAL_HEADERS,
                json={
                    "api_key": api_key,
                    "admission": {
                        "request_id": f"request-active-{index}",
                        "kind": "routed_inference",
                    },
                },
            )
            for index in range(4)
        ]
        lease_count = asyncio.run(_lease_count(client))

    assert [response.status_code for response in responses] == [200, 200, 200, 402]
    assert all(
        response.json()["billing_policy_version"] == "savings_v1"
        for response in responses[:3]
    )
    assert responses[3].json()["detail"] == {
        "code": "concurrency_limited",
        "message": "The organization has reached its concurrent request limit.",
        "action": "retry_later",
    }
    assert lease_count == 3


def _resolve_with_admission(client, api_key: str, *, request_id: str, kind: str):
    return client.post(
        "/internal/routing/routers/default/resolve",
        headers=INTERNAL_HEADERS,
        json={
            "api_key": api_key,
            "admission": {"request_id": request_id, "kind": kind},
        },
    )


def test_active_auto_router_selection_is_gated_on_balance() -> None:
    with build_test_client() as client:
        organization_id, api_key = _bootstrap_organization(client)
        _install_active_admission(
            client,
            organization_id=organization_id,
            balance_usd=Decimal("0"),
        )

        inference = _resolve_with_admission(
            client,
            api_key,
            request_id="request-inference-unfunded",
            kind="routed_inference",
        )
        selection = _resolve_with_admission(
            client,
            api_key,
            request_id="request-selection-unfunded",
            kind="auto_router_selection",
        )
        lease_count = asyncio.run(_lease_count(client))

    assert inference.status_code == 402
    assert selection.status_code == 402
    assert selection.json()["detail"]["code"] == "credits_exhausted"
    assert lease_count == 0


def test_active_auto_router_selection_holds_no_concurrency_slot() -> None:
    with build_test_client() as client:
        organization_id, api_key = _bootstrap_organization(client)
        _install_active_admission(client, organization_id=organization_id)

        # Four selections exceed the inference concurrency limit of three.
        selections = [
            _resolve_with_admission(
                client,
                api_key,
                request_id=f"request-selection-{index}",
                kind="auto_router_selection",
            )
            for index in range(4)
        ]
        inference = _resolve_with_admission(
            client,
            api_key,
            request_id="request-inference-after-selections",
            kind="routed_inference",
        )
        lease_count = asyncio.run(_lease_count(client))

    assert all(response.status_code == 200 for response in selections)
    assert all(
        response.json()["billing_policy_version"] == "savings_v1"
        for response in selections
    )
    assert inference.status_code == 200
    assert lease_count == 5


async def _lease_count(client) -> int:
    async with client.app.state.db_session_factory() as session:
        return int(
            await session.scalar(select(func.count()).select_from(RoutingRequestLease))
            or 0
        )

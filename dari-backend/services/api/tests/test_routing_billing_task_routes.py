from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime

import asyncio
from datetime import timedelta
from decimal import Decimal

from agent_host.db import (
    BillingRecordConflictError,
    OrganizationBillingState,
    RoutingRequestLease,
)
from app.routes.internal.routing_billing_tasks import FINALIZATION_TASK_PATH
from app.task_oidc import BillingTaskOidcVerifier

from tests.helpers import FailingBillingService, build_test_client


SIGNER = "dari-billing-tasks@dari-test.iam.gserviceaccount.com"
ORIGIN = "https://api.test.dari.dev"
OTHER_PATH = "/internal/tasks/routing-billing/deliver"


def _verifier() -> BillingTaskOidcVerifier:
    audiences = {
        "finalize-token": f"{ORIGIN}{FINALIZATION_TASK_PATH}",
        "other-token": f"{ORIGIN}{OTHER_PATH}",
    }

    def verify(token: str, audience: str) -> Mapping[str, object]:
        if audiences.get(token) != audience:
            raise ValueError("wrong audience")
        return {
            "iss": "https://accounts.google.com",
            "email": SIGNER,
            "email_verified": True,
        }

    return BillingTaskOidcVerifier(
        public_api_base_url=ORIGIN,
        expected_service_account_email=SIGNER,
        token_verifier=verify,
    )


def _legacy_finalization_payload(
    *,
    billing_policy_version: str = "legacy",
) -> dict[str, object]:
    now = datetime.now(tz=UTC).isoformat()
    return {
        "request_id": "request-task-finalize",
        "organization_id": "org-task-finalize",
        "billing_policy_version": billing_policy_version,
        "event_schema_version": 1,
        "provider_attempts": [],
        "benchmark_replay_cost_usd": None,
        "benchmark_pricing_known": False,
        "terminal_outcome": "provider_failed",
        "admitted_at": now,
        "finalized_at": now,
    }


def test_finalization_requires_a_token_bound_to_its_exact_path() -> None:
    with build_test_client() as client:
        client.app.state.billing_task_oidc_verifier = _verifier()

        missing = client.post(
            FINALIZATION_TASK_PATH,
            json=_legacy_finalization_payload(),
        )
        spoofed = client.post(
            FINALIZATION_TASK_PATH,
            headers={"X-CloudTasks-TaskName": "spoofed"},
            json=_legacy_finalization_payload(),
        )
        wrong_path = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer other-token"},
            json=_legacy_finalization_payload(),
        )
        valid = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer finalize-token"},
            json=_legacy_finalization_payload(),
        )

    assert missing.status_code == 401
    assert spoofed.status_code == 401
    assert wrong_path.status_code == 401
    assert valid.status_code == 204


def test_finalization_accepts_the_routing_internal_token_as_a_fallback() -> None:
    """Routing delivers the payload directly when Cloud Tasks is exhausted."""
    with build_test_client() as client:
        direct = client.post(
            FINALIZATION_TASK_PATH,
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json=_legacy_finalization_payload(),
        )
        wrong_token = client.post(
            FINALIZATION_TASK_PATH,
            headers={"X-Dari-Internal-Token": "not-the-token"},
            json=_legacy_finalization_payload(),
        )
        unconfigured_oidc = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer finalize-token"},
            json=_legacy_finalization_payload(),
        )

    assert direct.status_code == 204
    assert wrong_token.status_code == 401
    assert unconfigured_oidc.status_code == 503


def test_finalization_accepts_a_selection_only_without_provider_work() -> None:
    with build_test_client() as client:
        selection = client.post(
            FINALIZATION_TASK_PATH,
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={**_legacy_finalization_payload(), "terminal_outcome": "selection"},
        )
        with_attempt = client.post(
            FINALIZATION_TASK_PATH,
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={
                **_legacy_finalization_payload(),
                "terminal_outcome": "selection",
                "provider_attempts": [
                    {
                        "provider": "openai",
                        "model": "openai/gpt-5.6-sol",
                        "provider_key_source": "user",
                        "role": "primary",
                        "attempt": 1,
                        "outcome": "provider_failed",
                        "provider_pricing_known": False,
                    }
                ],
            },
        )

    assert selection.status_code == 204
    # A contract violation is as immutable as a service rejection: acknowledged.
    assert with_attempt.status_code == 204


def test_finalization_acknowledges_deterministic_rejections_and_frees_the_lease() -> None:
    """Retrying immutable facts cannot repair them, so Cloud Tasks must not retry,
    and the request's concurrency slot must not wait for the lease TTL."""
    with build_test_client() as client:
        payload = _legacy_finalization_payload(billing_policy_version="savings_v1")

        async def seed_lease() -> None:
            async with client.app.state.db_session_factory() as session:
                session.add(
                    OrganizationBillingState(
                        organization_id=payload["organization_id"],
                        balance_usd=Decimal("20"),
                        billing_policy_version="savings_v1",
                        activated_at=datetime.now(tz=UTC),
                    )
                )
                session.add(
                    RoutingRequestLease(
                        request_id=payload["request_id"],
                        organization_id=payload["organization_id"],
                        expires_at=datetime.now(tz=UTC) + timedelta(minutes=35),
                    )
                )
                await session.commit()

        async def lease_exists() -> bool:
            async with client.app.state.db_session_factory() as session:
                return (
                    await session.get(RoutingRequestLease, payload["request_id"])
                ) is not None

        asyncio.run(seed_lease())
        client.app.state.billing_task_oidc_verifier = _verifier()
        client.app.state.routing_billing_service = FailingBillingService(
            BillingRecordConflictError("router_fee_usd differs from the stored event.")
        )
        response = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer finalize-token"},
            json=payload,
        )
        released = not asyncio.run(lease_exists())

    assert response.status_code == 204
    assert released


def test_contract_violations_are_acknowledged_and_free_the_lease() -> None:
    """A payload the contract rejects never reaches the service. It is still a
    deterministic rejection: Cloud Tasks must not retry it, the lease must not
    wait for its TTL, and an unreadable body is acknowledged too."""
    with build_test_client() as client:
        payload = _legacy_finalization_payload(billing_policy_version="savings_v1")
        payload["provider_attempts"] = [
            {
                "provider": "openai",
                "model": "openai/gpt-5.6-sol",
                "provider_key_source": "user",
                "role": "primary",
                "attempt": 1,
                "outcome": "completed",
                "provider_pricing_known": False,
            }
        ]
        payload["terminal_outcome"] = "selection"

        async def seed_lease() -> None:
            async with client.app.state.db_session_factory() as session:
                session.add(
                    OrganizationBillingState(
                        organization_id=payload["organization_id"],
                        balance_usd=Decimal("20"),
                        billing_policy_version="savings_v1",
                        activated_at=datetime.now(tz=UTC),
                    )
                )
                session.add(
                    RoutingRequestLease(
                        request_id=payload["request_id"],
                        organization_id=payload["organization_id"],
                        expires_at=datetime.now(tz=UTC) + timedelta(minutes=35),
                    )
                )
                await session.commit()

        async def lease_exists() -> bool:
            async with client.app.state.db_session_factory() as session:
                return (
                    await session.get(RoutingRequestLease, payload["request_id"])
                ) is not None

        asyncio.run(seed_lease())
        client.app.state.billing_task_oidc_verifier = _verifier()
        unauthenticated = client.post(FINALIZATION_TASK_PATH, json=payload)
        invalid = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer finalize-token"},
            json=payload,
        )
        released = not asyncio.run(lease_exists())
        unreadable = client.post(
            FINALIZATION_TASK_PATH,
            headers={
                "Authorization": "Bearer finalize-token",
                "Content-Type": "application/json",
            },
            content=b"not json at all",
        )
        wrong_shape = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer finalize-token"},
            json=["a", "list"],
        )

    assert unauthenticated.status_code == 401
    assert invalid.status_code == 204
    assert released
    assert unreadable.status_code == 204
    assert wrong_shape.status_code == 204


def test_rejection_is_acknowledged_without_billing_state_or_a_lease() -> None:
    """A legacy or unprovisioned organization holds no lease; the ack must not
    depend on one existing."""
    with build_test_client() as client:
        client.app.state.billing_task_oidc_verifier = _verifier()
        client.app.state.routing_billing_service = FailingBillingService(
            ValueError("Provider total must equal its quantized component sum.")
        )
        legacy = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer finalize-token"},
            json=_legacy_finalization_payload(),
        )
        unprovisioned = client.post(
            FINALIZATION_TASK_PATH,
            headers={"Authorization": "Bearer finalize-token"},
            json=_legacy_finalization_payload(billing_policy_version="savings_v1"),
        )

    assert legacy.status_code == 204
    assert unprovisioned.status_code == 204

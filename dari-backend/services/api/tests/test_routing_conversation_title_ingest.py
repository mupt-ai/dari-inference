"""API contract tests for routing conversation-title claims."""

from __future__ import annotations

from typing import Any

from tests.helpers import build_test_client, install_test_supabase_user

INTERNAL_HEADERS = {"X-Dari-Internal-Token": "test-routing-internal-token"}


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap_org(
    client,
    *,
    token: str,
    subject: str,
    email: str | None = None,
) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email or f"{subject}@example.test",
        display_name="Conversation Title User",
    )
    bootstrapped = client.post("/v1/me/bootstrap", headers=_auth_headers(auth_token))
    return auth_token, bootstrapped.json()["organizations"][0]["id"]


def _create_router(
    client,
    *,
    token: str,
    organization_id: str,
) -> dict[str, Any]:
    created = client.post(
        f"/v1/organizations/{organization_id}/routers",
        headers=_auth_headers(token),
        json={
            "name": "Conversation Title Router",
            "enabled_models": ["openai/gpt-4.1-mini"],
            "provider_keys": {"openai": "sk-openai"},
        },
    )
    assert created.status_code == 201
    return created.json()


def _claim_payload(
    *,
    organization_id: str,
    router_id: str,
    zdr: bool = False,
) -> dict[str, Any]:
    return {
        "organization_id": organization_id,
        "router_id": router_id,
        "api_key_id": None,
        "attributed_user_id": None,
        "source_protocol": "openai_chat",
        "conversation_id": "conversation-title-contract",
        "request_id": "request-title-contract",
        "zdr": zdr,
        "trigger": "initial_candidate",
        "observed_user_turn_count": 0,
    }


def test_conversation_title_claim_requires_internal_auth_and_configuration() -> None:
    unknown_payload = _claim_payload(
        organization_id="org_unknown",
        router_id="rtr_unknown",
    )
    with build_test_client() as client:
        missing_token = client.post(
            "/internal/routing/conversation-title-claims",
            json=unknown_payload,
        )
        token, organization_id = _bootstrap_org(
            client,
            token="header.title.noconfig",
            subject="sup_title_noconfig",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        unconfigured = client.post(
            "/internal/routing/conversation-title-claims",
            headers=INTERNAL_HEADERS,
            json=_claim_payload(
                organization_id=organization_id,
                router_id=router["id"],
            ),
        )

    assert missing_token.status_code == 401
    assert unconfigured.status_code == 503


def test_conversation_title_claim_rejects_malformed_scope() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        malformed = client.post(
            "/internal/routing/conversation-title-claims",
            headers=INTERNAL_HEADERS,
            json={
                "organization_id": "org_unknown",
                "router_id": "rtr_unknown",
                "source_protocol": "future_protocol",
                "conversation_id": "",
                "request_id": "",
                "zdr": False,
                "trigger": "every_turn",
                "observed_user_turn_count": -1,
                "prompt": "must not be accepted as claim metadata",
            },
        )
        missing_turn_key = client.post(
            "/internal/routing/conversation-title-claims",
            headers=INTERNAL_HEADERS,
            json={
                "organization_id": "org_unknown",
                "router_id": "rtr_unknown",
                "source_protocol": "openai_chat",
                "conversation_id": "conversation-1",
                "request_id": "request-1",
                "zdr": False,
                "trigger": "user_turn",
                "observed_user_turn_count": 1,
            },
        )
        initial_with_turn_key = client.post(
            "/internal/routing/conversation-title-claims",
            headers=INTERNAL_HEADERS,
            json={
                "organization_id": "org_unknown",
                "router_id": "rtr_unknown",
                "source_protocol": "openai_chat",
                "conversation_id": "conversation-1",
                "request_id": "request-1",
                "zdr": False,
                "trigger": "initial_candidate",
                "observed_user_turn_count": 1,
                "user_turn_key": "a" * 64,
            },
        )

    assert malformed.status_code == 422
    assert missing_turn_key.status_code == 422
    assert initial_with_turn_key.status_code == 422


def test_conversation_title_claim_fails_closed_for_zdr_router() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.title.zdr",
            subject="sup_title_zdr",
            email="avyay@mupt.ai",
        )
        router = _create_router(client, token=token, organization_id=organization_id)
        retention = client.patch(
            f"/v1/admin/organizations/{organization_id}/routers/{router['id']}/retention",
            headers=_auth_headers(token),
            json={"zdr": True},
        )
        claim = client.post(
            "/internal/routing/conversation-title-claims",
            headers=INTERNAL_HEADERS,
            json=_claim_payload(
                organization_id=organization_id,
                router_id=router["id"],
                zdr=True,
            ),
        )

    assert retention.status_code == 200
    assert claim.status_code == 200
    assert claim.json() == {"claim_token": None}

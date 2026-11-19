"""Integration tests for default-routing resolution and router lifecycle."""

from __future__ import annotations

import asyncio

from sqlalchemy import event, select
from sqlalchemy.engine import Engine

from agent_host.db import OrganizationApiKey
from tests.helpers import build_test_client, install_test_supabase_user


def test_default_router_resolves_and_can_be_switched() -> None:
    with build_test_client() as client:
        token_a, organization_a = bootstrap_org(
            client,
            token="header.default_a.signature",
            subject="sup_default_routing_a",
            email="default-routing-a@example.test",
        )
        key_a = client.post(
            f"/v1/organizations/{organization_a}/api-keys",
            headers=auth_headers(token_a),
            json={"label": "Default A", "key_type": "routing"},
        )
        management_key = client.post(
            f"/v1/organizations/{organization_a}/api-keys",
            headers=auth_headers(token_a),
            json={"label": "Management A", "key_type": "management"},
        )
        token_b, organization_b = bootstrap_org(
            client,
            token="header.default_b.signature",
            subject="sup_default_routing_b",
            email="default-routing-b@example.test",
        )
        key_b = client.post(
            f"/v1/organizations/{organization_b}/api-keys",
            headers=auth_headers(token_b),
            json={"label": "Default B", "key_type": "routing"},
        )
        internal_headers = {"X-Dari-Internal-Token": "test-routing-internal-token"}

        resolved_a = client.post(
            "/internal/routing/routers/default/resolve",
            headers=internal_headers,
            json={"api_key": key_a.json()["api_key"]},
        )
        resolved_b = client.post(
            "/internal/routing/routers/default/resolve",
            headers=internal_headers,
            json={"api_key": key_b.json()["api_key"]},
        )
        resolved_management = client.post(
            "/internal/routing/routers/default/resolve",
            headers=internal_headers,
            json={"api_key": management_key.json()["api_key"]},
        )
        rejected_invalid = client.post(
            "/internal/routing/routers/default/resolve",
            headers=internal_headers,
            json={"api_key": "dak_invalid"},
        )
        routers_b = client.get(
            f"/v1/organizations/{organization_b}/routers",
            headers=auth_headers(token_b),
        )

        default_router_b = routers_b.json()["routers"][0]
        default_router_id_b = default_router_b["id"]
        assert default_router_b["is_default"] is True

        # The default router cannot be deleted while it is the default.
        protected_delete = client.delete(
            f"/v1/organizations/{organization_b}/routers/{default_router_id_b}",
            headers=auth_headers(token_b),
        )
        assert protected_delete.status_code == 400

        # Create a second router and switch the default to it.
        second = client.post(
            f"/v1/organizations/{organization_b}/routers",
            headers=auth_headers(token_b),
            json={
                "name": "Second Router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-second"},
            },
        )
        assert second.status_code == 201
        second_id = second.json()["id"]

        set_default = client.post(
            f"/v1/organizations/{organization_b}/routers/{second_id}/set-default",
            headers=auth_headers(token_b),
        )
        assert set_default.status_code == 200
        assert set_default.json()["is_default"] is True

        # The old default is no longer flagged.
        old = client.get(
            f"/v1/organizations/{organization_b}/routers/{default_router_id_b}",
            headers=auth_headers(token_b),
        )
        assert old.json()["is_default"] is False

        # /v1 now resolves to the new default.
        resolved_after_switch = client.post(
            "/internal/routing/routers/default/resolve",
            headers=internal_headers,
            json={"api_key": key_b.json()["api_key"]},
        )
        assert resolved_after_switch.status_code == 200
        assert resolved_after_switch.json()["router_id"] == second_id

        # Now the old default can be deleted.
        deleted = client.delete(
            f"/v1/organizations/{organization_b}/routers/{default_router_id_b}",
            headers=auth_headers(token_b),
        )
        assert deleted.status_code == 200

        async def load_last_used_at() -> dict[str, object]:
            async with client.app.state.db_session_factory() as session:
                result = await session.execute(
                    select(
                        OrganizationApiKey.id,
                        OrganizationApiKey.last_used_at,
                    ).where(
                        OrganizationApiKey.id.in_(
                            [
                                key_a.json()["id"],
                                key_b.json()["id"],
                                management_key.json()["id"],
                            ]
                        )
                    )
                )
                return {
                    api_key_id: last_used_at
                    for api_key_id, last_used_at in result.all()
                }

        last_used_at = asyncio.run(load_last_used_at())

    expected_models = [
        "openai/gpt-6.2-sol",
        "openai/gpt-6-luna",
    ]
    expected_levels = {
        "openai/gpt-6.2-sol": ["low", "high"],
        "openai/gpt-6-luna": ["low", "high"],
    }
    assert resolved_a.status_code == resolved_b.status_code == 200
    assert resolved_a.json()["organization_id"] == organization_a
    assert resolved_b.json()["organization_id"] == organization_b
    assert resolved_a.json()["api_key_id"] == key_a.json()["id"]
    assert resolved_b.json()["api_key_id"] == key_b.json()["id"]
    assert resolved_a.json()["router_id"] != resolved_b.json()["router_id"]
    assert resolved_a.json()["enabled_models"] == expected_models
    assert resolved_b.json()["enabled_models"] == expected_models
    assert resolved_a.json()["model_thinking_levels"] == expected_levels
    assert resolved_b.json()["model_thinking_levels"] == expected_levels
    assert resolved_a.json()["provider_key_sources"] == {"openai": "managed"}
    assert resolved_b.json()["provider_key_sources"] == {"openai": "managed"}
    assert resolved_a.json()["routing_strategy"] == "dari"
    assert resolved_a.json()["speculative_routing"] is True
    assert resolved_management.status_code == 200
    assert resolved_management.json()["organization_id"] == organization_a
    assert resolved_management.json()["router_id"] == resolved_a.json()["router_id"]
    assert resolved_management.json()["api_key_id"] == management_key.json()["id"]
    assert rejected_invalid.status_code == 401
    assert [router["name"] for router in routers_b.json()["routers"]] == [
        "Dari Recommended Router"
    ]
    assert routers_b.json()["routers"][0]["subscription_providers"] == []
    assert routers_b.json()["routers"][0]["subscription_api_fallback_models"] == []
    assert routers_b.json()["routers"][0]["personal_oauth_enabled"] is False
    assert routers_b.json()["routers"][0]["personal_oauth_fallback_enabled"] is False
    assert protected_delete.status_code == 400
    assert all(last_used_at.values())


def test_auto_router_authorize_ignores_default_router_credentials() -> None:
    # Auto Router API selection runs no model on the caller's credentials, so a
    # default router whose subscription is unavailable must not block it.
    with build_test_client() as client:
        token, organization_id = bootstrap_org(
            client,
            token="header.auto_router.signature",
            subject="sup_auto_router",
            email="auto-router@example.test",
        )
        routers_url = f"/v1/organizations/{organization_id}/routers"
        created = client.post(
            routers_url,
            headers=auth_headers(token),
            json={
                "name": "ChatGPT only",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
                "subscription_providers": ["openai"],
                "subscription_api_fallback_models": [],
            },
        )
        set_default = client.post(
            f"{routers_url}/{created.json()['id']}/set-default",
            headers=auth_headers(token),
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=auth_headers(token),
            json={"label": "Gateway", "key_type": "routing"},
        ).json()["api_key"]
        internal_headers = {"X-Dari-Internal-Token": "test-routing-internal-token"}
        resolved = client.post(
            "/internal/routing/routers/default/resolve",
            headers=internal_headers,
            json={"api_key": api_key},
        )
        authorized = client.post(
            "/internal/routing/auto-router/authorize",
            headers=internal_headers,
            json={"api_key": api_key},
        )
        rejected = client.post(
            "/internal/routing/auto-router/authorize",
            headers=internal_headers,
            json={"api_key": "dak_invalid"},
        )
        unauthenticated = client.post(
            "/internal/routing/auto-router/authorize",
            json={"api_key": api_key},
        )

    assert created.status_code == 201
    assert set_default.status_code == 200
    assert resolved.status_code == 424
    assert authorized.status_code == 200
    assert authorized.json()["organization_id"] == organization_id
    assert set(authorized.json()) == {
        "organization_id",
        "autorouting_enabled",
        "credit_exhausted",
    }
    assert rejected.status_code == 401
    assert unauthenticated.status_code == 401


def test_listing_routers_loads_router_rows_once_for_the_list() -> None:
    with build_test_client() as client:
        token, organization_id = bootstrap_org(
            client,
            token="header.list_queries.signature",
            subject="sup_list_queries",
            email="list-queries@example.test",
        )
        routers_url = f"/v1/organizations/{organization_id}/routers"

        def listing_queries() -> int:
            statements: list[str] = []

            def record(_conn, _cursor, statement, *_args) -> None:
                statements.append(statement)

            event.listen(Engine, "before_cursor_execute", record)
            try:
                assert (
                    client.get(routers_url, headers=auth_headers(token)).status_code
                    == 200
                )
            finally:
                event.remove(Engine, "before_cursor_execute", record)
            return len(statements)

        one = listing_queries()
        for name in ("Second Router", "Third Router"):
            created = client.post(
                routers_url,
                headers=auth_headers(token),
                json={
                    "name": name,
                    "enabled_models": ["openai/gpt-5.6-sol"],
                    "provider_keys": {"openai": "sk-list"},
                },
            )
            assert created.status_code == 201

        # Bindings, models, and coding agents load once for the whole list;
        # only each router's model catalog lookup (3 queries) is per router.
        assert listing_queries() - one == 2 * 3


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def bootstrap_org(client, *, token: str, subject: str, email: str) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email,
        display_name="Routing User",
    )
    bootstrapped = client.post("/v1/me/bootstrap", headers=auth_headers(auth_token))
    return auth_token, bootstrapped.json()["organizations"][0]["id"]

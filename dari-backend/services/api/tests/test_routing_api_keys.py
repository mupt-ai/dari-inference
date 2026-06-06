from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap_org(client, *, token: str, subject: str, email: str) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email,
        display_name="Routing User",
    )
    bootstrapped = client.post("/v1/me/bootstrap", headers=_auth_headers(auth_token))
    return auth_token, bootstrapped.json()["organizations"][0]["id"]


def test_router_lifecycle_and_internal_resolve() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.user",
            subject="sup_routing_user",
            email="routing@example.test",
        )

        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Router client", "scopes": ["routing"]},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Production router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/routers/{created.json()['id']}",
            headers=_auth_headers(token),
        )
        resolved_after_delete = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert api_key.status_code == 201
    assert api_key.json()["scopes"] == ["routing"]
    assert created.status_code == 201
    assert created.json()["enabled_models"] == ["openai/gpt-4.1-mini"]
    assert listed.status_code == 200
    assert listed.json()["routers"][0]["id"] == created.json()["id"]
    assert resolved.status_code == 200
    assert resolved.json() == {
        "organization_id": organization_id,
        "enabled_models": ["openai/gpt-4.1-mini"],
        "provider_keys": {"openai": "sk-openai"},
    }
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert resolved_after_delete.status_code == 401


def test_internal_resolve_requires_routing_scope_and_router_org() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.scope_user",
            subject="sup_routing_scope_user",
            email="routing-scope@example.test",
        )
        other_token, other_organization_id = _bootstrap_org(
            client,
            token="header.routing.other_user",
            subject="sup_routing_other_user",
            email="routing-other@example.test",
        )
        platform_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Platform only", "scopes": ["platform"]},
        )
        other_routing_key = client.post(
            f"/v1/organizations/{other_organization_id}/api-keys",
            headers=_auth_headers(other_token),
            json={"label": "Other router client", "scopes": ["routing"]},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Scoped router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        resolved_with_platform_key = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": platform_key.json()["api_key"]},
        )
        resolved_with_other_org_key = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": other_routing_key.json()["api_key"]},
        )
        resolved_without_internal_token = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            json={"api_key": other_routing_key.json()["api_key"]},
        )

    assert platform_key.status_code == 201
    assert other_routing_key.status_code == 201
    assert created.status_code == 201
    assert resolved_with_platform_key.status_code == 401
    assert resolved_with_other_org_key.status_code == 401
    assert resolved_without_internal_token.status_code == 401


def test_router_update_preserves_blank_keys_and_removes_unused_providers() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.update_user",
            subject="sup_routing_update_user",
            email="routing-update@example.test",
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Router client", "scopes": ["routing"]},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Update router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-5",
                ],
                "provider_keys": {
                    "openai": "sk-openai-original",
                    "anthropic": "sk-anthropic-original",
                },
            },
        )
        preserved = client.put(
            f"/v1/organizations/{organization_id}/routers/{created.json()['id']}",
            headers=_auth_headers(token),
            json={
                "name": "Update router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "", "anthropic": ""},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert api_key.status_code == 201
    assert created.status_code == 201
    assert preserved.status_code == 200
    assert preserved.json()["providers"] == ["openai"]
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {"openai": "sk-openai-original"}

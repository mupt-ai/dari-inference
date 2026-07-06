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


def test_admin_router_model_catalog_controls_available_models() -> None:
    with build_test_client() as client:
        admin_token, organization_id = _bootstrap_org(
            client,
            token="header.routing.admin",
            subject="sup_routing_admin",
            email="avyay@mupt.ai",
        )
        initial = client.get(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
        )
        legacy_router = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(admin_token),
            json={
                "name": "Legacy Model Router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        updated = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": "openai/gpt-admin-router",
                        "provider": "openai",
                        "display_name": "gpt-admin-router",
                        "cost": {"input": 1.25, "output": 9.5},
                    }
                ]
            },
        )
        org_catalog = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog",
            headers=_auth_headers(admin_token),
        )
        pruned_legacy_router = client.get(
            f"/v1/organizations/{organization_id}/routers/{legacy_router.json()['id']}",
            headers=_auth_headers(admin_token),
        )
        old_model_rejected = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(admin_token),
            json={
                "name": "Old Model Router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(admin_token),
            json={"label": "Router client", "key_type": "routing"},
        )
        pruned_legacy_resolved = client.post(
            f"/internal/routing/routers/{legacy_router.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(admin_token),
            json={
                "name": "Admin Model Router",
                "enabled_models": ["openai/gpt-admin-router"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert initial.status_code == 200
    initial_openai_group = next(
        group for group in initial.json()["groups"] if group["provider"] == "openai"
    )
    assert any(
        model["id"] == "openai/gpt-5.5-pro" for model in initial_openai_group["models"]
    )
    assert legacy_router.status_code == 201
    assert updated.status_code == 200
    assert len(updated.json()["groups"]) == 1
    updated_group = updated.json()["groups"][0]
    assert updated_group["provider"] == "openai"
    assert updated_group["provider_label"] == "OpenAI"
    assert updated_group["supports_managed_key"] is True
    assert len(updated_group["models"]) == 1
    updated_model = updated_group["models"][0]
    assert updated_model["id"] == "openai/gpt-admin-router"
    assert updated_model["provider"] == "openai"
    assert updated_model["display_name"] == "gpt-admin-router"
    assert updated_model["cost"] == {"input": 1.25, "output": 9.5}
    assert org_catalog.status_code == 200
    assert org_catalog.json()["groups"] == updated.json()["groups"]
    assert pruned_legacy_router.status_code == 200
    assert pruned_legacy_router.json()["enabled_models"] == []
    assert pruned_legacy_router.json()["providers"] == []
    assert pruned_legacy_router.json()["provider_key_sources"] == {}
    assert pruned_legacy_resolved.status_code == 200
    assert pruned_legacy_resolved.json()["enabled_models"] == []
    assert pruned_legacy_resolved.json()["provider_keys"] == {}
    assert pruned_legacy_resolved.json()["provider_key_sources"] == {}
    assert old_model_rejected.status_code == 400
    assert "Unsupported routing model" in old_model_rejected.json()["detail"]
    assert created.status_code == 201
    assert created.json()["enabled_models"] == ["openai/gpt-admin-router"]
    assert resolved.status_code == 200
    assert resolved.json()["model_prices"] == {
        "openai/gpt-admin-router": {"input": 1.25, "output": 9.5}
    }


def test_admin_router_model_catalog_preserves_execution_metadata() -> None:
    model_id = "fireworks/deepseek-ai/DeepSeek-V4-Pro"
    with build_test_client() as client:
        admin_token, _organization_id = _bootstrap_org(
            client,
            token="header.routing.admin.metadata",
            subject="sup_routing_admin_metadata",
            email="avyay@mupt.ai",
        )
        seeded_update = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": model_id,
                        "provider": "fireworks",
                        "provider_label": "Fireworks Custom",
                        "display_name": "DeepSeek V4 Pro",
                        "supports_managed_key": False,
                        "cost": {"input": 1.74, "output": 3.48},
                    }
                ]
            },
        )
        updated = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": model_id,
                        "provider": "fireworks",
                        "display_name": "DeepSeek V4 Pro Updated",
                        "cost": {"input": 2.0, "output": 4.0},
                    }
                ]
            },
        )

    assert seeded_update.status_code == 200
    assert updated.status_code == 200
    group = updated.json()["groups"][0]
    model = group["models"][0]
    assert group["provider_label"] == "Fireworks Custom"
    assert group["supports_managed_key"] is False
    assert model["provider_label"] == "Fireworks Custom"
    assert model["supports_managed_key"] is False
    assert model["native_model_id"] == "accounts/fireworks/models/deepseek-v4-pro"
    assert model["base_url"] == "https://api.fireworks.ai/inference/v1"
    assert model["api"] == "openai-completions"
    assert model["context_window"] == 131000


def test_admin_router_model_catalog_requires_fireworks_native_model_id() -> None:
    with build_test_client() as client:
        admin_token, _organization_id = _bootstrap_org(
            client,
            token="header.routing.admin.fireworks.native",
            subject="sup_routing_admin_fireworks_native",
            email="avyay@mupt.ai",
        )
        rejected = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": "fireworks/acme/New-Model",
                        "provider": "fireworks",
                        "display_name": "New Fireworks Model",
                        "cost": {"input": 0.3, "output": 1.2},
                    }
                ]
            },
        )

    assert rejected.status_code == 400
    assert "missing native_model_id" in rejected.json()["detail"]

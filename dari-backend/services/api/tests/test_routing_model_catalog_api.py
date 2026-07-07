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
                        "cost": {
                            "input": 1.25,
                            "output": 9.5,
                            "cached_input": 0.25,
                            "cache_write": 0.75,
                        },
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
    assert updated_group["custom"] is False
    assert len(updated_group["models"]) == 1
    updated_model = updated_group["models"][0]
    assert updated_model["id"] == "openai/gpt-admin-router"
    assert updated_model["provider"] == "openai"
    assert updated_model["display_name"] == "gpt-admin-router"
    assert updated_model["cost"] == {
        "input": 1.25,
        "output": 9.5,
        "cached_input": 0.25,
        "cache_write": 0.75,
    }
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
        "openai/gpt-admin-router": {
            "input": 1.25,
            "output": 9.5,
            "cached_input": 0.25,
            "cache_write": 0.75,
        }
    }


def test_org_custom_router_model_catalog_is_scoped() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.custom",
            subject="sup_routing_custom",
            email="routing-custom@example.test",
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
            json={"name": "ACME_API_KEY", "value": "sk-acme"},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom",
            headers=_auth_headers(token),
            json={
                "id": "acme/qwen3-coder",
                "provider": "acme",
                "provider_label": "ACME Models",
                "display_name": "Qwen3 Coder",
                "native_model_id": "Qwen/Qwen3-Coder",
                "base_url": "https://llm.acme.example/v1",
                "credential_id": credential.json()["id"],
                "context_window": 262000,
                "cost": {
                    "input": 0.2,
                    "output": 0.8,
                    "cached_input": 0.05,
                    "cache_write": 0.1,
                },
            },
        )
        updated = client.post(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom",
            headers=_auth_headers(token),
            json={
                "id": "acme/qwen3-coder",
                "provider": "acme",
                "provider_label": "ACME Models",
                "display_name": "Qwen3 Coder Updated",
                "native_model_id": "Qwen/Qwen3-Coder",
                "base_url": "https://llm.acme.example/v1",
                "credential_id": credential.json()["id"],
                "cost": {"input": 0.3, "output": 0.9},
            },
        )
        http_rejected = client.post(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom",
            headers=_auth_headers(token),
            json={
                "id": "acme/http-model",
                "provider": "acme",
                "display_name": "HTTP Model",
                "native_model_id": "http-model",
                "base_url": "http://llm.acme.example/v1",
                "credential_id": credential.json()["id"],
                "cost": {"input": 0.2, "output": 0.8},
            },
        )
        managed_rejected = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Managed Custom Router",
                "enabled_models": ["acme/qwen3-coder"],
                "provider_key_sources": {"acme": "managed"},
            },
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Custom router", "key_type": "routing"},
        )
        router = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Custom Router",
                "enabled_models": ["acme/qwen3-coder"],
                "provider_key_sources": {"acme": "user"},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{router.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )
        catalog = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog",
            headers=_auth_headers(token),
        )
        delete_referenced_credential = client.delete(
            f"/v1/organizations/{organization_id}/credentials/ACME_API_KEY",
            headers=_auth_headers(token),
        )

    assert credential.status_code == 201
    assert created.status_code == 200
    assert created.json()["custom"] is True
    assert created.json()["supports_managed_key"] is False
    assert created.json()["credential_id"] == credential.json()["id"]
    assert created.json()["context_window"] == 262000
    assert created.json()["cost"] == {
        "input": 0.2,
        "output": 0.8,
        "cached_input": 0.05,
        "cache_write": 0.1,
    }
    assert updated.status_code == 200
    assert updated.json()["display_name"] == "Qwen3 Coder Updated"
    assert updated.json()["context_window"] == 262000
    assert updated.json()["cost"] == {
        "input": 0.3,
        "output": 0.9,
        "cached_input": 0.05,
        "cache_write": 0.1,
    }
    assert http_rejected.status_code == 400
    assert "HTTPS URL" in http_rejected.json()["detail"]
    assert managed_rejected.status_code == 400
    assert "Acme" in managed_rejected.json()["detail"]
    assert router.status_code == 201
    assert router.json()["provider_key_sources"] == {"acme": "user"}
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {"acme": "sk-acme"}
    assert resolved.json()["provider_key_sources"] == {"acme": "user"}
    assert resolved.json()["credit_exhausted"] is False
    assert delete_referenced_credential.status_code == 400
    assert (
        "used by custom router provider"
        in delete_referenced_credential.json()["detail"]
    )
    assert resolved.json()["model_configs"] == {
        "acme/qwen3-coder": {
            "provider": "acme",
            "native_model_id": "Qwen/Qwen3-Coder",
            "api": "openai-completions",
            "base_url": "https://llm.acme.example/v1",
            "context_window": 262000,
            "cost": {
                "input": 0.3,
                "output": 0.9,
                "cached_input": 0.05,
                "cache_write": 0.1,
            },
            "supports_managed_key": False,
        }
    }
    acme_group = next(
        group for group in catalog.json()["groups"] if group["provider"] == "acme"
    )
    assert acme_group["provider_label"] == "ACME Models"
    assert acme_group["custom"] is True
    assert acme_group["models"][0]["id"] == "acme/qwen3-coder"


def test_delete_org_custom_router_model_prunes_routers() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing_custom_delete.signature",
            subject="sup_routing_custom_delete",
            email="routing-custom-delete@example.test",
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
            json={"name": "ACME_DELETE_API_KEY", "value": "sk-acme-delete"},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom",
            headers=_auth_headers(token),
            json={
                "id": "acme/qwen3-delete",
                "provider": "acme",
                "display_name": "Qwen3 Delete",
                "native_model_id": "Qwen/Qwen3-Delete",
                "base_url": "https://llm.acme.example/v1",
                "credential_id": credential.json()["id"],
                "cost": {"input": 0.2, "output": 0.8},
            },
        )
        router = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Custom Delete Router",
                "enabled_models": ["acme/qwen3-delete"],
                "provider_key_sources": {"acme": "user"},
            },
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom/acme/qwen3-delete",
            headers=_auth_headers(token),
        )
        catalog = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog",
            headers=_auth_headers(token),
        )
        pruned_router = client.get(
            f"/v1/organizations/{organization_id}/routers/{router.json()['id']}",
            headers=_auth_headers(token),
        )
        missing = client.delete(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom/acme/qwen3-delete",
            headers=_auth_headers(token),
        )

    assert created.status_code == 200
    assert router.status_code == 201
    assert deleted.status_code == 204
    assert all(group["provider"] != "acme" for group in catalog.json()["groups"])
    assert pruned_router.status_code == 200
    assert pruned_router.json()["enabled_models"] == []
    assert pruned_router.json()["providers"] == []
    assert pruned_router.json()["provider_key_sources"] == {}
    assert missing.status_code == 404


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
                        "cost": {
                            "input": 2.0,
                            "output": 4.0,
                            "cached_input": 0.4,
                            "cache_write": 1.2,
                        },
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
    assert model["cost"] == {
        "input": 2.0,
        "output": 4.0,
        "cached_input": 0.4,
        "cache_write": 1.2,
    }


def test_admin_router_model_catalog_preserves_omitted_cached_rates() -> None:
    model_id = "openai/gpt-4.1-mini"
    with build_test_client() as client:
        admin_token, _organization_id = _bootstrap_org(
            client,
            token="header.routing.admin.cached_rates",
            subject="sup_routing_admin_cached_rates",
            email="avyay@mupt.ai",
        )
        seeded = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": model_id,
                        "provider": "openai",
                        "display_name": "gpt-4.1-mini custom",
                        "cost": {
                            "input": 0.4,
                            "output": 1.6,
                            "cached_input": 0.12,
                            "cache_write": 0.34,
                        },
                    }
                ]
            },
        )
        preserved = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": model_id,
                        "provider": "openai",
                        "display_name": "gpt-4.1-mini updated",
                        "cost": {"input": 0.5, "output": 1.7},
                    }
                ]
            },
        )
        cleared = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": model_id,
                        "provider": "openai",
                        "display_name": "gpt-4.1-mini updated",
                        "cost": {
                            "input": 0.5,
                            "output": 1.7,
                            "cached_input": None,
                            "cache_write": None,
                        },
                    }
                ]
            },
        )

    assert seeded.status_code == 200
    assert preserved.status_code == 200
    assert preserved.json()["groups"][0]["models"][0]["cost"] == {
        "input": 0.5,
        "output": 1.7,
        "cached_input": 0.12,
        "cache_write": 0.34,
    }
    assert cleared.status_code == 200
    assert cleared.json()["groups"][0]["models"][0]["cost"] == {
        "input": 0.5,
        "output": 1.7,
        "cached_input": None,
        "cache_write": None,
    }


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


def test_admin_router_model_catalog_requires_unknown_provider_base_url() -> None:
    with build_test_client() as client:
        admin_token, _organization_id = _bootstrap_org(
            client,
            token="header.routing.admin.custom.baseurl",
            subject="sup_routing_admin_custom_baseurl",
            email="avyay@mupt.ai",
        )
        rejected = client.put(
            "/v1/admin/router-model-catalog",
            headers=_auth_headers(admin_token),
            json={
                "models": [
                    {
                        "id": "acme/qwen3-coder",
                        "provider": "acme",
                        "display_name": "Qwen3 Coder",
                        "cost": {"input": 0.3, "output": 1.2},
                    }
                ]
            },
        )

    assert rejected.status_code == 400
    assert "missing base_url" in rejected.json()["detail"]

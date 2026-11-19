from __future__ import annotations

from agent_host.application.routing_model_catalog import provider_for_model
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


def test_builtin_router_model_catalog_is_resolvable() -> None:
    with build_test_client() as client:
        admin_token, organization_id = _bootstrap_org(
            client,
            token="header.routing.admin",
            subject="sup_routing_admin",
            email="avyay@mupt.ai",
        )
        catalog = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog",
            params={"include_deprecated": "true"},
            headers=_auth_headers(admin_token),
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(admin_token),
            json={
                "name": "GPT-5.6 Router",
                "enabled_models": [
                    "openai/gpt-5.6-terra",
                    "anthropic/claude-opus-5-5",
                ],
                "model_thinking_levels": {
                    "openai/gpt-5.6-terra": ["medium", "high", "max"],
                    "anthropic/claude-opus-5-5": ["high"],
                },
                "fast_models": ["openai/gpt-5.6-terra"],
                "provider_keys": {
                    "openai": "sk-openai",
                    "anthropic": "sk-ant",
                },
            },
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(admin_token),
            json={"label": "Router client", "key_type": "routing"},
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert catalog.status_code == 200
    catalog_models = {
        model["id"]: model
        for group in catalog.json()["groups"]
        for model in group["models"]
        if model["provider"] == provider_for_model(model["id"])
    }
    model_ids = set(catalog_models)
    assert {
        "openai/gpt-6.2-astra",
        "openai/gpt-6-astra",
        "openai/gpt-6.2-sol",
        "openai/gpt-6.1-sol",
        "openai/gpt-6-luna",
        "openai/gpt-5.6-sol",
        "openai/gpt-5.6-terra",
        "openai/gpt-5.6-luna",
        "anthropic/claude-fable-5-1",
        "anthropic/claude-fable-5",
        "anthropic/claude-sonnet-5",
        "anthropic/claude-opus-5-5",
        "anthropic/claude-opus-5",
        "meta/muse-spark-1.3",
        "zai-org/GLM-5.3-Flash",
        "zai-org/GLM-5.3",
    } <= model_ids
    assert {
        "openai/gpt-5.5-pro",
        "openai/o3",
        "openai/o4-mini",
        "openai/gpt-5.4-mini",
        "openai/gpt-5.4-nano",
        "fireworks/nvidia/Nemotron-120B-A12B",
    }.isdisjoint(model_ids)
    assert all(model["context_window"] is not None for model in catalog_models.values())
    assert catalog_models["openai/gpt-5.6-sol"]["default_thinking_level"] == "medium"
    reasoning_levels = ["low", "medium", "high", "xhigh", "max"]
    for model_id, native_model_id, thinking_levels in (
        ("openai/gpt-6.2-sol", "gpt-6.2-sol", reasoning_levels),
        ("openai/gpt-6.1-sol", "gpt-6.1-sol", ["off", *reasoning_levels]),
        ("openai/gpt-6-sol", "gpt-6-sol", ["off", *reasoning_levels]),
        ("openai/gpt-6-luna", "gpt-6-luna", ["off", *reasoning_levels]),
    ):
        model = catalog_models[model_id]
        assert model["native_model_id"] == native_model_id
        assert model["context_window"] == 1_050_000
        assert model["standard_context_limit"] == 272_000
        assert model["max_output_tokens"] == 128_000
        assert model["supported_thinking_levels"] == thinking_levels
        assert model["default_thinking_level"] == "medium"
        assert model["supports_managed_key"] is True
        assert model["supports_fast_mode"] is True
    assert catalog_models["openai/gpt-6-astra"]["supported_thinking_levels"] == [
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]
    assert catalog_models["openai/gpt-6-astra"]["supports_fast_mode"] is True
    assert catalog_models["openai/gpt-6-astra"]["fast_mode_cost"] == {
        "input": 20.0,
        "output": 100.0,
        "cached_input": 2.0,
        "cache_write": 25.0,
        "tiers": [{"input_tokens_above": 272000, "input": 40.0, "output": 150.0, "cached_input": 4.0, "cache_write": 50.0}],
    }
    assert (
        catalog_models["anthropic/claude-fable-5-1"]["default_thinking_level"] == "high"
    )
    assert catalog_models["anthropic/claude-fable-5-1"]["cost"]["cached_input"] == 0.25
    assert catalog_models["anthropic/claude-fable-5"]["deprecated"] is True
    assert catalog_models["zai-org/GLM-5.2"]["default_thinking_level"] == "max"
    assert catalog_models["zai-org/GLM-5.2"]["default_provider"] == "fireworks"
    assert catalog_models["zai-org/GLM-5.3"]["default_provider"] == "fireworks"
    assert catalog_models["zai-org/GLM-5.3"]["supports_managed_key"] is True
    assert catalog_models["zai-org/GLM-5.3-Flash"]["default_provider"] == "fireworks"
    assert catalog_models["zai-org/GLM-5.3-Flash"]["supports_managed_key"] is True
    assert catalog_models["meta/muse-spark-1.3"] == {
        "id": "meta/muse-spark-1.3",
        "provider": "meta",
        "default_provider": "meta",
        "provider_label": "Meta",
        "display_name": "Muse Spark 1.3",
        "deprecated": False,
        "native_model_id": "muse-spark-1.3",
        "base_url": "https://api.meta.ai/v1",
        "credential_id": None,
        "api": "openai-responses",
        "context_window": 1_048_576,
        "standard_context_limit": None,
        "max_output_tokens": 131_072,
        "supported_thinking_levels": [
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
            "max",
        ],
        "default_thinking_level": "medium",
        "average_output_tokens": {
            "minimal": 193,
            "low": 300,
            "medium": 400,
            "high": 578,
            "xhigh": 771,
            "max": 1028,
        },
        "supports_fast_mode": False,
        "supports_managed_key": True,
        "cost": {
            "input": 1.25,
            "output": 4.25,
            "cached_input": 0.15,
            "cache_write": 0.0,
        },
        "fast_mode_cost": None,
        "custom": False,
    }
    assert catalog_models["meta/muse-spark-1.2"]["deprecated"] is True
    assert catalog_models["openai/gpt-5.6-sol"]["average_output_tokens"] == {
        "off": 99,
        "low": 230,
        "medium": 340,
        "high": 480,
        "xhigh": 700,
        "max": 840,
    }
    assert catalog_models["openai/gpt-5.6-terra"]["supports_fast_mode"] is True
    assert catalog_models["openai/gpt-5.6-terra"]["fast_mode_cost"] == {
        "input": 4.0,
        "output": 24.0,
        "cached_input": 0.4,
        "cache_write": 5.0,
        "tiers": [{"input_tokens_above": 272000, "input": 8.0, "output": 36.0, "cached_input": 0.8, "cache_write": 10.0}],
    }
    assert created.status_code == 201
    assert created.json()["fast_models"] == ["openai/gpt-5.6-terra"]
    assert resolved.status_code == 200
    assert resolved.json()["model_thinking_levels"] == {
        "openai/gpt-5.6-terra": ["medium", "high", "max"],
        "anthropic/claude-opus-5-5": ["high"],
    }
    assert resolved.json()["fast_models"] == ["openai/gpt-5.6-terra"]
    assert resolved.json()["model_prices"]["openai/gpt-5.6-terra"] == {
        "input": 4.0,
        "output": 24.0,
        "cached_input": 0.4,
        "cache_write": 5.0,
        "tiers": [{"input_tokens_above": 272000, "input": 8.0, "output": 36.0, "cached_input": 0.8, "cache_write": 10.0}],
    }
    terra = resolved.json()["model_configs"]["openai/gpt-5.6-terra"]
    assert terra["native_model_id"] == "gpt-5.6-terra"
    assert terra["context_window"] == 1_050_000
    assert terra["supported_thinking_levels"] == [
        "off",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]
    assert terra["default_thinking_level"] == "medium"
    assert terra["average_output_tokens"] == {
        "off": 99,
        "low": 240,
        "medium": 380,
        "high": 560,
        "xhigh": 800,
        "max": 950,
    }
    assert terra["fast_mode"] is True
    assert terra["fast_mode_cost"] == {
        "input": 4.0,
        "output": 24.0,
        "cached_input": 0.4,
        "cache_write": 5.0,
        "tiers": [{"input_tokens_above": 272000, "input": 8.0, "output": 36.0, "cached_input": 0.8, "cache_write": 10.0}],
    }
    opus = resolved.json()["model_configs"]["anthropic/claude-opus-5-5"]
    assert opus["provider"] == "anthropic"
    assert opus["native_model_id"] == "claude-opus-5-5"
    assert opus["api"] == "anthropic-messages"
    assert opus["base_url"] == "https://api.anthropic.com"
    assert opus["context_window"] == 1_000_000
    assert opus["max_output_tokens"] == 128_000
    assert opus["supported_thinking_levels"] == [
        "off",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ]
    assert opus["default_thinking_level"] == "high"
    assert opus["average_output_tokens"] == catalog_models["anthropic/claude-opus-5-5"][
        "average_output_tokens"
    ]
    assert opus["fast_mode"] is False
    assert catalog_models["anthropic/claude-opus-5-5"]["supports_fast_mode"] is True
    assert resolved.json()["model_prices"]["anthropic/claude-opus-5-5"] == {
        "input": 4.0,
        "output": 20.0,
        "cached_input": 0.2,
        "cache_write": 5.0,
    }


def test_org_router_model_catalog_hides_deprecated_by_default() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.deprecated",
            subject="sup_routing_deprecated",
            email="routing-deprecated@example.test",
        )
        catalog = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog",
            headers=_auth_headers(token),
        )
        catalog_with_deprecated = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog"
            "?include_deprecated=true",
            headers=_auth_headers(token),
        )

    model_ids = {
        model["id"] for group in catalog.json()["groups"] for model in group["models"]
    }
    assert "anthropic/claude-fable-5" not in model_ids
    assert "anthropic/claude-opus-5" not in model_ids
    assert "openai/gpt-5.6-sol" not in model_ids
    assert "openai/gpt-6-sol" not in model_ids
    assert "openai/gpt-5.6-luna" not in model_ids
    assert "anthropic/claude-haiku-4-5" not in model_ids
    assert "zai-org/GLM-5.2" not in model_ids
    assert "deepseek-ai/DeepSeek-V4-Flash-0731" not in model_ids
    assert "deepseek-ai/DeepSeek-V4-Pro-0813" not in model_ids
    assert "xai/grok-4.6" not in model_ids
    assert "anthropic/claude-fable-5-1" not in model_ids
    assert "anthropic/claude-fable-5-2" in model_ids
    assert "deepseek-ai/DeepSeek-V4.1-Flash" not in model_ids
    assert "deepseek-ai/DeepSeek-V4.1-Flash-1017" in model_ids
    assert "xai/grok-4.7" in model_ids
    assert "google/gemini-4-neon" in model_ids
    assert "google/gemini-4-hydrogen" in model_ids
    assert "google/gemini-3.8-flash" in model_ids
    assert "moonshotai/Kimi-K3" not in model_ids
    assert "moonshotai/Kimi-K3.1-Pro" in model_ids
    assert "meta/muse-spark-open" in model_ids
    assert "openai/gpt-6-astra" not in model_ids
    assert "openai/gpt-6.1-sol" not in model_ids
    assert "openai/gpt-6.2-astra" in model_ids
    assert "openai/gpt-6.2-sol" in model_ids
    # DeepSeek V4.1 Flash 1017 runs on Dari's managed Fireworks key.
    managed_deepseek = [
        model
        for group in catalog.json()["groups"]
        if group["supports_managed_key"]
        for model in group["models"]
        if model["id"] == "deepseek-ai/DeepSeek-V4.1-Flash-1017"
        and model["supports_managed_key"]
    ]
    assert managed_deepseek
    assert managed_deepseek[0]["default_provider"] == "fireworks"

    model_ids_with_deprecated = {
        model["id"]
        for group in catalog_with_deprecated.json()["groups"]
        for model in group["models"]
    }
    assert "anthropic/claude-fable-5" in model_ids_with_deprecated
    assert "anthropic/claude-fable-5-1" in model_ids_with_deprecated
    assert "anthropic/claude-opus-5" in model_ids_with_deprecated
    assert "openai/gpt-5.6-sol" in model_ids_with_deprecated
    assert "openai/gpt-6-sol" in model_ids_with_deprecated
    assert "openai/gpt-5.6-luna" in model_ids_with_deprecated
    assert "anthropic/claude-haiku-4-5" in model_ids_with_deprecated
    assert "zai-org/GLM-5.2" in model_ids_with_deprecated
    assert "deepseek-ai/DeepSeek-V4-Flash-0731" in model_ids_with_deprecated
    assert "deepseek-ai/DeepSeek-V4.1-Flash" in model_ids_with_deprecated
    assert "deepseek-ai/DeepSeek-V4.1-Flash-1017" in model_ids_with_deprecated
    assert "deepseek-ai/DeepSeek-V4-Pro-0813" in model_ids_with_deprecated
    assert "xai/grok-4.6" in model_ids_with_deprecated
    assert "moonshotai/Kimi-K3" in model_ids_with_deprecated
    assert "openai/gpt-6-astra" in model_ids_with_deprecated
    assert "openai/gpt-6.1-sol" in model_ids_with_deprecated


def test_org_router_model_suggestions_are_shared_and_hide_deprecated() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.suggestions",
            subject="sup_routing_suggestions",
            email="routing-suggestions@example.test",
        )
        suggestions = client.get(
            f"/v1/organizations/{organization_id}/routers/model-suggestions",
            headers=_auth_headers(token),
        )

    assert suggestions.status_code == 200
    by_id = {item["id"]: item for item in suggestions.json()["suggestions"]}
    assert set(by_id) == {"default", "codex", "claude", "muse"}
    default_ids = [
        "openai/gpt-6.2-sol",
        "openai/gpt-6-luna",
    ]
    assert by_id["default"]["model_ids"] == default_ids
    assert list(by_id["default"]["models"]) == default_ids
    assert list(by_id["codex"]["models"]) == [
        "openai/gpt-6.2-sol",
        "openai/gpt-6.1-terra",
        "openai/gpt-6-luna",
    ]
    claude_ids = [
        "anthropic/claude-fable-5-2",
        "anthropic/claude-opus-5-5",
        "anthropic/claude-sonnet-5-5",
        "anthropic/claude-haiku-5-5",
    ]
    assert by_id["claude"]["model_ids"] == claude_ids
    assert list(by_id["claude"]["models"]) == claude_ids
    assert by_id["claude"]["models"]["anthropic/claude-opus-5-5"] == ["high", "low"]
    assert all("eval_ids" not in suggestion for suggestion in by_id.values())
    for item in by_id.values():
        assert "anthropic/claude-fable-5" not in item["models"]
        assert "xai/grok-4.6" not in item["models"]


def test_org_custom_router_model_catalog_is_scoped() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.custom",
            subject="sup_routing_custom",
            email="routing-custom@example.test",
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(token),
            json={
                "label": "Acme",
                "provider": "acme",
                "auth": {"type": "api_key", "api_key": "sk-acme"},
            },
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
                "context_window": 262000,
                "cost": {"input": 0.3, "output": 0.9},
            },
        )
        missing_context_rejected = client.post(
            f"/v1/organizations/{organization_id}/routers/model-catalog/custom",
            headers=_auth_headers(token),
            json={
                "id": "acme/missing-context",
                "provider": "acme",
                "display_name": "Missing Context",
                "native_model_id": "missing-context",
                "base_url": "https://llm.acme.example/v1",
                "credential_id": credential.json()["id"],
                "cost": {"input": 0.2, "output": 0.8},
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
                "context_window": 128000,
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
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/"
            f"{credential.json()['id']}",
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
    assert missing_context_rejected.status_code == 422
    assert missing_context_rejected.json()["detail"] == "Request validation failed"
    assert http_rejected.status_code == 400
    assert "HTTPS URL" in http_rejected.json()["detail"]
    assert managed_rejected.status_code == 400
    assert "Acme" in managed_rejected.json()["detail"]
    assert router.status_code == 201
    assert router.json()["provider_key_sources"] == {"acme": "user"}
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {"acme": "sk-acme"}
    assert resolved.json()["provider_key_sources"] == {"acme": "user"}
    # No credits yet: user-key routers are gated like managed ones.
    assert resolved.json()["credit_exhausted"] is True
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
            "standard_context_limit": None,
            "supported_thinking_levels": None,
            "default_thinking_level": None,
            "average_output_tokens": None,
            "cost": {
                "input": 0.3,
                "output": 0.9,
                "cached_input": 0.05,
                "cache_write": 0.1,
            },
            "supports_managed_key": False,
            "fast_mode": False,
            "fast_mode_cost": None,
        }
    }
    acme_group = next(
        group for group in catalog.json()["groups"] if group["provider"] == "acme"
    )
    assert acme_group["provider_label"] == "ACME Models"
    assert acme_group["custom"] is True
    assert acme_group["models"][0]["id"] == "acme/qwen3-coder"
    assert acme_group["models"][0]["average_output_tokens"] is None


def test_delete_org_custom_router_model_prunes_routers() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing_custom_delete.signature",
            subject="sup_routing_custom_delete",
            email="routing-custom-delete@example.test",
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(token),
            json={
                "label": "Acme Delete",
                "provider": "acme",
                "auth": {"type": "api_key", "api_key": "sk-acme-delete"},
            },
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
                "context_window": 128000,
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

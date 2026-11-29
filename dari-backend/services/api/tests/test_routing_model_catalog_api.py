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
    assert "google/gemini-3.8-flash" not in model_ids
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
    # Every offering names who made the model, not who serves it.
    makers = {
        model["id"]: model["maker"]
        for group in catalog.json()["groups"]
        for model in group["models"]
    }
    assert makers["deepseek-ai/DeepSeek-V4.1-Flash-1017"] == "DeepSeek"
    assert makers["moonshotai/Kimi-K3.1-Pro"] == "Moonshot AI"
    assert makers["anthropic/claude-fable-5-2"] == "Anthropic"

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
    # A custom model defaults to its own key; no saved router key is needed.
    assert router.json()["model_sources"] == {"acme/qwen3-delete": ["key"]}
    assert deleted.status_code == 204
    assert all(group["provider"] != "acme" for group in catalog.json()["groups"])
    assert pruned_router.status_code == 200
    assert pruned_router.json()["enabled_models"] == []
    assert pruned_router.json()["providers"] == []
    assert missing.status_code == 404

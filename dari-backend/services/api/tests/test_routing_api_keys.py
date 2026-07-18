from __future__ import annotations

import asyncio
from decimal import Decimal

from sqlalchemy import select

from agent_host.db import CostEvent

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

        catalog = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog",
            headers=_auth_headers(token),
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Router client", "key_type": "routing"},
        )
        eval_card = client.post(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            json={
                "name": "Router Benchmark",
                "description": "Imported by a router.",
                "scores": [
                    {
                        "model_id": "openai/gpt-4.1-mini",
                        "score": 91,
                        "notes": "internal QA",
                    },
                    {
                        "model_id": "anthropic/claude-sonnet-4-6",
                        "score": 84,
                        "notes": "alternate candidate",
                    },
                ],
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Production router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "model_thinking_levels": {"openai/gpt-4.1-mini": ["off"]},
                "provider_keys": {"openai": "sk-openai"},
                "eval_ids": [eval_card.json()["id"]],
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
        resolved_for_agent = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"organization_id": organization_id},
        )
        missing_resolve_identity = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={},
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

    assert catalog.status_code == 200
    openai_group = next(
        group for group in catalog.json()["groups"] if group["provider"] == "openai"
    )
    assert any(
        model["id"] == "openai/gpt-5.6-terra" for model in openai_group["models"]
    )
    assert api_key.status_code == 201
    assert api_key.json()["key_type"] == "routing"
    assert api_key.json()["attributed_to_user_id"] is not None
    assert "scopes" not in api_key.json()
    assert eval_card.status_code == 201
    assert eval_card.json()["row_count"] == 2
    assert created.status_code == 201
    assert created.json()["enabled_models"] == ["openai/gpt-4.1-mini"]
    assert created.json()["provider_key_sources"] == {"openai": "user"}
    assert created.json()["evals"][0]["name"] == "Router Benchmark"
    assert created.json()["evals"][0]["row_count"] == 2
    assert listed.status_code == 200
    assert listed.json()["routers"][0]["id"] == created.json()["id"]
    assert resolved.status_code == 200
    assert resolved.json() == {
        "organization_id": organization_id,
        "api_key_id": api_key.json()["id"],
        "attributed_user_id": api_key.json()["attributed_to_user_id"],
        "enabled_models": ["openai/gpt-4.1-mini"],
        "provider_keys": {"openai": "sk-openai"},
        "provider_key_sources": {"openai": "user"},
        "zdr": False,
        "speculative_routing": True,
        "primary_retries": 1,
        "model_fallback_enabled": True,
        "fallback_requires_different_provider": True,
        "credit_exhausted": False,
        "routing_strategy": "slm",
        "heuristic_config": None,
        "custom_config": None,
        "model_thinking_levels": {"openai/gpt-4.1-mini": ["off"]},
        "fast_models": [],
        "model_prices": {
            "openai/gpt-4.1-mini": {
                "input": 0.4,
                "output": 1.6,
                "cached_input": 0.1,
                "cache_write": 0.0,
            }
        },
        "model_configs": {
            "openai/gpt-4.1-mini": {
                "provider": "openai",
                "native_model_id": "gpt-4.1-mini",
                "api": "openai-responses",
                "base_url": "https://api.openai.com/v1",
                "context_window": 1_047_576,
                "supported_thinking_levels": ["off"],
                "default_thinking_level": "off",
                "average_output_tokens": {"off": 99},
                "cost": {
                    "input": 0.4,
                    "output": 1.6,
                    "cached_input": 0.1,
                    "cache_write": 0.0,
                },
                "supports_managed_key": True,
                "fast_mode": False,
                "fast_mode_cost": None,
            }
        },
        "evals": [
            {
                "id": eval_card.json()["id"],
                "name": "Router Benchmark",
                "description": "Imported by a router.",
                "min_score": 0.0,
                "max_score": 100.0,
                "scores": [
                    {
                        "model_id": "openai/gpt-4.1-mini",
                        "score": 91.0,
                        "notes": "internal QA",
                        "thinking_level": None,
                    }
                ],
            }
        ],
        "prefix_hits": [],
    }
    assert resolved_for_agent.status_code == 200
    assert resolved_for_agent.json() == {
        **resolved.json(),
        "api_key_id": None,
        "attributed_user_id": None,
    }
    assert missing_resolve_identity.status_code == 400
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert resolved_after_delete.status_code == 401


def test_router_management_accepts_platform_api_key() -> None:
    headers = _auth_headers("platform-router-key")
    with build_test_client() as client:
        catalog = client.get(
            "/v1/organizations/current/routers/model-catalog", headers=headers
        )
        created = client.post(
            "/v1/organizations/current/routers",
            headers=headers,
            json={
                "name": "API key router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_key_sources": {"openai": "managed"},
            },
        )
        assert created.status_code == 201
        router_id = created.json()["id"]
        listed = client.get("/v1/organizations/current/routers", headers=headers)
        fetched = client.get(
            f"/v1/organizations/current/routers/{router_id}", headers=headers
        )
        updated = client.put(
            f"/v1/organizations/current/routers/{router_id}",
            headers=headers,
            json={
                "name": "API key router renamed",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_key_sources": {"openai": "managed"},
            },
        )
        deleted = client.delete(
            f"/v1/organizations/current/routers/{router_id}", headers=headers
        )

    assert catalog.status_code == 200
    assert any(group["provider"] == "openai" for group in catalog.json()["groups"])
    assert created.json()["provider_key_sources"] == {"openai": "managed"}
    assert listed.status_code == 200
    assert listed.json()["routers"][0]["id"] == router_id
    assert fetched.status_code == 200
    assert fetched.json()["id"] == router_id
    assert updated.status_code == 200
    assert updated.json()["name"] == "API key router renamed"
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None


def test_router_create_reuses_existing_organization_credential() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.existing_credential",
            subject="sup_routing_existing_credential",
            email="routing-existing-credential@example.test",
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
            json={"name": "OPENAI_API_KEY", "value": "sk-existing-openai"},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Existing credential router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_credential_ids": {
                    "openai": credential.json()["id"],
                },
                "provider_key_sources": {"openai": "user"},
            },
        )
        updated = client.put(
            f"/v1/organizations/{organization_id}/routers/{created.json()['id']}",
            headers=_auth_headers(token),
            json={
                "name": "Existing credential router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_credential_ids": {
                    "openai": credential.json()["id"],
                },
                "provider_key_sources": {"openai": "user"},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"organization_id": organization_id},
        )
        rotated = client.put(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(token),
            json={"value": "sk-rotated-openai"},
        )
        resolved_after_rotation = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"organization_id": organization_id},
        )
        credentials = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
        )
        removed = client.delete(
            f"/v1/organizations/{organization_id}/credentials/OPENAI_API_KEY",
            headers=_auth_headers(token),
        )
        resolved_after_removal = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"organization_id": organization_id},
        )

    assert credential.status_code == 201
    assert created.status_code == 201
    assert created.json()["provider_key_sources"] == {"openai": "user"}
    assert created.json()["provider_credential_ids"] == {
        "openai": credential.json()["id"]
    }
    assert updated.status_code == 200
    assert updated.json()["provider_credential_ids"] == {
        "openai": credential.json()["id"]
    }
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {"openai": "sk-existing-openai"}
    assert rotated.status_code == 200
    assert resolved_after_rotation.status_code == 200
    assert resolved_after_rotation.json()["provider_keys"] == {
        "openai": "sk-rotated-openai"
    }
    assert credentials.status_code == 200
    assert credentials.json()["credentials"][0]["last_used_at"] is not None
    assert removed.status_code == 200
    assert resolved_after_removal.status_code == 503
    assert resolved_after_removal.json()["detail"] == (
        "Selected credential is unavailable for this organization."
    )


def test_router_heuristic_strategy_round_trip() -> None:
    canonical_config = {
        "performance_weight": 0.6,
        "price_weight": 0.4,
    }
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.heuristic_user",
            subject="sup_routing_heuristic_user",
            email="routing-heuristic@example.test",
        )
        eval_card = client.post(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            json={
                "name": "Heuristic Benchmark",
                "scores": [
                    {"model_id": "openai/gpt-4.1-mini", "score": 62},
                    {"model_id": "anthropic/claude-sonnet-4-6", "score": 81},
                ],
            },
        )
        eval_id = eval_card.json()["id"]
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Heuristic router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-6",
                ],
                "provider_keys": {
                    "openai": "sk-openai",
                    "anthropic": "sk-anthropic",
                },
                "eval_ids": [eval_id],
                "routing_strategy": "heuristic",
                "speculative_routing": True,
                "primary_retries": 2,
                "model_fallback_enabled": False,
                "fallback_requires_different_provider": False,
                "heuristic_config": {
                    "performance_weight": 0.6,
                    "price_weight": 0.4,
                    "eval_weights": {eval_id: 1.0},
                },
            },
        )
        router_id = created.json()["id"]
        fetched = client.get(
            f"/v1/organizations/{organization_id}/routers/{router_id}",
            headers=_auth_headers(token),
        )
        resolved = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"organization_id": organization_id},
        )
        invalid_weights = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Broken heuristic router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
                "eval_ids": [eval_id],
                "routing_strategy": "heuristic",
                "heuristic_config": {
                    "performance_weight": 0.6,
                    "price_weight": 0.6,
                    "eval_weights": {eval_id: 1.0},
                },
            },
        )
        switched = client.put(
            f"/v1/organizations/{organization_id}/routers/{router_id}",
            headers=_auth_headers(token),
            json={
                "name": "Heuristic router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-6",
                ],
                "provider_keys": {},
                "eval_ids": [eval_id],
                "routing_strategy": "slm",
            },
        )
        switched_to_disabled_heuristic = client.put(
            f"/v1/organizations/{organization_id}/routers/{router_id}",
            headers=_auth_headers(token),
            json={
                "name": "Heuristic router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-6",
                ],
                "provider_keys": {},
                "eval_ids": [eval_id],
                "routing_strategy": "heuristic",
                "speculative_routing": False,
                "heuristic_config": {
                    "performance_weight": 0.6,
                    "price_weight": 0.4,
                    "eval_weights": {eval_id: 1.0},
                },
            },
        )
        disabled_switch_back = client.put(
            f"/v1/organizations/{organization_id}/routers/{router_id}",
            headers=_auth_headers(token),
            json={
                "name": "Heuristic router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-6",
                ],
                "provider_keys": {},
                "eval_ids": [eval_id],
                "routing_strategy": "slm",
            },
        )

    assert created.status_code == 201
    assert created.json()["routing_strategy"] == "heuristic"
    assert created.json()["speculative_routing"] is False
    assert created.json()["primary_retries"] == 2
    assert created.json()["model_fallback_enabled"] is False
    assert created.json()["fallback_requires_different_provider"] is False
    assert created.json()["heuristic_config"] == {
        **canonical_config,
        "eval_weights": {eval_id: 1.0},
    }
    assert fetched.status_code == 200
    assert fetched.json()["heuristic_config"] == created.json()["heuristic_config"]
    assert resolved.status_code == 200
    assert resolved.json()["routing_strategy"] == "heuristic"
    assert resolved.json()["speculative_routing"] is False
    assert resolved.json()["primary_retries"] == 2
    assert resolved.json()["model_fallback_enabled"] is False
    assert resolved.json()["fallback_requires_different_provider"] is False
    assert resolved.json()["heuristic_config"] == created.json()["heuristic_config"]
    assert resolved.json()["model_prices"]["anthropic/claude-sonnet-4-6"] == {
        "input": 3,
        "output": 15,
        "cached_input": 0.3,
        "cache_write": 3.75,
    }
    assert invalid_weights.status_code == 400
    assert "must sum to 1" in invalid_weights.json()["detail"]
    assert switched.status_code == 200
    assert switched.json()["routing_strategy"] == "slm"
    assert switched.json()["heuristic_config"] is None
    assert switched.json()["speculative_routing"] is True
    assert switched.json()["primary_retries"] == 2
    assert switched.json()["model_fallback_enabled"] is False
    assert switched.json()["fallback_requires_different_provider"] is False
    assert switched_to_disabled_heuristic.status_code == 200
    assert switched_to_disabled_heuristic.json()["routing_strategy"] == "heuristic"
    assert switched_to_disabled_heuristic.json()["speculative_routing"] is False
    assert disabled_switch_back.status_code == 200
    assert disabled_switch_back.json()["routing_strategy"] == "slm"
    assert disabled_switch_back.json()["speculative_routing"] is False


def test_router_custom_strategy_round_trip() -> None:
    input_config = {
        "rules": [
            {
                "when": "planning and architecture",
                "use": "anthropic/claude-sonnet-4-6",
                "thinking_level": "medium",
            },
            {
                "when": "implementation and refactors",
                "use": "openai/gpt-4.1-mini",
            },
        ],
        "default": "openai/gpt-4.1-mini",
    }
    canonical_config = {
        "rules": [
            {
                "when": "planning and architecture",
                "use": "anthropic/claude-sonnet-4-6",
                "thinking_level": "medium",
            },
            {
                "when": "implementation and refactors",
                "use": "openai/gpt-4.1-mini",
                "thinking_level": None,
            },
        ],
        "default": "openai/gpt-4.1-mini",
        "default_thinking_level": None,
    }
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.custom_user",
            subject="sup_routing_custom_user",
            email="routing-custom@example.test",
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Custom router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-6",
                ],
                "provider_keys": {
                    "openai": "sk-openai",
                    "anthropic": "sk-anthropic",
                },
                "routing_strategy": "custom",
                "custom_config": input_config,
            },
        )
        router_id = created.json()["id"]
        fetched = client.get(
            f"/v1/organizations/{organization_id}/routers/{router_id}",
            headers=_auth_headers(token),
        )
        resolved = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"organization_id": organization_id},
        )
        disabled_rule_model = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Broken custom router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
                "routing_strategy": "custom",
                "custom_config": {
                    "rules": [
                        {
                            "when": "planning",
                            "use": "anthropic/claude-sonnet-4-6",
                            "thinking_level": "medium",
                        }
                    ],
                },
            },
        )
        switched = client.put(
            f"/v1/organizations/{organization_id}/routers/{router_id}",
            headers=_auth_headers(token),
            json={
                "name": "Custom router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-6",
                ],
                "provider_keys": {},
                "routing_strategy": "slm",
            },
        )

    assert created.status_code == 201
    assert created.json()["routing_strategy"] == "custom"
    assert created.json()["custom_config"] == canonical_config
    assert created.json()["heuristic_config"] is None
    assert fetched.status_code == 200
    assert fetched.json()["custom_config"] == canonical_config
    assert resolved.status_code == 200
    assert resolved.json()["routing_strategy"] == "custom"
    assert resolved.json()["custom_config"] == canonical_config
    assert disabled_rule_model.status_code == 400
    assert "enabled models" in disabled_rule_model.json()["detail"]
    assert switched.status_code == 200
    assert switched.json()["routing_strategy"] == "slm"
    assert switched.json()["custom_config"] is None


def test_router_create_rejects_legacy_heuristic_price_weight_fields() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.legacy_heuristic_user",
            subject="sup_routing_legacy_heuristic_user",
            email="routing-legacy-heuristic@example.test",
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Legacy heuristic router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
                "routing_strategy": "heuristic",
                "heuristic_config": {
                    "performance_weight": 0.6,
                    "price_weight": 0.4,
                    "price_input_weight": 0.5,
                    "price_output_weight": 0.5,
                    "eval_weights": {},
                },
            },
        )

    assert created.status_code == 422
    assert created.json()["detail"] == "Request validation failed"
    errors = created.json()["errors"]
    assert {tuple(error["loc"]) for error in errors} == {
        ("body", "heuristic_config", "price_input_weight"),
        ("body", "heuristic_config", "price_output_weight"),
    }
    assert all(error["type"] == "extra_forbidden" for error in errors)


def test_router_create_rejects_misspelled_eval_import_field() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.eval_typo_user",
            subject="sup_routing_eval_typo_user",
            email="routing-eval-typo@example.test",
        )
        eval_card = client.post(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            json={
                "name": "Typo Benchmark",
                "scores": [{"model_id": "openai/gpt-4.1-mini", "score": 91}],
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Typo router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
                "eval_id": eval_card.json()["id"],
            },
        )

    assert eval_card.status_code == 201
    assert created.status_code == 422
    assert created.json()["detail"] == "Request validation failed"
    assert created.json()["errors"][0]["type"] == "extra_forbidden"
    assert created.json()["errors"][0]["loc"] == ["body", "eval_id"]


def test_router_can_use_managed_provider_keys() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.managed_user",
            subject="sup_routing_managed_user",
            email="routing-managed@example.test",
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Router client", "key_type": "routing"},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Managed router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {},
                "provider_key_sources": {"openai": "managed"},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert api_key.status_code == 201
    assert api_key.json()["attributed_to_user_id"] is not None
    assert created.status_code == 201
    assert created.json()["providers"] == ["openai"]
    assert created.json()["provider_key_sources"] == {"openai": "managed"}
    assert resolved.status_code == 200
    assert resolved.json() == {
        "organization_id": organization_id,
        "api_key_id": api_key.json()["id"],
        "attributed_user_id": api_key.json()["attributed_to_user_id"],
        "enabled_models": ["openai/gpt-4.1-mini"],
        "provider_keys": {"openai": "test-managed-openai-key"},
        "provider_key_sources": {"openai": "managed"},
        "zdr": False,
        "speculative_routing": True,
        "primary_retries": 1,
        "model_fallback_enabled": True,
        "fallback_requires_different_provider": True,
        "credit_exhausted": False,
        "routing_strategy": "slm",
        "heuristic_config": None,
        "custom_config": None,
        "model_thinking_levels": {"openai/gpt-4.1-mini": ["off"]},
        "fast_models": [],
        "model_prices": {
            "openai/gpt-4.1-mini": {
                "input": 0.4,
                "output": 1.6,
                "cached_input": 0.1,
                "cache_write": 0.0,
            }
        },
        "model_configs": {
            "openai/gpt-4.1-mini": {
                "provider": "openai",
                "native_model_id": "gpt-4.1-mini",
                "api": "openai-responses",
                "base_url": "https://api.openai.com/v1",
                "context_window": 1_047_576,
                "supported_thinking_levels": ["off"],
                "default_thinking_level": "off",
                "average_output_tokens": {"off": 99},
                "cost": {
                    "input": 0.4,
                    "output": 1.6,
                    "cached_input": 0.1,
                    "cache_write": 0.0,
                },
                "supports_managed_key": True,
                "fast_mode": False,
                "fast_mode_cost": None,
            }
        },
        "evals": [],
        "prefix_hits": [],
    }


def test_router_rejects_managed_source_with_provider_key() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.managed_conflict_user",
            subject="sup_routing_managed_conflict_user",
            email="routing-managed-conflict@example.test",
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Managed router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-user-openai"},
                "provider_key_sources": {"openai": "managed"},
            },
        )

    assert created.status_code == 400
    assert "must be omitted" in created.json()["detail"]


def test_managed_provider_keys_require_configured_managed_key() -> None:
    with build_test_client(openai_api_key=None) as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.missing_managed_user",
            subject="sup_routing_missing_managed_user",
            email="routing-missing-managed@example.test",
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Managed router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {},
                "provider_key_sources": {"openai": "managed"},
            },
        )

    assert created.status_code == 400
    assert "Dari-managed OpenAI" in created.json()["detail"]


def test_internal_resolve_requires_routing_key_and_router_org() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.key_user",
            subject="sup_routing_key_user",
            email="routing-key@example.test",
        )
        other_token, other_organization_id = _bootstrap_org(
            client,
            token="header.routing.other_user",
            subject="sup_routing_other_user",
            email="routing-other@example.test",
        )
        management_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Management only", "key_type": "management"},
        )
        other_routing_key = client.post(
            f"/v1/organizations/{other_organization_id}/api-keys",
            headers=_auth_headers(other_token),
            json={"label": "Other router client", "key_type": "routing"},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Routing key router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        resolved_with_management_key = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": management_key.json()["api_key"]},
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

    assert management_key.status_code == 201
    assert other_routing_key.status_code == 201
    assert created.status_code == 201
    assert resolved_with_management_key.status_code == 401
    assert resolved_with_other_org_key.status_code == 401
    assert resolved_without_internal_token.status_code == 401


def test_router_update_preserves_omitted_eval_ids_and_allows_explicit_clear() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.eval_update_user",
            subject="sup_routing_eval_update_user",
            email="routing-eval-update@example.test",
        )
        eval_card = client.post(
            f"/v1/organizations/{organization_id}/evals",
            headers=_auth_headers(token),
            json={
                "name": "Router Update Benchmark",
                "scores": [{"model_id": "openai/gpt-4.1-mini", "score": 91}],
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Eval update router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
                "eval_ids": [eval_card.json()["id"]],
            },
        )
        preserved = client.put(
            f"/v1/organizations/{organization_id}/routers/{created.json()['id']}",
            headers=_auth_headers(token),
            json={
                "name": "Eval update router renamed",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": ""},
            },
        )
        cleared = client.put(
            f"/v1/organizations/{organization_id}/routers/{created.json()['id']}",
            headers=_auth_headers(token),
            json={
                "name": "Eval update router cleared",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": ""},
                "eval_ids": [],
            },
        )

    assert eval_card.status_code == 201
    assert created.status_code == 201
    assert created.json()["evals"][0]["id"] == eval_card.json()["id"]
    assert preserved.status_code == 200
    assert preserved.json()["evals"][0]["id"] == eval_card.json()["id"]
    assert cleared.status_code == 200
    assert cleared.json()["evals"] == []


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
            json={"label": "Router client", "key_type": "routing"},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Update router",
                "enabled_models": [
                    "openai/gpt-4.1-mini",
                    "anthropic/claude-sonnet-4-6",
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
    assert resolved.json()["evals"] == []


def test_internal_resolve_reports_credit_exhausted_for_managed_routers() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.credit_user",
            subject="sup_routing_credit_user",
            email="routing-credit@example.test",
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Router client", "key_type": "routing"},
        )
        managed_router = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Managed router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {},
                "provider_key_sources": {"openai": "managed"},
            },
        )
        user_router = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "User-key router",
                "enabled_models": ["openai/gpt-4.1-mini"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        # Burn through the whole initial trial grant with one managed event.
        _seed_managed_llm_cost(
            client.app,
            organization_id=organization_id,
            total=Decimal("10.0000000000"),
        )
        resolved_managed = client.post(
            f"/internal/routing/routers/{managed_router.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )
        resolved_user = client.post(
            f"/internal/routing/routers/{user_router.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert managed_router.status_code == 201
    assert user_router.status_code == 201
    assert resolved_managed.status_code == 200
    assert resolved_managed.json()["credit_exhausted"] is True
    assert resolved_user.status_code == 200
    assert resolved_user.json()["credit_exhausted"] is False


def test_internal_routing_usage_records_managed_cost_event() -> None:
    payload = {
        "organization_id": "",
        "router_id": "rtr_usage_test",
        "provider": "openai",
        "model": "openai/gpt-4.1-mini",
        "provider_request_id": "resp_usage_1",
        "input_tokens": 1000,
        "cached_input_tokens": 100,
        "output_tokens": 200,
        "input_cost_usd": "0.0004",
        "cached_input_cost_usd": "0.00001",
        "output_cost_usd": "0.00032",
        "total_cost_usd": "0.00073",
        "started_at": "2026-06-10T00:00:00Z",
        "ended_at": "2026-06-10T00:00:02Z",
    }
    with build_test_client() as client:
        _, organization_id = _bootstrap_org(
            client,
            token="header.routing.usage_user",
            subject="sup_routing_usage_user",
            email="routing-usage@example.test",
        )
        payload["organization_id"] = organization_id
        unauthorized = client.post("/internal/routing/usage", json=payload)
        recorded = client.post(
            "/internal/routing/usage",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json=payload,
        )
        duplicate = client.post(
            "/internal/routing/usage",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json=payload,
        )
        events = _load_cost_events(client.app, organization_id=organization_id)

    assert unauthorized.status_code == 401
    assert recorded.status_code == 200
    assert recorded.json()["event_id"] is not None
    assert duplicate.status_code == 200
    assert duplicate.json()["event_id"] == recorded.json()["event_id"]
    assert len(events) == 1
    event = events[0]
    assert event.managed is True
    assert event.event_kind == "llm_call"
    assert event.provider == "openai"
    assert event.model == "openai/gpt-4.1-mini"
    assert event.provider_request_id == "resp_usage_1"
    assert event.input_tokens == 1000
    assert event.cached_input_tokens == 100
    assert event.output_tokens == 200
    assert Decimal(event.total_cost_usd) == Decimal("0.00073")
    assert event.metadata_json == {
        "source": "routing_api",
        "router_id": "rtr_usage_test",
        "requested_model": "dari/routing",
        "selected_model": "openai/gpt-4.1-mini",
    }


def _seed_managed_llm_cost(app, *, organization_id: str, total: Decimal) -> None:
    async def seed() -> None:
        session_factory = app.state.db_session_factory
        async with session_factory() as session:
            session.add(
                CostEvent(
                    id=f"cost_seed_{organization_id}",
                    organization_id=organization_id,
                    event_kind="llm_call",
                    provider="fireworks",
                    managed=True,
                    total_cost_usd=total,
                )
            )
            await session.commit()

    asyncio.run(seed())


def _load_cost_events(app, *, organization_id: str) -> list[CostEvent]:
    async def load() -> list[CostEvent]:
        session_factory = app.state.db_session_factory
        async with session_factory() as session:
            result = await session.execute(
                select(CostEvent).where(CostEvent.organization_id == organization_id)
            )
            return list(result.scalars())

    return asyncio.run(load())


def test_internal_routing_usage_bills_same_provider_request_id_per_org() -> None:
    def usage_payload(organization_id: str) -> dict[str, object]:
        return {
            "organization_id": organization_id,
            "router_id": "rtr_cross_org",
            "provider": "openai",
            "model": "openai/gpt-4.1-mini",
            "provider_request_id": "resp_shared_1",
            "input_tokens": 10,
            "cached_input_tokens": 0,
            "output_tokens": 5,
            "total_cost_usd": "0.001",
            "started_at": "2026-06-10T00:00:00Z",
            "ended_at": "2026-06-10T00:00:01Z",
        }

    with build_test_client() as client:
        _, org_a = _bootstrap_org(
            client,
            token="header.routing.cross_org_a",
            subject="sup_routing_cross_org_a",
            email="routing-cross-a@example.test",
        )
        _, org_b = _bootstrap_org(
            client,
            token="header.routing.cross_org_b",
            subject="sup_routing_cross_org_b",
            email="routing-cross-b@example.test",
        )
        recorded_a = client.post(
            "/internal/routing/usage",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json=usage_payload(org_a),
        )
        recorded_b = client.post(
            "/internal/routing/usage",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json=usage_payload(org_b),
        )
        events_a = _load_cost_events(client.app, organization_id=org_a)
        events_b = _load_cost_events(client.app, organization_id=org_b)

    assert recorded_a.status_code == 200
    assert recorded_b.status_code == 200
    assert recorded_b.json()["event_id"] != recorded_a.json()["event_id"]
    assert len(events_a) == 1
    assert len(events_b) == 1


def test_internal_routing_usage_rejects_invalid_payloads() -> None:
    valid = {
        "organization_id": "org_validation",
        "router_id": "rtr_validation",
        "provider": "openai",
        "model": "openai/gpt-4.1-mini",
        "provider_request_id": "resp_validation_1",
        "input_tokens": 10,
        "cached_input_tokens": 0,
        "output_tokens": 5,
        "total_cost_usd": "0.001",
        "started_at": "2026-06-10T00:00:00Z",
        "ended_at": "2026-06-10T00:00:01Z",
    }
    invalid_payloads = [
        {**valid, "input_tokens": -1},
        {**valid, "total_cost_usd": "-0.001"},
        {**valid, "provider": "google"},
        {**valid, "unexpected_field": "value"},
        {key: value for key, value in valid.items() if key != "started_at"},
    ]
    with build_test_client() as client:
        responses = [
            client.post(
                "/internal/routing/usage",
                headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
                json=payload,
            )
            for payload in invalid_payloads
        ]

    assert [response.status_code for response in responses] == [422] * 5

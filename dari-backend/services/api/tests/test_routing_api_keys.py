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

        catalog = client.get(
            f"/v1/organizations/{organization_id}/routers/model-catalog",
            headers=_auth_headers(token),
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Router client", "scopes": ["routing"]},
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
    assert catalog.json()["groups"][0]["provider"] == "openai"
    assert catalog.json()["groups"][0]["models"][0]["display_name"] == "gpt-5.5-pro"
    assert api_key.status_code == 201
    assert api_key.json()["scopes"] == ["routing"]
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
        "enabled_models": ["openai/gpt-4.1-mini"],
        "provider_keys": {"openai": "sk-openai"},
        "provider_key_sources": {"openai": "user"},
        "zdr": False,
        "routing_strategy": "slm",
        "heuristic_config": None,
        "model_prices": {"openai/gpt-4.1-mini": {"input": 0.4, "output": 1.6}},
        "evals": [
            {
                "id": eval_card.json()["id"],
                "name": "Router Benchmark",
                "description": "Imported by a router.",
                "min_score": 0.0,
                "max_score": 100.0,
                "source_kind": "user_upload",
                "scores": [
                    {
                        "model_id": "openai/gpt-4.1-mini",
                        "score": 91.0,
                        "notes": "internal QA",
                    }
                ],
            }
        ],
        "prefix_hits": [],
    }
    assert resolved_for_agent.status_code == 200
    assert resolved_for_agent.json() == resolved.json()
    assert missing_resolve_identity.status_code == 400
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None
    assert resolved_after_delete.status_code == 401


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

    assert created.status_code == 201
    assert created.json()["routing_strategy"] == "heuristic"
    assert created.json()["heuristic_config"] == {
        **canonical_config,
        "eval_weights": {eval_id: 1.0},
    }
    assert fetched.status_code == 200
    assert fetched.json()["heuristic_config"] == created.json()["heuristic_config"]
    assert resolved.status_code == 200
    assert resolved.json()["routing_strategy"] == "heuristic"
    assert resolved.json()["heuristic_config"] == created.json()["heuristic_config"]
    assert resolved.json()["model_prices"]["anthropic/claude-sonnet-4-6"] == {
        "input": 3,
        "output": 15,
    }
    assert invalid_weights.status_code == 400
    assert "must sum to 1" in invalid_weights.json()["detail"]
    assert switched.status_code == 200
    assert switched.json()["routing_strategy"] == "slm"
    assert switched.json()["heuristic_config"] is None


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
            json={"label": "Router client", "scopes": ["routing"]},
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
    assert created.status_code == 201
    assert created.json()["providers"] == ["openai"]
    assert created.json()["provider_key_sources"] == {"openai": "managed"}
    assert resolved.status_code == 200
    assert resolved.json() == {
        "organization_id": organization_id,
        "enabled_models": ["openai/gpt-4.1-mini"],
        "provider_keys": {"openai": "test-managed-openai-key"},
        "provider_key_sources": {"openai": "managed"},
        "zdr": False,
        "routing_strategy": "slm",
        "heuristic_config": None,
        "model_prices": {"openai/gpt-4.1-mini": {"input": 0.4, "output": 1.6}},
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


def test_managed_provider_keys_require_configured_platform_key() -> None:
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
            json={"label": "Router client", "scopes": ["routing"]},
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

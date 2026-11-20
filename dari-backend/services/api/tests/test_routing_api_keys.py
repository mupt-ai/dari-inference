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


def _create_routing_api_key(client, *, token: str, organization_id: str) -> str:
    created = client.post(
        f"/v1/organizations/{organization_id}/api-keys",
        headers=_auth_headers(token),
        json={"label": "Router test client", "key_type": "routing"},
    )
    assert created.status_code == 201
    return created.json()["api_key"]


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
                        "model_id": "openai/gpt-5.6-sol",
                        "score": 91,
                        "notes": "internal QA",
                    },
                    {
                        "model_id": "anthropic/claude-fable-5",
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
                "enabled_models": ["openai/gpt-5.6-sol"],
                "model_thinking_levels": {"openai/gpt-5.6-sol": ["off"]},
                "provider_keys": {"openai": "sk-openai"},
                "eval_ids": [eval_card.json()["id"]],
                "eval_score_imputation": False,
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
        resolved_with_organization_only = client.post(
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
    assert any(model["id"] == "openai/gpt-6.2-sol" for model in openai_group["models"])
    assert api_key.status_code == 201
    assert api_key.json()["key_type"] == "routing"
    assert api_key.json()["attributed_to_user_id"] is not None
    assert "scopes" not in api_key.json()
    assert eval_card.status_code == 201
    assert eval_card.json()["row_count"] == 2
    assert created.status_code == 201
    assert created.json()["enabled_models"] == ["openai/gpt-5.6-sol"]
    assert created.json()["provider_key_sources"] == {"openai": "user"}
    assert "evals" not in created.json()
    assert listed.status_code == 200
    assert listed.json()["routers"][0]["id"] == created.json()["id"]
    assert resolved.status_code == 200
    assert resolved.json() == {
        "router_id": created.json()["id"],
        "organization_id": organization_id,
        "api_key_id": api_key.json()["id"],
        "attributed_user_id": api_key.json()["attributed_to_user_id"],
        "enabled_models": ["openai/gpt-5.6-sol"],
        "provider_keys": {"openai": "sk-openai"},
        "provider_auth": {},
        "provider_key_sources": {"openai": "user"},
        "subscription_credential_ids": {},
        "provider_credentials": {},
        "link_grant_id": None,
        "link_models": None,
        "link_key_credential_ids": None,
        "link_granted": None,
        "link_unserved": None,
        "link_held": None,
        "link_pins": None,
        "link_tags": None,
        "zdr": False,
        "speculative_routing": True,
        "session_pinning": False,
        "native_compaction": False,
        "primary_retries": 1,
        "eval_score_imputation": False,
        "image_capability_filtering": True,
        "allow_long_context": False,
        "lease_context_enabled": True,
        "selector_image_input_enabled": True,
        # A fresh org holds no credits and every key source is gated.
        "credit_exhausted": True,
        # A fresh org has no Autorouting plan.
        "autorouting_enabled": False,
        "routing_strategy": "dari",
        "custom_config": None,
        "role_models": {"main": None, "subagent": None},
        "role_prompts": {"main": None, "subagent": None},
        "model_thinking_levels": {"openai/gpt-5.6-sol": ["off"]},
        "fast_models": [],
        "model_prices": {
            "openai/gpt-5.6-sol": {
                "input": 4.0,
                "output": 20.0,
                "cached_input": 0.4,
                "cache_write": 5.0,
                "tiers": [
                    {
                        "input_tokens_above": 272000,
                        "input": 8.0,
                        "output": 30.0,
                        "cached_input": 0.8,
                        "cache_write": 10.0,
                    }
                ],
            }
        },
        "model_configs": {
            "openai/gpt-5.6-sol": {
                "provider": "openai",
                "native_model_id": "gpt-5.6-sol",
                "api": "openai-responses",
                "base_url": "https://api.openai.com/v1",
                "context_window": 1_050_000,
                "standard_context_limit": 272000,
                "supported_thinking_levels": [
                    "off",
                    "low",
                    "medium",
                    "high",
                    "xhigh",
                    "max",
                ],
                "default_thinking_level": "medium",
                "average_output_tokens": {
                    "off": 99,
                    "low": 230,
                    "medium": 340,
                    "high": 480,
                    "xhigh": 700,
                    "max": 840,
                },
                "cost": {
                    "input": 4.0,
                    "output": 20.0,
                    "cached_input": 0.4,
                    "cache_write": 5.0,
                    "tiers": [
                        {
                            "input_tokens_above": 272000,
                            "input": 8.0,
                            "output": 30.0,
                            "cached_input": 0.8,
                            "cache_write": 10.0,
                        }
                    ],
                },
                "supports_managed_key": True,
                "fast_mode": False,
                "fast_mode_cost": {
                    "input": 8.0,
                    "output": 40.0,
                    "cached_input": 0.8,
                    "cache_write": 10.0,
                    "tiers": [
                        {
                            "input_tokens_above": 272000,
                            "input": 16.0,
                            "output": 60.0,
                            "cached_input": 1.6,
                            "cache_write": 20.0,
                        }
                    ],
                },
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
                        "model_id": "openai/gpt-5.6-sol",
                        "score": 91.0,
                        "notes": "internal QA",
                        "thinking_level": None,
                    }
                ],
            }
        ],
        "prefix_hits": [],
    }
    assert resolved_with_organization_only.status_code == 422
    assert missing_resolve_identity.status_code == 422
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
                "enabled_models": ["openai/gpt-5.6-sol"],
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
                "enabled_models": ["openai/gpt-5.6-sol"],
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
        routing_api_key = _create_routing_api_key(
            client, token=token, organization_id=organization_id
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(token),
            json={
                "label": "OpenAI Production",
                "provider": "openai",
                "auth": {"type": "api_key", "api_key": "sk-existing-openai"},
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Existing credential router",
                "enabled_models": ["openai/gpt-5.6-sol"],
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
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_credential_ids": {
                    "openai": credential.json()["id"],
                },
                "provider_key_sources": {"openai": "user"},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        rotated = client.put(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/"
            f"{credential.json()['id']}",
            headers=_auth_headers(token),
            json={
                "label": "OpenAI Production",
                "auth": {"type": "api_key", "api_key": "sk-rotated-openai"},
            },
        )
        resolved_after_rotation = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        credentials = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
        )
        removed = client.delete(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/"
            f"{credential.json()['id']}",
            headers=_auth_headers(token),
        )
        resolved_after_removal = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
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
    assert removed.status_code == 400
    assert "used by model router" in removed.json()["detail"]
    assert resolved_after_removal.status_code == 200
    assert resolved_after_removal.json()["provider_keys"] == {
        "openai": "sk-rotated-openai"
    }


def test_router_reuses_and_resolves_saved_bedrock_credential() -> None:
    sigv4_auth = {
        "type": "aws_sigv4",
        "access_key_id": "AKIAEXAMPLE",
        "secret_access_key": "secret-example",
        "session_token": "session-example",
        "region": "us-east-1",
    }
    rotated_sigv4_auth = {
        **sigv4_auth,
        "secret_access_key": "rotated-secret-example",
        "session_token": None,
        "region": "us-west-2",
    }
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.saved_bedrock_credential",
            subject="sup_routing_saved_bedrock_credential",
            email="routing-saved-bedrock-credential@example.test",
        )
        routing_api_key = _create_routing_api_key(
            client, token=token, organization_id=organization_id
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(token),
            json={
                "label": "Bedrock Production",
                "provider": "amazon-bedrock",
                "auth": sigv4_auth,
            },
        )
        credential_id = credential.json()["id"]
        router_payload = {
            "name": "Saved Bedrock credential router",
            "enabled_models": ["openai/gpt-5.6-sol"],
            "model_providers": {"openai/gpt-5.6-sol": "amazon-bedrock"},
            "provider_credential_ids": {"amazon-bedrock": credential_id},
            "provider_key_sources": {"amazon-bedrock": "user"},
        }
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json=router_payload,
        )
        router_id = created.json()["id"]
        updated = client.put(
            f"/v1/organizations/{organization_id}/routers/{router_id}",
            headers=_auth_headers(token),
            json=router_payload,
        )
        resolved = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        rotated = client.put(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/{credential_id}",
            headers=_auth_headers(token),
            json={
                "label": "Bedrock Production",
                "auth": rotated_sigv4_auth,
            },
        )
        resolved_after_rotation = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        credentials = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
        )
        removed = client.delete(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/{credential_id}",
            headers=_auth_headers(token),
        )

    assert credential.status_code == 201
    assert created.status_code == 201
    assert created.json()["provider_credential_ids"] == {
        "amazon-bedrock": credential_id
    }
    assert updated.status_code == 200
    assert updated.json()["provider_credential_ids"] == {
        "amazon-bedrock": credential_id
    }
    assert resolved.status_code == 200
    assert resolved.json()["provider_auth"] == {"amazon-bedrock": sigv4_auth}
    assert rotated.status_code == 200
    assert resolved_after_rotation.status_code == 200
    assert resolved_after_rotation.json()["provider_auth"] == {
        "amazon-bedrock": rotated_sigv4_auth
    }
    listed_credential = next(
        item
        for item in credentials.json()["credentials"]
        if item["id"] == credential_id
    )
    assert listed_credential["last_used_at"] is not None
    assert removed.status_code == 400
    assert "used by model router" in removed.json()["detail"]


def test_router_resolves_saved_bedrock_assume_role_credential() -> None:
    principal_arn = "arn:aws:iam::210987654321:role/dari-routing"
    role_arn = "arn:aws:iam::123456789012:role/dari-bedrock"
    with build_test_client(aws_assume_role_principal_arn=principal_arn) as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.saved_bedrock_role",
            subject="sup_routing_saved_bedrock_role",
            email="routing-saved-bedrock-role@example.test",
        )
        routing_api_key = _create_routing_api_key(
            client, token=token, organization_id=organization_id
        )
        listed_before = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(token),
            json={
                "label": "Bedrock Role",
                "provider": "amazon-bedrock",
                "auth": {
                    "type": "aws_assume_role",
                    "role_arn": role_arn,
                    "region": "us-east-1",
                },
            },
        )
        credential_id = credential.json()["id"]
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Saved Bedrock role router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "model_providers": {"openai/gpt-5.6-sol": "amazon-bedrock"},
                "provider_credential_ids": {"amazon-bedrock": credential_id},
                "provider_key_sources": {"amazon-bedrock": "user"},
            },
        )
        router_id = created.json()["id"]
        resolved = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        moved = client.put(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/{credential_id}",
            headers=_auth_headers(token),
            json={
                "label": "Bedrock Role",
                "auth": {
                    "type": "aws_assume_role",
                    "role_arn": f"{role_arn}-eu",
                    "region": "eu-west-1",
                },
            },
        )
        resolved_after_move = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )

    assert listed_before.status_code == 200
    assert listed_before.json()["aws_assume_role"] == {
        "principal_arn": principal_arn,
        "external_id": organization_id,
    }
    assert credential.status_code == 201
    assert credential.json()["auth_scheme"] == "aws_assume_role"
    assert credential.json()["safe_metadata"] == {
        "region": "us-east-1",
        "role_arn": role_arn,
        "external_id": organization_id,
    }
    assert created.status_code == 201
    assert created.json()["provider_auth"] == {
        "amazon-bedrock": {
            "type": "aws_assume_role",
            "region": "us-east-1",
            "role_arn": role_arn,
        }
    }
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {}
    assert resolved.json()["provider_auth"] == {
        "amazon-bedrock": {
            "type": "aws_assume_role",
            "role_arn": role_arn,
            "external_id": organization_id,
            "region": "us-east-1",
        }
    }
    assert resolved.json()["model_configs"]["openai/gpt-5.6-sol"]["api"] == (
        "bedrock-converse-stream"
    )
    assert moved.status_code == 200
    assert resolved_after_move.status_code == 200
    assert resolved_after_move.json()["provider_auth"]["amazon-bedrock"] == {
        "type": "aws_assume_role",
        "role_arn": f"{role_arn}-eu",
        "external_id": organization_id,
        "region": "eu-west-1",
    }


def test_bedrock_assume_role_credentials_require_a_configured_principal() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.bedrock_role_disabled",
            subject="sup_routing_bedrock_role_disabled",
            email="routing-bedrock-role-disabled@example.test",
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(token),
            json={
                "label": "Bedrock Role",
                "provider": "amazon-bedrock",
                "auth": {
                    "type": "aws_assume_role",
                    "role_arn": "arn:aws:iam::123456789012:role/dari-bedrock",
                    "region": "us-east-1",
                },
            },
        )

    assert listed.status_code == 200
    assert listed.json()["aws_assume_role"] is None
    assert credential.status_code == 400
    assert "not enabled" in credential.json()["detail"]


def test_router_custom_strategy_round_trip() -> None:
    input_config = {
        "rules": [
            {
                "when": "planning and architecture",
                "use": "anthropic/claude-fable-5",
                "thinking_level": "medium",
            },
            {
                "when": "implementation and refactors",
                "use": "openai/gpt-5.6-sol",
            },
        ],
        # Released CLIs may still send a fallback; it is accepted and ignored.
        "default": "openai/gpt-5.6-sol",
    }
    canonical_config = {
        "rules": [
            {
                "when": "planning and architecture",
                "use": "anthropic/claude-fable-5",
                "thinking_level": "medium",
            },
            {
                "when": "implementation and refactors",
                "use": "openai/gpt-5.6-sol",
                "thinking_level": None,
            },
        ],
    }
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.custom_user",
            subject="sup_routing_custom_user",
            email="routing-custom@example.test",
        )
        routing_api_key = _create_routing_api_key(
            client, token=token, organization_id=organization_id
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Custom router",
                "enabled_models": [
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-fable-5",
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
            json={"api_key": routing_api_key},
        )
        disabled_rule_model = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Broken custom router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
                "routing_strategy": "custom",
                "custom_config": {
                    "rules": [
                        {
                            "when": "planning",
                            "use": "anthropic/claude-fable-5",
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
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-fable-5",
                ],
                "provider_keys": {},
                "routing_strategy": "dari",
            },
        )

    assert created.status_code == 201
    assert created.json()["routing_strategy"] == "custom"
    assert created.json()["custom_config"] == canonical_config
    assert fetched.status_code == 200
    assert fetched.json()["custom_config"] == canonical_config
    assert resolved.status_code == 200
    assert resolved.json()["routing_strategy"] == "custom"
    assert resolved.json()["custom_config"] == canonical_config
    assert disabled_rule_model.status_code == 400
    assert "enabled models" in disabled_rule_model.json()["detail"]
    assert switched.status_code == 200
    assert switched.json()["routing_strategy"] == "dari"
    assert switched.json()["custom_config"] is None


def test_router_role_models_round_trip() -> None:
    models = ["openai/gpt-5.6-sol", "anthropic/claude-fable-5"]
    pinned = {"main": "anthropic/claude-fable-5", "subagent": "openai/gpt-5.6-sol"}
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.roles_user",
            subject="sup_routing_roles_user",
            email="routing-roles@example.test",
        )
        routing_api_key = _create_routing_api_key(
            client, token=token, organization_id=organization_id
        )
        routers_url = f"/v1/organizations/{organization_id}/routers"
        keys = {"openai": "sk-openai", "anthropic": "sk-anthropic"}
        created = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={
                "name": "Static router",
                "enabled_models": models,
                "provider_keys": keys,
                "role_models": pinned,
                "role_prompts": {"main": "  Delegate exploration to subagents. "},
            },
        )
        router_id = created.json()["id"]
        router_url = f"{routers_url}/{router_id}"
        resolved = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        unchanged = client.put(
            router_url,
            headers=_auth_headers(token),
            json={
                "name": "Static router",
                "enabled_models": models,
                "provider_keys": {},
            },
        )
        dropped_pinned_model = client.put(
            router_url,
            headers=_auth_headers(token),
            json={
                "name": "Static router",
                "enabled_models": ["anthropic/claude-fable-5"],
                "provider_keys": {},
            },
        )
        cleared = client.put(
            router_url,
            headers=_auth_headers(token),
            json={
                "name": "Static router",
                "enabled_models": models,
                "provider_keys": {},
                "role_models": {"main": "anthropic/claude-fable-5"},
            },
        )
        not_enabled = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={
                "name": "Broken static router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
                "role_models": {"main": "anthropic/claude-fable-5"},
            },
        )
        routed = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={
                "name": "Routed router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )

    assert created.status_code == 201
    assert created.json()["role_models"] == pinned
    assert resolved.status_code == 200
    assert resolved.json()["role_models"] == pinned
    assert resolved.json()["role_prompts"] == {
        "main": "Delegate exploration to subagents.",
        "subagent": None,
    }
    assert unchanged.status_code == 200
    assert unchanged.json()["role_models"] == pinned
    assert (
        unchanged.json()["role_prompts"]["main"] == "Delegate exploration to subagents."
    )
    assert dropped_pinned_model.status_code == 400
    assert "role_models.subagent" in dropped_pinned_model.json()["detail"]
    assert cleared.status_code == 200
    assert cleared.json()["role_models"] == {
        "main": "anthropic/claude-fable-5",
        "subagent": None,
    }
    assert not_enabled.status_code == 400
    assert "enabled models" in not_enabled.json()["detail"]
    assert routed.status_code == 201
    assert routed.json()["role_models"] == {"main": None, "subagent": None}
    assert routed.json()["role_prompts"] == {"main": None, "subagent": None}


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
                "scores": [{"model_id": "openai/gpt-5.6-sol", "score": 91}],
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Typo router",
                "enabled_models": ["openai/gpt-5.6-sol"],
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
            email="routing-managed@gmail.com",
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
                "enabled_models": ["openai/gpt-5.6-sol"],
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
    assert resolved.json()["provider_keys"] == {"openai": "test-managed-openai-key"}
    assert resolved.json()["provider_key_sources"] == {"openai": "managed"}
    assert resolved.json()["eval_score_imputation"] is True
    # A fresh org holds no credits, so managed keys are gated.
    assert resolved.json()["credit_exhausted"] is True
    assert resolved.json()["model_thinking_levels"] == {
        "openai/gpt-5.6-sol": ["off", "low", "medium", "high", "xhigh", "max"]
    }


def test_meta_muse_spark_resolves_with_managed_key_and_execution_metadata() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.managed_meta_user",
            subject="sup_routing_managed_meta_user",
            email="routing-managed-meta@example.test",
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Meta router client", "key_type": "routing"},
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Muse Spark router",
                "enabled_models": ["meta/muse-spark-1.2"],
                "provider_keys": {},
                "provider_key_sources": {"meta": "managed"},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert created.status_code == 201
    assert created.json()["providers"] == ["meta"]
    assert created.json()["provider_key_sources"] == {"meta": "managed"}
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {"meta": "test-managed-meta-ai-key"}
    assert resolved.json()["provider_key_sources"] == {"meta": "managed"}
    assert resolved.json()["model_thinking_levels"] == {
        "meta/muse-spark-1.2": ["minimal", "low", "medium", "high", "xhigh"]
    }
    assert resolved.json()["model_configs"]["meta/muse-spark-1.2"] == {
        "provider": "meta",
        "native_model_id": "muse-spark-1.2",
        "api": "openai-responses",
        "base_url": "https://api.meta.ai/v1",
        "context_window": 1_048_576,
        "standard_context_limit": None,
        "max_output_tokens": 131_072,
        "supported_thinking_levels": [
            "minimal",
            "low",
            "medium",
            "high",
            "xhigh",
        ],
        "default_thinking_level": "medium",
        "average_output_tokens": {
            "minimal": 193,
            "low": 300,
            "medium": 400,
            "high": 578,
            "xhigh": 771,
        },
        "cost": {
            "input": 1.25,
            "output": 4.25,
            "cached_input": 0.15,
            "cache_write": 0.0,
        },
        "supports_managed_key": True,
        "fast_mode": False,
        "fast_mode_cost": None,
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
                "enabled_models": ["openai/gpt-5.6-sol"],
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
                "enabled_models": ["openai/gpt-5.6-sol"],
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
                "enabled_models": ["openai/gpt-5.6-sol"],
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


def test_router_create_and_update_ignore_legacy_eval_ids() -> None:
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
                "scores": [{"model_id": "openai/gpt-5.6-sol", "score": 91}],
            },
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Eval update router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
                "eval_ids": [eval_card.json()["id"]],
            },
        )
        preserved = client.put(
            f"/v1/organizations/{organization_id}/routers/{created.json()['id']}",
            headers=_auth_headers(token),
            json={
                "name": "Eval update router renamed",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": ""},
            },
        )
        cleared = client.put(
            f"/v1/organizations/{organization_id}/routers/{created.json()['id']}",
            headers=_auth_headers(token),
            json={
                "name": "Eval update router cleared",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": ""},
                "eval_ids": [],
            },
        )

    # Released CLIs still send eval_ids; Dari now picks evals per request.
    assert eval_card.status_code == 201
    assert created.status_code == 201
    assert "evals" not in created.json()
    assert preserved.status_code == 200
    assert cleared.status_code == 200
    assert "evals" not in cleared.json()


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
                    "openai/gpt-5.6-sol",
                    "anthropic/claude-fable-5",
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
                "enabled_models": ["openai/gpt-5.6-sol"],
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


def test_internal_resolve_returns_every_organization_eval() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.org_evals_user",
            subject="sup_routing_org_evals_user",
            email="routing-org-evals@example.test",
        )
        other_token, other_organization_id = _bootstrap_org(
            client,
            token="header.routing.org_evals_other",
            subject="sup_routing_org_evals_other",
            email="routing-org-evals-other@example.test",
        )
        evals = [
            client.post(
                f"/v1/organizations/{organization_id}/evals",
                headers=_auth_headers(token),
                json={
                    "name": name,
                    "scores": [{"model_id": "openai/gpt-5.6-sol", "score": 80}],
                },
            )
            for name in ("Kept Benchmark", "Deleted Benchmark")
        ]
        foreign = client.post(
            f"/v1/organizations/{other_organization_id}/evals",
            headers=_auth_headers(other_token),
            json={
                "name": "Other Org Benchmark",
                "scores": [{"model_id": "openai/gpt-5.6-sol", "score": 80}],
            },
        )
        deleted = client.delete(
            f"/v1/organizations/{organization_id}/evals/{evals[1].json()['id']}",
            headers=_auth_headers(token),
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
                "name": "Organization evals router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
            },
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": api_key.json()["api_key"]},
        )

    assert [card.status_code for card in evals] == [201, 201]
    assert foreign.status_code == 201
    assert deleted.status_code == 200
    assert created.status_code == 201
    assert resolved.status_code == 200
    # The router imports nothing; resolve still offers every live eval the
    # organization owns, and only that organization's.
    assert [card["name"] for card in resolved.json()["evals"]] == ["Kept Benchmark"]
    assert resolved.json()["evals"][0]["scores"] == [
        {
            "model_id": "openai/gpt-5.6-sol",
            "score": 80.0,
            "notes": None,
            "thinking_level": None,
        }
    ]


def test_internal_routing_usage_records_managed_cost_event() -> None:
    payload = {
        "organization_id": "",
        "router_id": "rtr_usage_test",
        "provider": "openai",
        "model": "openai/gpt-5.6-sol",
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
    assert event.model == "openai/gpt-5.6-sol"
    assert event.provider_request_id == "resp_usage_1"
    assert event.input_tokens == 1000
    assert event.cached_input_tokens == 100
    assert event.output_tokens == 200
    assert Decimal(event.total_cost_usd) == Decimal("0.00073")
    assert event.metadata_json == {
        "source": "routing_api",
        "router_id": "rtr_usage_test",
        "requested_model": "dari/routing",
        "selected_model": "openai/gpt-5.6-sol",
        "usage_estimated": False,
    }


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
            "model": "openai/gpt-5.6-sol",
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
        "model": "openai/gpt-5.6-sol",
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
        {**valid, "provider": "mistral"},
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


def test_bedrock_sigv4_credentials_are_redacted_from_public_router_responses() -> None:
    sigv4_auth = {
        "type": "aws_sigv4",
        "access_key_id": "AKIAEXAMPLE",
        "secret_access_key": "secret-example",
        "session_token": "session-example",
        "region": "us-east-1",
    }
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.bedrock_sigv4",
            subject="sup_routing_bedrock_sigv4",
            email="routing-bedrock-sigv4@example.test",
        )
        routing_api_key = _create_routing_api_key(
            client, token=token, organization_id=organization_id
        )
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Bedrock SigV4 Router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "model_providers": {"openai/gpt-5.6-sol": "amazon-bedrock"},
                "provider_keys": {},
                "provider_auth": {"amazon-bedrock": sigv4_auth},
                "provider_key_sources": {"amazon-bedrock": "user"},
            },
        )
        listed = client.get(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
        )
        resolved = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )

    assert created.status_code == 201
    assert created.json()["provider_auth"] == {
        "amazon-bedrock": {"type": "aws_sigv4", "region": "us-east-1"}
    }
    assert "AKIAEXAMPLE" not in created.text
    assert "secret-example" not in created.text
    assert "session-example" not in created.text
    assert listed.status_code == 200
    assert listed.json()["routers"][0]["provider_auth"] == {
        "amazon-bedrock": {"type": "aws_sigv4", "region": "us-east-1"}
    }
    assert "AKIAEXAMPLE" not in listed.text
    assert "secret-example" not in listed.text
    assert "session-example" not in listed.text
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {}
    assert resolved.json()["provider_auth"] == {"amazon-bedrock": sigv4_auth}


def test_router_resolves_saved_azure_credential() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.routing.saved_azure_credential",
            subject="sup_routing_saved_azure_credential",
            email="routing-saved-azure-credential@example.test",
        )
        routing_api_key = _create_routing_api_key(
            client, token=token, organization_id=organization_id
        )
        credential = client.post(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials",
            headers=_auth_headers(token),
            json={
                "label": "Azure Production",
                "provider": "azure",
                "auth": {
                    "type": "azure_api_key",
                    "api_key": "azure-key",
                    "endpoint": "https://dari-prod.services.ai.azure.com/",
                },
            },
        )
        credential_id = credential.json()["id"]
        router_payload = {
            "name": "Saved Azure credential router",
            "enabled_models": ["openai/gpt-5.6-sol", "anthropic/claude-sonnet-5"],
            "model_providers": {
                "openai/gpt-5.6-sol": "azure",
                "anthropic/claude-sonnet-5": "azure",
            },
            "provider_credential_ids": {"azure": credential_id},
            "provider_key_sources": {"azure": "user"},
        }
        created = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json=router_payload,
        )
        router_id = created.json()["id"]
        resolved = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        moved = client.put(
            f"/v1/organizations/{organization_id}/credentials/provider-credentials/{credential_id}",
            headers=_auth_headers(token),
            json={
                "label": "Azure Production",
                "endpoint": "https://dari-eu.openai.azure.com",
            },
        )
        resolved_after_move = client.post(
            f"/internal/routing/routers/{router_id}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={"api_key": routing_api_key},
        )
        inline = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_auth_headers(token),
            json={
                "name": "Inline Azure router",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "model_providers": {"openai/gpt-5.6-sol": "azure"},
                "provider_keys": {"azure": "inline-azure-key"},
            },
        )
        credentials = client.get(
            f"/v1/organizations/{organization_id}/credentials",
            headers=_auth_headers(token),
        )

    assert credential.status_code == 201
    assert credential.json()["auth_scheme"] == "azure_api_key"
    assert credential.json()["safe_metadata"] == {
        "endpoint": "https://dari-prod.services.ai.azure.com"
    }
    assert created.status_code == 201
    assert created.json()["providers"] == ["azure"]
    assert created.json()["provider_credential_ids"] == {"azure": credential_id}
    assert created.json()["provider_auth"] == {}
    assert resolved.status_code == 200
    assert resolved.json()["provider_keys"] == {"azure": "azure-key"}
    assert resolved.json()["provider_auth"] == {}
    configs = resolved.json()["model_configs"]
    assert configs["openai/gpt-5.6-sol"]["provider"] == "azure"
    assert configs["openai/gpt-5.6-sol"]["api"] == "azure-openai-responses"
    assert configs["openai/gpt-5.6-sol"]["native_model_id"] == "gpt-5.6-sol"
    assert configs["openai/gpt-5.6-sol"]["base_url"] == (
        "https://dari-prod.services.ai.azure.com/openai/v1"
    )
    assert configs["anthropic/claude-sonnet-5"]["api"] == "anthropic-messages"
    assert configs["anthropic/claude-sonnet-5"]["native_model_id"] == "claude-sonnet-5"
    assert configs["anthropic/claude-sonnet-5"]["base_url"] == (
        "https://dari-prod.services.ai.azure.com/anthropic"
    )
    assert moved.status_code == 200
    assert moved.json()["safe_metadata"] == {
        "endpoint": "https://dari-eu.openai.azure.com"
    }
    assert resolved_after_move.status_code == 200
    moved_configs = resolved_after_move.json()["model_configs"]
    assert moved_configs["openai/gpt-5.6-sol"]["base_url"] == (
        "https://dari-eu.openai.azure.com/openai/v1"
    )
    assert moved_configs["anthropic/claude-sonnet-5"]["base_url"] == (
        "https://dari-eu.openai.azure.com/anthropic"
    )
    assert inline.status_code == 400
    assert "saved credential" in inline.json()["detail"]
    listed_credential = next(
        item
        for item in credentials.json()["credentials"]
        if item["id"] == credential_id
    )
    assert listed_credential["last_used_at"] is not None


def test_router_subscription_settings_round_trip() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.subscription.user",
            subject="sup_subscription_user",
            email="subscription@example.test",
        )
        routers_url = f"/v1/organizations/{organization_id}/routers"
        base = {
            "name": "Subscription router",
            "enabled_models": ["anthropic/claude-opus-5", "openai/gpt-5.6-sol"],
            "provider_keys": {"anthropic": "sk-ant", "openai": "sk-openai"},
        }
        rejected_provider = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={**base, "subscription_providers": ["fireworks"]},
        )
        rejected_model = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={
                **base,
                "subscription_providers": ["anthropic"],
                "subscription_api_fallback_models": ["openai/gpt-5.6-sol"],
            },
        )
        created = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={
                **base,
                "subscription_providers": ["anthropic", "openai"],
                "subscription_api_fallback_models": ["openai/gpt-5.6-sol"],
            },
        )
        router_url = f"{routers_url}/{created.json()['id']}"
        # Released CLIs still send the deprecated fields; the removed
        # replacement models are accepted and ignored.
        legacy = client.put(
            router_url,
            headers=_auth_headers(token),
            json={
                "name": base["name"],
                "enabled_models": base["enabled_models"],
                "provider_keys": {},
                "personal_oauth_fallback_enabled": True,
                "subscription_fallback_models": {"anthropic": None},
            },
        )
        strict = client.put(
            router_url,
            headers=_auth_headers(token),
            json={
                "name": base["name"],
                "enabled_models": base["enabled_models"],
                "provider_keys": {},
                "subscription_api_fallback_models": [],
            },
        )
        api_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_auth_headers(token),
            json={"label": "Router client", "key_type": "routing"},
        )
        # The user never connected a subscription, and no model falls back.
        unavailable = client.post(
            f"/internal/routing/routers/{created.json()['id']}/resolve",
            headers={"X-Dari-Internal-Token": "test-routing-internal-token"},
            json={
                "api_key": api_key.json()["api_key"],
                "client_harness": "claude_code",
            },
        )
        cleared = client.put(
            router_url,
            headers=_auth_headers(token),
            json={
                "name": base["name"],
                "enabled_models": base["enabled_models"],
                "provider_keys": {},
                "subscription_providers": [],
            },
        )

    assert rejected_provider.status_code == 400
    assert "has no personal subscription" in rejected_provider.json()["detail"]
    assert rejected_model.status_code == 400
    assert "is not served by a subscription" in rejected_model.json()["detail"]
    assert created.status_code == 201
    assert created.json()["subscription_providers"] == ["anthropic", "openai"]
    assert created.json()["subscription_api_fallback_models"] == ["openai/gpt-5.6-sol"]
    assert created.json()["provider_key_sources"] == {
        "anthropic": "user",
        "openai": "user",
    }
    assert created.json()["personal_oauth_enabled"] is True
    assert created.json()["personal_oauth_fallback_enabled"] is True
    assert "subscription_fallback_models" not in created.json()
    assert legacy.status_code == 200
    assert legacy.json()["subscription_providers"] == ["anthropic", "openai"]
    assert legacy.json()["subscription_api_fallback_models"] == base["enabled_models"]
    assert strict.status_code == 200
    assert strict.json()["subscription_api_fallback_models"] == []
    assert strict.json()["personal_oauth_enabled"] is True
    assert strict.json()["personal_oauth_fallback_enabled"] is False
    assert unavailable.status_code == 424
    assert unavailable.json()["detail"]["code"] == "personal_subscription_unavailable"
    assert cleared.status_code == 200
    assert cleared.json()["subscription_providers"] == []
    assert cleared.json()["personal_oauth_enabled"] is False


def test_router_subscription_models_round_trip() -> None:
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.subscription.user",
            subject="sup_subscription_user",
            email="subscription@example.test",
        )
        routers_url = f"/v1/organizations/{organization_id}/routers"
        base = {
            "name": "Subscription models router",
            "enabled_models": [
                "anthropic/claude-opus-5",
                "anthropic/claude-sonnet-5",
                "openai/gpt-5.6-sol",
            ],
            "provider_keys": {"anthropic": "sk-ant", "openai": "sk-openai"},
            "subscription_providers": ["anthropic"],
        }
        derived = client.post(routers_url, headers=_auth_headers(token), json=base)
        not_enabled = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={**base, "subscription_models": ["anthropic/claude-haiku-5"]},
        )
        not_subscription = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={**base, "subscription_models": ["openai/gpt-5.6-sol"]},
        )
        created = client.post(
            routers_url,
            headers=_auth_headers(token),
            json={**base, "subscription_models": ["anthropic/claude-opus-5"]},
        )
        router_url = f"{routers_url}/{created.json()['id']}"
        update = {
            "name": base["name"],
            "enabled_models": base["enabled_models"],
            "provider_keys": {},
        }
        kept = client.put(router_url, headers=_auth_headers(token), json=update)
        fallback_off_subscription = client.put(
            router_url,
            headers=_auth_headers(token),
            json={
                **update,
                "subscription_api_fallback_models": ["anthropic/claude-sonnet-5"],
            },
        )
        replaced = client.put(
            router_url,
            headers=_auth_headers(token),
            json={**update, "subscription_models": ["anthropic/claude-sonnet-5"]},
        )

    assert derived.status_code == 201
    assert derived.json()["subscription_models"] == [
        "anthropic/claude-opus-5",
        "anthropic/claude-sonnet-5",
    ]
    assert not_enabled.status_code == 400
    assert "enabled models" in not_enabled.json()["detail"]
    assert not_subscription.status_code == 400
    assert "not from a subscription provider" in not_subscription.json()["detail"]
    assert created.status_code == 201
    assert created.json()["subscription_models"] == ["anthropic/claude-opus-5"]
    assert kept.status_code == 200
    assert kept.json()["subscription_models"] == ["anthropic/claude-opus-5"]
    assert fallback_off_subscription.status_code == 400
    assert (
        "is not served by a subscription"
        in fallback_off_subscription.json()["detail"]
    )
    assert replaced.status_code == 200
    assert replaced.json()["subscription_models"] == ["anthropic/claude-sonnet-5"]

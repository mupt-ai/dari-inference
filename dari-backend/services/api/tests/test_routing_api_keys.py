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
                "model_sources": {"openai/gpt-5.6-sol": ["managed"]},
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
                "model_sources": {"openai/gpt-5.6-sol": ["managed"]},
            },
        )
        deleted = client.delete(
            f"/v1/organizations/current/routers/{router_id}", headers=headers
        )

    assert catalog.status_code == 200
    assert any(group["provider"] == "openai" for group in catalog.json()["groups"])
    assert created.json()["model_sources"] == {"openai/gpt-5.6-sol": ["managed"]}
    assert listed.status_code == 200
    assert listed.json()["routers"][0]["id"] == router_id
    assert fetched.status_code == 200
    assert fetched.json()["id"] == router_id
    assert updated.status_code == 200
    assert updated.json()["name"] == "API key router renamed"
    assert deleted.status_code == 200
    assert deleted.json()["deleted_at"] is not None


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
                "model_sources": {"openai/gpt-5.6-sol": ["managed"]},
            },
        )

    assert created.status_code == 400
    assert "Dari-managed key" in created.json()["detail"]


def test_router_model_sources_round_trip() -> None:
    opus = "anthropic/claude-opus-5"
    sonnet = "anthropic/claude-sonnet-5"
    sol = "openai/gpt-5.6-sol"
    with build_test_client() as client:
        token, organization_id = _bootstrap_org(
            client,
            token="header.subscription.user",
            subject="sup_subscription_user",
            email="subscription@example.test",
        )
        routers_url = f"/v1/organizations/{organization_id}/routers"
        base = {
            "name": "Model sources router",
            "enabled_models": [opus, sonnet, sol],
            "provider_keys": {"anthropic": "sk-ant"},
        }

        def post(**fields: object):
            return client.post(
                routers_url, headers=_auth_headers(token), json={**base, **fields}
            )

        created = post(
            model_sources={opus: ["plan", "reset", "key"], sonnet: ["key"]},
            reset_min_hours=12,
        )
        invalid = [
            post(model_sources={opus: ["plan", "plan"]}),
            post(model_sources={opus: ["api"]}),
            post(model_sources={opus: ["key", "reset"]}),
        ]
        legacy = post(subscription_providers=["anthropic"])
        negative = post(reset_min_hours=-1)
        router_url = f"{routers_url}/{created.json()['id']}"
        update = {**base, "provider_keys": {}}
        kept = client.put(router_url, headers=_auth_headers(token), json=update)
        replaced = client.put(
            router_url,
            headers=_auth_headers(token),
            json={**update, "model_sources": {sol: []}, "reset_min_hours": 0},
        )

    assert created.status_code == 201, created.text
    body = created.json()
    # An unlisted model gets the plan; OpenAI needs no key for it.
    assert body["model_sources"] == {
        opus: ["plan", "reset", "key"],
        sonnet: ["key"],
        sol: ["plan"],
    }
    assert body["reset_min_hours"] == 12
    assert body["providers"] == ["anthropic"]
    assert "subscription_providers" not in body
    for rejected in invalid:
        assert rejected.status_code == 400
    assert legacy.status_code == 422
    assert negative.status_code == 422
    assert kept.status_code == 200
    assert kept.json()["model_sources"] == body["model_sources"]
    assert kept.json()["reset_min_hours"] == 12
    assert replaced.status_code == 200
    assert replaced.json()["model_sources"][sol] == []
    assert replaced.json()["reset_min_hours"] == 0

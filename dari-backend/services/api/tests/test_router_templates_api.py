from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap(client, *, token: str, subject: str, email: str) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app,
        token=token,
        subject=subject,
        email=email,
        display_name="Router Template User",
    )
    response = client.post("/v1/me/bootstrap", headers=_auth_headers(auth_token))
    assert response.status_code == 200
    return auth_token, response.json()["organizations"][0]["id"]


def test_admin_publishes_template_and_customer_copies_independent_router() -> None:
    with build_test_client() as client:
        admin_token, _ = _bootstrap(
            client,
            token="header.template.admin",
            subject="sup_template_api_admin",
            email="avyay@mupt.ai",
        )
        customer_token, customer_org_id = _bootstrap(
            client,
            token="header.template.customer",
            subject="sup_template_api_customer",
            email="template-api-customer@example.test",
        )
        payload = {
            "name": "Coding Router",
            "description": "A published starting point.",
            "enabled_models": ["openai/gpt-4.1-mini"],
            "model_thinking_levels": {"openai/gpt-4.1-mini": ["off"]},
            "primary_retries": 3,
            "model_fallback_enabled": True,
            "fallback_requires_different_provider": False,
        }

        forbidden = client.post(
            "/v1/admin/router-templates",
            headers=_auth_headers(customer_token),
            json=payload,
        )
        created = client.post(
            "/v1/admin/router-templates",
            headers=_auth_headers(admin_token),
            json=payload,
        )
        hidden = client.get(
            f"/v1/organizations/{customer_org_id}/routers/templates",
            headers=_auth_headers(customer_token),
        )
        published = client.post(
            f"/v1/admin/router-templates/{created.json()['id']}/publish",
            headers=_auth_headers(admin_token),
        )
        admin_list = client.get(
            "/v1/admin/router-templates",
            headers=_auth_headers(admin_token),
        )
        admin_detail = client.get(
            f"/v1/admin/router-templates/{created.json()['id']}",
            headers=_auth_headers(admin_token),
        )
        visible = client.get(
            f"/v1/organizations/{customer_org_id}/routers/templates",
            headers=_auth_headers(customer_token),
        )

        assert forbidden.status_code == 403
        assert created.status_code == 201
        assert created.json()["published_at"] is None
        assert hidden.status_code == 200
        assert hidden.json()["templates"] == []
        assert published.status_code == 200
        assert admin_list.status_code == 200
        assert [item["id"] for item in admin_list.json()["templates"]] == [
            created.json()["id"]
        ]
        assert admin_detail.status_code == 200
        assert admin_detail.json()["id"] == created.json()["id"]
        assert visible.status_code == 200
        template = visible.json()["templates"][0]
        assert template["provider_key_sources"] == {"openai": "managed"}
        assert "provider_keys" not in template
        assert "provider_credential_ids" not in template

        copied = client.post(
            f"/v1/organizations/{customer_org_id}/routers",
            headers=_auth_headers(customer_token),
            json={
                "name": template["name"],
                "enabled_models": template["enabled_models"],
                "provider_keys": {},
                "provider_key_sources": template["provider_key_sources"],
                "eval_ids": template["eval_ids"],
                "routing_strategy": template["routing_strategy"],
                "custom_config": template["custom_config"],
                "model_thinking_levels": template["model_thinking_levels"],
                "fast_models": template["fast_models"],
                "speculative_routing": template["speculative_routing"],
                "primary_retries": template["primary_retries"],
                "model_fallback_enabled": template["model_fallback_enabled"],
                "fallback_requires_different_provider": template[
                    "fallback_requires_different_provider"
                ],
                "personal_oauth_enabled": template["personal_oauth_enabled"],
                "personal_oauth_fallback_enabled": template[
                    "personal_oauth_fallback_enabled"
                ],
            },
        )
        update_payload = {**payload, "name": "Changed Template"}
        updated_template = client.put(
            f"/v1/admin/router-templates/{created.json()['id']}",
            headers=_auth_headers(admin_token),
            json=update_payload,
        )
        copied_after_update = client.get(
            f"/v1/organizations/{customer_org_id}/routers/{copied.json()['id']}",
            headers=_auth_headers(customer_token),
        )
        unpublished = client.post(
            f"/v1/admin/router-templates/{created.json()['id']}/unpublish",
            headers=_auth_headers(admin_token),
        )
        hidden_again = client.get(
            f"/v1/organizations/{customer_org_id}/routers/templates",
            headers=_auth_headers(customer_token),
        )

        assert copied.status_code == 201
        assert copied.json()["primary_retries"] == 3
        assert copied.json()["model_fallback_enabled"] is True
        assert copied.json()["fallback_requires_different_provider"] is False
        assert updated_template.status_code == 200
        assert copied_after_update.status_code == 200
        assert copied_after_update.json()["name"] == "Coding Router"
        assert unpublished.status_code == 200
        assert unpublished.json()["published_at"] is None
        assert hidden_again.status_code == 200
        assert hidden_again.json()["templates"] == []


def test_admin_router_template_errors_are_translated() -> None:
    with build_test_client() as client:
        admin_token, _ = _bootstrap(
            client,
            token="header.template.errors",
            subject="sup_template_api_errors",
            email="avyay@mupt.ai",
        )
        headers = _auth_headers(admin_token)
        payload = {
            "name": "Error Test Router",
            "description": None,
            "enabled_models": ["openai/gpt-4.1-mini"],
            "model_thinking_levels": {"openai/gpt-4.1-mini": ["off"]},
        }
        created = client.post(
            "/v1/admin/router-templates",
            headers=headers,
            json=payload,
        )

        missing_detail = client.get(
            "/v1/admin/router-templates/rtpl_missing",
            headers=headers,
        )
        missing_update = client.put(
            "/v1/admin/router-templates/rtpl_missing",
            headers=headers,
            json=payload,
        )
        missing_publish = client.post(
            "/v1/admin/router-templates/rtpl_missing/publish",
            headers=headers,
        )
        missing_unpublish = client.post(
            "/v1/admin/router-templates/rtpl_missing/unpublish",
            headers=headers,
        )
        unknown_eval = client.post(
            "/v1/admin/router-templates",
            headers=headers,
            json={**payload, "eval_ids": ["evl_missing"]},
        )
        unknown_model = client.post(
            "/v1/admin/router-templates",
            headers=headers,
            json={
                **payload,
                "enabled_models": ["unknown/model"],
                "model_thinking_levels": {"unknown/model": ["off"]},
            },
        )
        blank_name = client.post(
            "/v1/admin/router-templates",
            headers=headers,
            json={**payload, "name": "   "},
        )
        update_unknown_eval = client.put(
            f"/v1/admin/router-templates/{created.json()['id']}",
            headers=headers,
            json={**payload, "eval_ids": ["evl_missing"]},
        )
        update_unknown_model = client.put(
            f"/v1/admin/router-templates/{created.json()['id']}",
            headers=headers,
            json={
                **payload,
                "enabled_models": ["unknown/model"],
                "model_thinking_levels": {"unknown/model": ["off"]},
            },
        )

        assert created.status_code == 201
        assert missing_detail.status_code == 404
        assert missing_update.status_code == 404
        assert missing_publish.status_code == 404
        assert missing_unpublish.status_code == 404
        assert unknown_eval.status_code == 404
        assert unknown_model.status_code == 400
        assert blank_name.status_code == 400
        assert update_unknown_eval.status_code == 404
        assert update_unknown_model.status_code == 400

from __future__ import annotations

import asyncio

from agent_host.db import OrganizationCredential
from tests.helpers import build_test_client, install_test_supabase_user


def test_existing_legacy_bindings_can_be_saved_without_allowing_new_bindings() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.legacy.edit",
            subject="sup_legacy_edit",
            email="legacy-edit@example.test",
            display_name="Legacy Editor",
        )
        headers = {"Authorization": f"Bearer {token}"}
        bootstrap = client.post("/v1/me/bootstrap", headers=headers)
        organization_id = bootstrap.json()["organizations"][0]["id"]
        base = f"/v1/organizations/{organization_id}"
        credential = client.post(
            f"{base}/credentials/provider-credentials",
            headers=headers,
            json={
                "label": "Legacy Key",
                "provider": "openai",
                "auth": {"type": "api_key", "api_key": "sk-legacy"},
            },
        )
        assert credential.status_code == 201
        credential_id = credential.json()["id"]
        router_payload = {
            "name": "Legacy Router",
            "enabled_models": ["openai/gpt-5.6-sol"],
            "provider_credential_ids": {"openai": credential_id},
            "model_sources": {"openai/gpt-5.6-sol": ["key"]},
        }
        model_payload = {
            "id": "acme/legacy-model",
            "provider": "acme",
            "display_name": "Legacy Model",
            "native_model_id": "legacy-model",
            "base_url": "https://llm.acme.example/v1",
            "credential_id": credential_id,
            "context_window": 128000,
            "cost": {"input": 0.2, "output": 0.8},
        }
        router = client.post(f"{base}/routers", headers=headers, json=router_payload)
        model = client.post(
            f"{base}/routers/model-catalog/custom", headers=headers, json=model_payload
        )
        assert router.status_code == 201
        assert model.status_code == 200

        async def make_credential_legacy() -> None:
            async with client.app.state.db_session_factory() as session:
                record = await session.get(OrganizationCredential, credential_id)
                assert record is not None
                record.provider = None
                await session.commit()

        asyncio.run(make_credential_legacy())
        router_payload["name"] = "Renamed Legacy Router"
        updated_router = client.put(
            f"{base}/routers/{router.json()['id']}",
            headers=headers,
            json=router_payload,
        )
        model_payload["display_name"] = "Renamed Legacy Model"
        updated_model = client.post(
            f"{base}/routers/model-catalog/custom", headers=headers, json=model_payload
        )
        assert updated_router.status_code == 200
        assert updated_model.status_code == 200
        assert (
            client.post(
                f"{base}/routers", headers=headers, json=router_payload
            ).status_code
            == 400
        )
        model_payload["id"] = "acme/new-model"
        assert (
            client.post(
                f"{base}/routers/model-catalog/custom",
                headers=headers,
                json=model_payload,
            ).status_code
            == 400
        )
        model_payload["id"] = "acme/legacy-model"
        model_payload["provider"] = "other"
        assert (
            client.post(
                f"{base}/routers/model-catalog/custom",
                headers=headers,
                json=model_payload,
            ).status_code
            == 400
        )

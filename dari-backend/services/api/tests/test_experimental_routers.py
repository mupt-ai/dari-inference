"""Any organization publishes a router under a flag; any other sets it up."""

from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user

DEEPSEEK = "deepseek-ai/DeepSeek-V4-Pro-0813"
GPT = "openai/gpt-5.6-sol"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _bootstrap(client, *, token: str, subject: str, email: str) -> tuple[str, str]:
    auth_token = install_test_supabase_user(
        client.app, token=token, subject=subject, email=email, display_name="User"
    )
    bootstrapped = client.post("/v1/me/bootstrap", headers=_headers(auth_token))
    return auth_token, bootstrapped.json()["organizations"][0]["id"]


def test_organization_publishes_router_that_other_organizations_set_up() -> None:
    with build_test_client() as client:
        admin_token, admin_org = _bootstrap(
            client,
            token="header.experiment_admin.sig",
            subject="sup_experiment_admin",
            email="publisher@example.test",
        )
        user_token, user_org = _bootstrap(
            client,
            token="header.experiment_user.sig",
            subject="sup_experiment_user",
            email="experiment-user@example.test",
        )
        # The publisher's own key must not travel with the published router.
        source = client.post(
            f"/v1/organizations/{admin_org}/routers",
            headers=_headers(admin_token),
            json={
                "name": "DeepSeek Subagent Source",
                "enabled_models": [GPT, DEEPSEEK],
                "provider_keys": {"openai": "sk-admin-only"},
                "provider_key_sources": {"fireworks": "managed"},
                "role_models": {"main": None, "subagent": DEEPSEEK},
                "role_prompts": {"main": None, "subagent": "Be brief."},
                "session_pinning": True,
            },
        )
        assert source.status_code == 201, source.text
        source_id = source.json()["id"]
        publish_url = f"/v1/organizations/{admin_org}/experimental-routers"
        publish_body = {
            "source_router_id": source_id,
            "flag": "deepseek-subagent",
            "name": "DeepSeek Subagent",
            "description": "Subagents run on DeepSeek.",
        }

        not_theirs = client.post(
            f"/v1/organizations/{user_org}/experimental-routers",
            headers=_headers(user_token),
            json=publish_body,
        )
        malformed = client.post(
            publish_url,
            headers=_headers(admin_token),
            json={**publish_body, "flag": "DeepSeek_Subagent"},
        )
        # Only the router is required; the flag comes from its name.
        defaults = client.post(
            publish_url,
            headers=_headers(admin_token),
            json={"source_router_id": source_id},
        )
        published = client.post(
            publish_url, headers=_headers(admin_token), json=publish_body
        )
        assert not_theirs.status_code == 404
        assert malformed.status_code == 400
        assert defaults.status_code == 200, defaults.text
        assert defaults.json()["flag"] == "deepseek-subagent-source"
        assert defaults.json()["name"] == "DeepSeek Subagent Source"
        assert published.status_code == 200, published.text
        assert published.json()["flag"] == "deepseek-subagent"
        assert published.json()["yours"] is True

        # Another organization cannot take or remove the flag.
        user_router = client.post(
            f"/v1/organizations/{user_org}/routers",
            headers=_headers(user_token),
            json={
                "name": "Mine",
                "enabled_models": [GPT],
                "provider_key_sources": {"openai": "managed"},
            },
        )
        assert user_router.status_code == 201, user_router.text
        taken = client.post(
            f"/v1/organizations/{user_org}/experimental-routers",
            headers=_headers(user_token),
            json={**publish_body, "source_router_id": user_router.json()["id"]},
        )
        not_theirs_to_remove = client.delete(
            f"/v1/organizations/{user_org}/experimental-routers/deepseek-subagent",
            headers=_headers(user_token),
        )
        assert taken.status_code == 400
        assert not_theirs_to_remove.status_code == 404
        client.delete(
            f"{publish_url}/deepseek-subagent-source", headers=_headers(admin_token)
        ).raise_for_status()

        listed = client.get(
            f"/v1/organizations/{user_org}/experimental-routers",
            headers=_headers(user_token),
        )
        assert [item["flag"] for item in listed.json()["experimental_routers"]] == [
            "deepseek-subagent"
        ]
        assert listed.json()["experimental_routers"][0]["yours"] is False

        # A self-hosted gateway runs the template from its spec.
        # No sign-in needed: anyone can run a published template.
        spec = client.get("/v1/router-templates/deepseek-subagent/spec?format=yaml")
        assert spec.status_code == 200, spec.text
        assert client.get("/v1/router-templates/nope/spec").status_code == 404
        assert spec.text.startswith("name: DeepSeek Subagent\n"), spec.text
        assert "Be brief." in spec.text and "sk-admin-only" not in spec.text

        # The user's own OpenAI key comes before Dari credits.
        client.post(
            f"/v1/organizations/{user_org}/credentials/provider-credentials",
            headers=_headers(user_token),
            json={
                "label": "My OpenAI",
                "provider": "openai",
                "auth": {"type": "api_key", "api_key": "sk-user-own"},
            },
        ).raise_for_status()
        applied = client.post(
            f"/v1/organizations/{user_org}/experimental-routers/deepseek-subagent/apply",
            headers=_headers(user_token),
        )
        assert applied.status_code == 200, applied.text
        router = applied.json()
        assert router["name"] == "DeepSeek Subagent"
        assert router["client_key"] == "dari-experiment:deepseek-subagent"
        assert router["enabled_models"] == [GPT, DEEPSEEK]
        assert router["role_models"] == {"main": None, "subagent": DEEPSEEK}
        assert router["role_prompts"]["subagent"] == "Be brief."
        assert router["session_pinning"] is True
        # OpenAI runs on the user's subscription first, then their key.
        assert router["subscription_providers"] == ["openai"]
        assert router["subscription_api_fallback_models"] == [GPT]
        sources = router["provider_key_sources"]
        assert sources.pop("openai") == "user"
        assert set(sources.values()) == {"managed"}
        # Applying does not move any coding agent onto it; the CLI asks first.
        assert router["coding_agents"] == []

        # The admin changes the source; applying again updates the same router.
        client.put(
            f"/v1/organizations/{admin_org}/routers/{source.json()['id']}",
            headers=_headers(admin_token),
            json={
                "name": "DeepSeek Subagent Source",
                "enabled_models": [GPT, DEEPSEEK],
                "provider_keys": {},
                "role_models": {"main": None, "subagent": DEEPSEEK},
                "session_pinning": False,
            },
        ).raise_for_status()
        reapplied = client.post(
            f"/v1/organizations/{user_org}/experimental-routers/deepseek-subagent/apply",
            headers=_headers(user_token),
        )
        assert reapplied.status_code == 200, reapplied.text
        assert reapplied.json()["id"] == router["id"]
        assert reapplied.json()["session_pinning"] is False

        # With BYOK and Dari credits both blocked, a provider no subscription
        # serves has nothing to run on.
        client.post(
            publish_url,
            headers=_headers(admin_token),
            json={**publish_body, "allow_byok": False, "allow_managed": False},
        ).raise_for_status()
        blocked = client.post(
            f"/v1/organizations/{user_org}/experimental-routers/deepseek-subagent/apply",
            headers=_headers(user_token),
        )
        # Not a bad request: the caller needs a subscription first.
        assert blocked.status_code == 424, blocked.text

        unknown = client.post(
            f"/v1/organizations/{user_org}/experimental-routers/nope/apply",
            headers=_headers(user_token),
        )
        assert unknown.status_code == 404

        unpublished = client.delete(
            f"{publish_url}/deepseek-subagent", headers=_headers(admin_token)
        )
        assert unpublished.status_code == 204
        relisted = client.get(
            f"/v1/organizations/{user_org}/experimental-routers",
            headers=_headers(user_token),
        )
        assert relisted.json()["experimental_routers"] == []
        # Routers set up from it keep working.
        kept = client.get(
            f"/v1/organizations/{user_org}/routers/{router['id']}",
            headers=_headers(user_token),
        )
        assert kept.status_code == 200

        # A deleted source router drops out of the list.
        # Dari admins can take down any organization's flag.
        dari_admin_token, _ = _bootstrap(
            client,
            token="header.experiment_dari_admin.sig",
            subject="sup_experiment_dari_admin",
            email="avyay@mupt.ai",
        )
        client.post(
            publish_url, headers=_headers(admin_token), json=publish_body
        ).raise_for_status()
        taken_down = client.delete(
            "/v1/admin/experimental-routers/deepseek-subagent",
            headers=_headers(dari_admin_token),
        )
        assert taken_down.status_code == 204

        client.post(
            publish_url, headers=_headers(admin_token), json=publish_body
        ).raise_for_status()
        client.delete(
            f"/v1/organizations/{admin_org}/routers/{source.json()['id']}",
            headers=_headers(admin_token),
        ).raise_for_status()
        hidden = client.get(
            f"/v1/organizations/{user_org}/experimental-routers",
            headers=_headers(user_token),
        )
        assert hidden.json()["experimental_routers"] == []

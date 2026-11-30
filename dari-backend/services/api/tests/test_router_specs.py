"""A router round-trips through its spec, and applying a spec again updates
the same router while keeping how it is paid for."""

from __future__ import annotations

from tests.helpers import build_test_client, install_test_supabase_user

DEEPSEEK = "deepseek-ai/DeepSeek-V4-Pro-0813"
GPT = "openai/gpt-5.6-sol"
# Fireworks and the OpenCode Go plan serve it.
GLM = "zai-org/GLM-5.3"

SPEC = {
    "name": "Spec Router",
    "models": [
        {"id": GPT, "sources": ["plan", "key"]},
        {"id": DEEPSEEK, "thinking": ["high"], "sources": ["managed"]},
    ],
    "roles": {"subagent": {"model": DEEPSEEK, "prompt": "Be brief."}},
    "routing": {"session_pinning": True, "retries": 2},
    "hosted": {"speculative_routing": False},
}


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_router_spec_round_trips_and_reapplies_in_place() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.spec_user.sig",
            subject="sup_spec_user",
            email="spec-user@example.test",
            display_name="User",
        )
        org = client.post("/v1/me/bootstrap", headers=_headers(token)).json()[
            "organizations"
        ][0]["id"]
        routers = f"/v1/organizations/{org}/routers"
        client.post(
            f"/v1/organizations/{org}/credentials/provider-credentials",
            headers=_headers(token),
            json={
                "label": "My OpenAI",
                "provider": "openai",
                "auth": {"type": "api_key", "api_key": "sk-own"},
            },
        ).raise_for_status()

        created = client.post(
            f"{routers}/apply", headers=_headers(token), json={"spec": SPEC}
        )
        assert created.status_code == 200, created.text
        router = created.json()
        # OpenAI runs on the plan, then the org's own key; DeepSeek on credits.
        assert router["model_sources"] == {GPT: ["plan", "key"], DEEPSEEK: ["managed"]}
        assert set(router["provider_credential_ids"]) == {"openai"}

        spec = client.get(f"{routers}/{router['id']}/spec", headers=_headers(token))
        assert spec.status_code == 200, spec.text
        assert spec.json() == {
            "name": "Spec Router",
            "reset_min_hours": 24,
            "models": [
                {"id": GPT, "sources": ["plan", "key"]},
                {"id": DEEPSEEK, "thinking": ["high"], "sources": ["managed"]},
            ],
            "roles": {"subagent": {"model": DEEPSEEK, "prompt": "Be brief."}},
            "routing": {"session_pinning": True, "retries": 2},
            "hosted": {"speculative_routing": False},
        }

        as_yaml = client.get(
            f"{routers}/{router['id']}/spec?format=yaml", headers=_headers(token)
        )
        assert as_yaml.headers["content-type"].startswith("application/yaml")
        assert as_yaml.text.startswith(
            f"name: Spec Router\nmodels:\n  - id: {GPT}\n    sources: [plan, key]\n"
            f"  - id: {DEEPSEEK}\n    thinking: [high]\n    sources: [managed]\n"
            "reset_min_hours: 24\n"
        ), as_yaml.text

        # Applying the spec again updates the same router and keeps its key.
        reapplied = client.post(
            f"{routers}/apply",
            headers=_headers(token),
            json={"spec": {**SPEC, "routing": {"session_pinning": False}}},
        )
        assert reapplied.status_code == 200, reapplied.text
        assert reapplied.json()["id"] == router["id"]
        assert reapplied.json()["session_pinning"] is False
        assert (
            reapplied.json()["provider_credential_ids"]
            == router["provider_credential_ids"]
        )

        # The YAML file's text applies the same way; a bad file says why.
        from_file = client.post(
            f"{routers}/apply",
            headers=_headers(token),
            json={"spec_yaml": as_yaml.text, "router_id": router["id"]},
        )
        assert from_file.status_code == 200, from_file.text
        assert from_file.json()["session_pinning"] is True
        # Unquoted `off` is a thinking level, not false, both ways.
        off = client.post(
            f"{routers}/apply",
            headers=_headers(token),
            json={
                "spec_yaml": f"name: Off Router\nmodels:\n  - id: {DEEPSEEK}\n    thinking: [off, high]\n    sources: [managed]\n"
            },
        )
        assert off.status_code == 200, off.text
        off_yaml = client.get(
            f"{routers}/{off.json()['id']}/spec?format=yaml", headers=_headers(token)
        ).text
        again = client.post(
            f"{routers}/apply",
            headers=_headers(token),
            json={"spec_yaml": off_yaml, "router_id": off.json()["id"]},
        )
        assert again.status_code == 200, (off_yaml, again.text)

        typo = client.post(
            f"{routers}/apply",
            headers=_headers(token),
            json={"spec_yaml": "name: X\nmodel: [openai/gpt]\n"},
        )
        assert typo.status_code == 400 and "model" in typo.json()["detail"], typo.text

        # Specs a hosted router can't run are refused before anything changes.
        # A bad spec is a 400; one nothing can pay for yet is a 424, which a
        # client answers by connecting a subscription or key.
        refused = {
            "per-agent models": (400, {**SPEC, "agents": {"codex": [GPT]}}),
            "no key yet": (
                424,
                {
                    **SPEC,
                    "name": "Keys Only",
                    "models": [{"id": DEEPSEEK, "sources": ["key"]}],
                    "roles": {},
                },
            ),
        }
        for case, (status, body) in refused.items():
            response = client.post(
                f"{routers}/apply", headers=_headers(token), json={"spec": body}
            )
            assert response.status_code == status, (case, response.text)

        # Two routers with the spec's name: the caller must say which.
        client.post(
            routers,
            headers=_headers(token),
            json={
                "name": "Spec Router",
                "enabled_models": [GPT],
            },
        ).raise_for_status()
        ambiguous = client.post(
            f"{routers}/apply", headers=_headers(token), json={"spec": SPEC}
        )
        assert ambiguous.status_code == 400, ambiguous.text
        by_id = client.post(
            f"{routers}/apply",
            headers=_headers(token),
            json={"spec": SPEC, "router_id": router["id"]},
        )
        assert by_id.status_code == 200, by_id.text


def test_router_spec_model_sources_apply_and_keep() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app,
            token="header.spec_sources.sig",
            subject="sup_spec_sources",
            email="spec-sources@example.test",
            display_name="User",
        )
        org = client.post("/v1/me/bootstrap", headers=_headers(token)).json()[
            "organizations"
        ][0]["id"]
        routers = f"/v1/organizations/{org}/routers"

        def apply(spec_yaml: str, **fields: object):
            return client.post(
                f"{routers}/apply",
                headers=_headers(token),
                json={"spec_yaml": spec_yaml, **fields},
            )

        created = apply(
            f"name: Sources\nmodels:\n  - id: {GPT}\n    sources: [managed, plan]\n"
            f"  - id: {GLM}\n"
        )
        assert created.status_code == 200, created.text
        router = created.json()
        # A model a plan serves gets the plan without sources, and needs no key.
        assert router["model_sources"] == {GPT: ["managed", "plan"], GLM: ["plan"]}

        # One no plan serves gets the router's key, so it needs one.
        no_plan = apply(f"name: No Plan\nmodels:\n  - id: {DEEPSEEK}\n")
        assert no_plan.status_code == 424, no_plan.text
        assert "Fireworks key" in no_plan.text
        assert router["reset_min_hours"] == 24

        reapplied = apply(
            f"name: Sources\nreset_min_hours: 3\nmodels:\n  - id: {GPT}\n"
            f"    sources: [plan, reset]\n  - id: {GLM}\n",
            router_id=router["id"],
        )
        assert reapplied.status_code == 200, reapplied.text
        assert reapplied.json()["model_sources"] == {
            GPT: ["plan", "reset"],
            GLM: ["plan"],
        }
        assert reapplied.json()["reset_min_hours"] == 3

        repeated = apply(
            f"name: Sources\nmodels:\n  - id: {GPT}\n    sources: [plan, plan]\n"
        )
        assert repeated.status_code == 400, repeated.text

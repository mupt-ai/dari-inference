from __future__ import annotations

import asyncio

from agent_host.db import OrganizationMembership
from agent_host.domain import OrganizationRole
from tests.helpers import build_test_client, install_test_supabase_user


def test_agent_preferences_are_server_owned_and_scoped() -> None:
    with build_test_client() as client:
        owner = install_test_supabase_user(
            client.app,
            token="header.owner.payload",
            subject="sup_owner",
            email="owner@example.test",
            display_name="Owner",
        )
        headers = {"Authorization": f"Bearer {owner}"}
        bootstrap = client.post("/v1/me/bootstrap", headers=headers).json()
        organization_id = bootstrap["organizations"][0]["id"]
        base = f"/v1/organizations/{organization_id}/agent-preferences"
        for agent in (
            "claude",
            "codex",
            "opencode",
            "pi",
            "muse",
            "openclaw",
            "hermes",
            "agy",
            "grok",
        ):
            assert client.get(f"{base}/{agent}", headers=headers).json() == {
                "subscription_opt_out": False
            }
            saved = client.put(
                f"{base}/{agent}", headers=headers, json={"subscription_opt_out": True}
            )
            assert saved.status_code == 200
            assert client.get(f"{base}/{agent}", headers=headers).json() == {
                "subscription_opt_out": True
            }
        # Updating one harness does not clear another's saved decision.
        client.put(f"{base}/pi", headers=headers, json={"subscription_opt_out": False})
        assert (
            client.get(f"{base}/claude", headers=headers).json()["subscription_opt_out"]
            is True
        )
        assert (
            client.get(f"{base}/pi", headers=headers).json()["subscription_opt_out"]
            is False
        )

        key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=headers,
            json={"label": "Fresh Computer", "key_type": "management"},
        )
        assert key.status_code == 201, key.text
        key_headers = {"Authorization": f"Bearer {key.json()['api_key']}"}
        fresh = client.get(
            "/v1/organizations/current/agent-preferences/codex", headers=key_headers
        )
        assert fresh.status_code == 200, fresh.text
        assert fresh.json() == {"subscription_opt_out": True}

        other = install_test_supabase_user(
            client.app,
            token="header.other.payload",
            subject="sup_other",
            email="other@example.test",
            display_name="Other",
        )
        other_headers = {"Authorization": f"Bearer {other}"}
        other_bootstrap = client.post("/v1/me/bootstrap", headers=other_headers).json()
        other_org = other_bootstrap["organizations"][0]["id"]
        assert client.get(f"{base}/codex", headers=other_headers).status_code == 403
        assert (
            client.put(
                f"{base}/codex",
                headers=other_headers,
                json={"subscription_opt_out": False},
            ).status_code
            == 403
        )
        assert client.get(
            f"/v1/organizations/{other_org}/agent-preferences/codex",
            headers=other_headers,
        ).json() == {"subscription_opt_out": False}

        # A different member of the same organization has independent choices.
        async def add_member() -> None:
            async with client.app.state.db_session_factory() as session:
                session.add(
                    OrganizationMembership(
                        organization_id=organization_id,
                        user_id=other_bootstrap["user_id"],
                        role=OrganizationRole.MEMBER,
                    )
                )
                await session.commit()

        asyncio.run(add_member())
        assert client.get(f"{base}/codex", headers=other_headers).json() == {
            "subscription_opt_out": False
        }
        assert (
            client.put(
                f"{base}/pi", headers=other_headers, json={"subscription_opt_out": True}
            ).status_code
            == 200
        )
        assert client.get(f"{base}/pi", headers=headers).json() == {
            "subscription_opt_out": False
        }
        assert client.get(f"{base}/unknown", headers=headers).status_code == 422
        assert (
            client.put(
                f"{base}/pi", headers=headers, json={"unexpected": True}
            ).status_code
            == 422
        )
        assert client.get(f"{base}/pi").status_code == 401

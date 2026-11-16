"""Dari Link through the internal routes the routing gateway calls and the
public ones the Dari app's consent page uses."""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from agent_host.db import OrganizationMembership, RoutingRequest
from agent_host.domain import OrganizationRole
from tests.helpers import build_test_client, install_test_supabase_user
from tests.test_credentials import FakeSubscriptionOAuthClient
from tests.test_routing_ingest import _ingest_payload

INTERNAL = {"X-Dari-Internal-Token": "test-routing-internal-token"}
REDIRECT_URI = "https://notes.example/callback"
CHALLENGE = "c" * 43


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_link_grant_lifecycle_and_link_tokens_manage_nothing() -> None:
    # Test keys stay off so an unknown key is refused, as in production.
    with build_test_client(
        allow_test_api_keys=False, routing_log_bucket="test-routing-logs"
    ) as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.link.payload",
            subject="sup_link_123",
            email="link@example.test",
        )
        organization_id = client.post(
            "/v1/me/bootstrap", headers=_bearer(user_token)
        ).json()["organizations"][0]["id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        started = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_bearer(user_token),
            json={"provider": "openai_codex"},
        )
        connected = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
            headers=_bearer(user_token),
            json={
                "session_token": started.json()["session_token"],
                "authorization_response": "",
            },
        ).json()
        personal_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_bearer(user_token),
            json={"device_name": "laptop"},
        ).json()["api_key"]

        registered = client.post(
            "/internal/link/apps",
            headers=INTERNAL,
            json={
                "api_key": personal_key,
                "name": "Notes",
                "redirect_uris": [REDIRECT_URI],
            },
        )
        assert registered.status_code == 201
        client_id = registered.json()["client_id"]
        assert client.post(
            "/internal/link/apps/lookup",
            headers=INTERNAL,
            json={"client_id": client_id},
        ).json()["app"] == {
            "client_id": client_id,
            "name": "Notes",
            "redirect_uris": [REDIRECT_URI],
            "confidential": False,
        }
        assert client.post(
            "/internal/link/apps/lookup",
            headers=INTERNAL,
            json={"client_id": "lnk_missing"},
        ).json() == {"app": None}
        # The user approves on the Dari app, signed in: no key is asked for.
        consent_url = f"/v1/organizations/{organization_id}/link/consent"
        consent = client.get(
            consent_url,
            headers=_bearer(user_token),
            params={"client_id": client_id, "redirect_uri": REDIRECT_URI},
        )
        assert consent.status_code == 200
        assert consent.json()["app"] == {
            "client_id": client_id,
            "name": "Notes",
            "redirect_host": "notes.example",
        }
        plans = consent.json()["plans"]
        assert [item["id"] for item in plans] == [connected["id"]]
        assert (plans[0]["kind"], plans[0]["title"], plans[0]["provider"]) == (
            "openai_codex",
            "ChatGPT",
            "openai_codex",
        )
        assert (plans[0]["serves"], plans[0]["usable"]) == ("any_app", True)
        assert (
            client.get(
                consent_url,
                params={"client_id": client_id, "redirect_uri": REDIRECT_URI},
            ).status_code
            == 401
        )
        unknown_app = client.get(
            consent_url,
            headers=_bearer(user_token),
            params={
                "client_id": client_id,
                "redirect_uri": "https://attacker.example/cb",
            },
        )
        assert unknown_app.status_code == 404

        approval = {
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "code_challenge": CHALLENGE,
        }
        unknown_redirect = client.post(
            consent_url,
            headers=_bearer(user_token),
            json={
                **approval,
                "redirect_uri": "https://attacker.example/cb",
                "credential_ids": [connected["id"]],
            },
        )
        assert unknown_redirect.status_code == 400
        assert unknown_redirect.json()["detail"] == "Unknown app or redirect URI."
        code = client.post(
            consent_url,
            headers=_bearer(user_token),
            json={
                **approval,
                "credential_ids": [connected["id"]],
                "budget": [{"window_minutes": 10080, "max_tokens": 500000}],
            },
        ).json()["code"]
        exchange = {
            "client_id": client_id,
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_challenge": CHALLENGE,
        }
        tokens = client.post(
            "/internal/link/token/code", headers=INTERNAL, json=exchange
        )
        assert tokens.status_code == 200
        assert tokens.json()["expires_in"] == 3600
        replayed = client.post(
            "/internal/link/token/code", headers=INTERNAL, json=exchange
        )
        assert replayed.status_code == 400
        assert replayed.json()["detail"]["code"] == "invalid_grant"

        refresh = {
            "client_id": client_id,
            "refresh_token": tokens.json()["refresh_token"],
        }
        refreshed = client.post(
            "/internal/link/token/refresh", headers=INTERNAL, json=refresh
        )
        assert refreshed.status_code == 200
        access_token = refreshed.json()["access_token"]
        # A second refresh with the rotated token lost a race: refused, and
        # the grant lives on.
        raced = client.post(
            "/internal/link/token/refresh", headers=INTERNAL, json=refresh
        )
        assert raced.status_code == 400
        assert raced.json()["detail"]["code"] == "refresh_race"

        # A child token serves one model and cannot read the grant.
        child = client.post(
            "/internal/link/token/exchange",
            headers=INTERNAL,
            json={
                "client_id": client_id,
                "subject_token": access_token,
                "models": [{"model": "openai/gpt-5.6-terra", "thinking": "high"}],
                "expires_in": 43200,
                "tags": {"run": "r1"},
            },
        )
        assert child.status_code == 200
        assert child.json()["access_token"].startswith("dlk_ct_")
        child_resolved = client.post(
            "/internal/routing/routers/default/resolve",
            headers=INTERNAL,
            json={"api_key": child.json()["access_token"]},
        ).json()
        assert child_resolved["enabled_models"] == ["openai/gpt-5.6-terra"]
        assert child_resolved["link_pins"] == [
            {"model": "openai/gpt-5.6-terra", "thinking": "high"}
        ]
        assert child_resolved["link_tags"] == {"run": "r1"}
        child_grant = client.post(
            "/internal/link/grant",
            headers=INTERNAL,
            json={"access_token": child.json()["access_token"]},
        )
        assert child_grant.status_code == 403
        assert child_grant.json()["detail"]["code"] == "permission_denied"
        too_long = client.post(
            "/internal/link/token/exchange",
            headers=INTERNAL,
            json={
                "client_id": client_id,
                "subject_token": access_token,
                "models": [{"model": "openai/gpt-5.6-terra"}],
                "expires_in": 43201,
            },
        )
        assert too_long.status_code == 422

        # The app sees its grant and the plans it names.
        grant = client.post(
            "/internal/link/grant",
            headers=INTERNAL,
            json={"access_token": access_token},
        ).json()["grant"]
        assert grant["client_id"] == client_id
        assert grant["app_name"] == "Notes"
        assert [item["id"] for item in grant["subscriptions"]] == [connected["id"]]
        assert grant["subscriptions"][0]["unavailable_until"] is None
        assert "account_email" in grant["subscriptions"][0]
        # Nothing reported yet: no windows, and no tokens of the budget used.
        assert grant["subscriptions"][0]["usage"] == []
        assert grant["budget"] == [
            {
                "window_minutes": 10080,
                "max_tokens": 500000,
                "used_tokens": 0,
                "resets_at": None,
            }
        ]
        assert client.post(
            "/internal/link/grant",
            headers=INTERNAL,
            json={"access_token": "dlk_at_unknown"},
        ).json() == {"grant": None}

        # The routing report of a link request records its usage, which the
        # app reads back by tag; a child token cannot read it.
        router_id = client.get(
            f"/v1/organizations/{organization_id}/routers", headers=_bearer(user_token)
        ).json()["routers"][0]["id"]
        for request_id, trial in (("link-usage-1", "1"), ("link-usage-2", "2")):
            ingested = client.post(
                "/internal/routing/requests",
                headers=INTERNAL,
                json={
                    **_ingest_payload(
                        organization_id=organization_id,
                        router_id=router_id,
                        request_id=request_id,
                    ),
                    "link": {
                        "grant_id": grant["id"],
                        "thinking": "high",
                        "tags": {"run": "r1", "trial": trial},
                    },
                },
            )
            assert ingested.status_code == 202, ingested.text
        usage = client.post(
            "/internal/link/usage",
            headers=INTERNAL,
            json={"access_token": access_token, "tags": {"trial": "2"}},
        ).json()["usage"]
        assert usage == {
            "requests": 1,
            "errors": 0,
            "input_tokens": 10,
            "output_tokens": 40,
            "cache_read_tokens": 2000,
            "cache_write_tokens": 500,
            "by_tag": None,
            "by_model": [
                {
                    "model": "openai/gpt-5.6-sol",
                    "thinking": "high",
                    "requests": 1,
                    "errors": 0,
                    "input_tokens": 10,
                    "output_tokens": 40,
                    "cache_read_tokens": 2000,
                    "cache_write_tokens": 500,
                }
            ],
        }
        assert (
            client.post(
                "/internal/link/usage",
                headers=INTERNAL,
                json={"access_token": access_token, "tags": {"run": "r1"}},
            ).json()["usage"]["requests"]
            == 2
        )
        child_usage = client.post(
            "/internal/link/usage",
            headers=INTERNAL,
            json={"access_token": child.json()["access_token"], "tags": {}},
        )
        assert child_usage.status_code == 403
        assert client.post(
            "/internal/link/usage",
            headers=INTERNAL,
            json={"access_token": "dlk_at_unknown"},
        ).json() == {"usage": None}

        # A link token is not a Dari key: management routes, the `current`
        # organization shortcut, named routers, grant management, and the
        # Auto Router API all refuse it.
        assert (
            client.get(
                "/v1/organizations/current/api-keys", headers=_bearer(access_token)
            ).status_code
            == 401
        )
        assert (
            client.get(
                f"/v1/organizations/{organization_id}/api-keys",
                headers=_bearer(access_token),
            ).status_code
            == 401
        )
        routers = client.get(
            f"/v1/organizations/{organization_id}/routers", headers=_bearer(user_token)
        ).json()["routers"]
        assert (
            client.post(
                f"/internal/routing/routers/{routers[0]['id']}/resolve",
                headers=INTERNAL,
                json={"api_key": access_token},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/internal/link/grants",
                headers=INTERNAL,
                json={"api_key": access_token},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/internal/routing/auto-router/authorize",
                headers=INTERNAL,
                json={"api_key": access_token},
            ).status_code
            == 401
        )

        grants = client.post(
            "/internal/link/grants", headers=INTERNAL, json={"api_key": personal_key}
        ).json()["grants"]
        assert [(grant["app_name"], grant["credential_ids"]) for grant in grants] == [
            ("Notes", [connected["id"]])
        ]
        assert grants[0]["budget"] == [{"window_minutes": 10080, "max_tokens": 500000}]
        # The user changes the budget; only their own grants.
        budget = client.post(
            "/internal/link/grants/budget",
            headers=INTERNAL,
            json={
                "api_key": personal_key,
                "grant_id": grants[0]["id"],
                "budget": [{"window_minutes": 300, "max_tokens": 80000}],
            },
        )
        assert budget.json() == {"updated": True}
        assert client.post(
            "/internal/link/grants", headers=INTERNAL, json={"api_key": personal_key}
        ).json()["grants"][0]["budget"] == [
            {"window_minutes": 300, "max_tokens": 80000}
        ]
        assert client.post(
            "/internal/link/grants/budget",
            headers=INTERNAL,
            json={"api_key": personal_key, "grant_id": "lgr_nope", "budget": []},
        ).json() == {"updated": False}
        revoked = client.post(
            "/internal/link/grants/revoke",
            headers=INTERNAL,
            json={"api_key": personal_key, "grant_id": grants[0]["id"]},
        )
        assert revoked.json() == {"revoked": True}
        for dead_token in (access_token, child.json()["access_token"]):
            dead = client.post(
                "/internal/routing/routers/default/resolve",
                headers=INTERNAL,
                json={"api_key": dead_token},
            )
            assert dead.status_code == 401
            assert dead.json()["detail"]["code"] == "grant_revoked"
            assert dead.json()["detail"]["revoked_by"] == "user"
            assert dead.json()["detail"]["revoked_at"]
        assert (
            client.post(
                "/internal/link/token/refresh",
                headers=INTERNAL,
                json={**refresh, "refresh_token": refreshed.json()["refresh_token"]},
            ).status_code
            == 400
        )
        assert client.post(
            "/internal/link/grants", headers=INTERNAL, json={"api_key": personal_key}
        ).json() == {"grants": []}

        # An app registers itself without a key and revokes its own grant.
        opened = client.post(
            "/internal/link/apps",
            headers=INTERNAL,
            json={"name": "Open App", "redirect_uris": [REDIRECT_URI]},
        )
        assert opened.status_code == 201
        open_id = opened.json()["client_id"]
        # A server registers itself the same way as a confidential client.
        opened_confidential = client.post(
            "/internal/link/apps",
            headers=INTERNAL,
            json={
                "name": "Open Server",
                "redirect_uris": [REDIRECT_URI],
                "confidential": True,
            },
        )
        assert opened_confidential.status_code == 201
        assert opened_confidential.json()["client_secret"].startswith("dlk_cs_")
        open_code = client.post(
            consent_url,
            headers=_bearer(user_token),
            json={
                **approval,
                "client_id": open_id,
                "credential_ids": [connected["id"]],
            },
        ).json()["code"]
        open_tokens = client.post(
            "/internal/link/token/code",
            headers=INTERNAL,
            json={**exchange, "client_id": open_id, "code": open_code},
        ).json()
        assert client.post(
            "/internal/link/revoke",
            headers=INTERNAL,
            json={"client_id": client_id, "token": open_tokens["refresh_token"]},
        ).json() == {"revoked": False}
        assert client.post(
            "/internal/link/revoke",
            headers=INTERNAL,
            json={"client_id": open_id, "token": open_tokens["refresh_token"]},
        ).json() == {"revoked": True}
        revoked_grant = client.post(
            "/internal/link/grant",
            headers=INTERNAL,
            json={"access_token": open_tokens["access_token"]},
        )
        assert revoked_grant.status_code == 401
        assert revoked_grant.json()["detail"]["code"] == "grant_revoked"
        assert revoked_grant.json()["detail"]["revoked_by"] == "app"

        # A confidential client proves its secret and keeps its refresh token.
        confidential = client.post(
            "/internal/link/apps",
            headers=INTERNAL,
            json={
                "api_key": personal_key,
                "name": "Server",
                "redirect_uris": [REDIRECT_URI],
                "confidential": True,
            },
        ).json()
        assert confidential["confidential"] is True
        # A developer may register with an organization key that is no one's own.
        organization_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_bearer(user_token),
            json={"label": "Link apps", "key_type": "management"},
        ).json()["api_key"]
        developer_app = client.post(
            "/internal/link/apps",
            headers=INTERNAL,
            json={
                "api_key": organization_key,
                "name": "Bench",
                "redirect_uris": [REDIRECT_URI],
                "confidential": True,
            },
        )
        assert developer_app.status_code == 201
        assert developer_app.json()["client_secret"].startswith("dlk_cs_")
        secret = confidential["client_secret"]
        assert secret.startswith("dlk_cs_")
        server = {"client_id": confidential["client_id"], "client_secret": secret}
        server_code = client.post(
            consent_url,
            headers=_bearer(user_token),
            json={
                **approval,
                "client_id": confidential["client_id"],
                "credential_ids": [connected["id"]],
            },
        ).json()["code"]
        server_exchange = {**exchange, **server, "code": server_code}
        no_secret = client.post(
            "/internal/link/token/code",
            headers=INTERNAL,
            json={**server_exchange, "client_secret": None},
        )
        assert no_secret.status_code == 400
        assert no_secret.json()["detail"]["code"] == "invalid_client"
        server_tokens = client.post(
            "/internal/link/token/code", headers=INTERNAL, json=server_exchange
        ).json()
        for _ in range(2):
            again = client.post(
                "/internal/link/token/refresh",
                headers=INTERNAL,
                json={**server, "refresh_token": server_tokens["refresh_token"]},
            )
            assert again.status_code == 200
            assert again.json()["refresh_token"] == server_tokens["refresh_token"]
            assert again.json()["access_token"] != server_tokens["access_token"]
        wrong_secret = client.post(
            "/internal/link/revoke",
            headers=INTERNAL,
            json={
                "client_id": confidential["client_id"],
                "client_secret": "dlk_cs_wrong",
                "token": server_tokens["refresh_token"],
            },
        )
        assert wrong_secret.json()["detail"]["code"] == "invalid_client"


def test_link_routes_require_the_internal_token() -> None:
    with build_test_client() as client:
        response = client.post(
            "/internal/link/apps/lookup", json={"client_id": "lnk_1"}
        )
    assert response.status_code == 401


def _connect(client, organization_id: str, token: str, provider: str) -> dict:
    started = client.post(
        f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
        headers=_bearer(token),
        json={"provider": provider},
    )
    return client.post(
        f"/v1/organizations/{organization_id}/credentials/oauth/sessions/complete",
        headers=_bearer(token),
        json={
            "session_token": started.json()["session_token"],
            "authorization_response": (
                "" if provider == "openai_codex" else f"{provider}-code"
            ),
        },
    ).json()


def test_the_signed_in_user_connects_apps_and_developers_register_them() -> None:
    with build_test_client(
        allow_test_api_keys=False, routing_log_bucket="test-routing-logs"
    ) as client:
        owner = install_test_supabase_user(
            client.app,
            token="header.owner.payload",
            subject="sup_owner",
            email="owner@example.test",
        )
        outsider = install_test_supabase_user(
            client.app,
            token="header.outsider.payload",
            subject="sup_outsider",
            email="outsider@example.test",
        )
        organization_id = client.post(
            "/v1/me/bootstrap", headers=_bearer(owner)
        ).json()["organizations"][0]["id"]
        client.post("/v1/me/bootstrap", headers=_bearer(outsider))
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        codex = _connect(client, organization_id, owner, "openai_codex")
        claude = _connect(client, organization_id, owner, "anthropic_claude_code")
        link = f"/v1/organizations/{organization_id}/link"

        # A developer registers an app in the Dari app: no CLI, no key.
        bad = client.post(
            f"{link}/apps",
            headers=_bearer(owner),
            json={"name": "Bench", "redirect_uris": ["http://bench.example/cb"]},
        )
        assert bad.status_code == 400
        registered = client.post(
            f"{link}/apps",
            headers=_bearer(owner),
            json={
                "name": " Bench ",
                "redirect_uris": [REDIRECT_URI, "http://localhost:3000/cb"],
                "confidential": True,
            },
        )
        assert registered.status_code == 201
        app = registered.json()
        assert app["name"] == "Bench"
        assert app["client_secret"].startswith("dlk_cs_")
        listed = client.get(f"{link}/apps", headers=_bearer(owner)).json()["apps"]
        assert [(item["client_id"], item["confidential"]) for item in listed] == [
            (app["client_id"], True)
        ]
        # The secret is shown once.
        assert listed[0]["client_secret"] is None
        # Someone outside the organization sees and registers no apps, and
        # consents with only their own plans, whatever organization the path
        # names.
        assert client.get(f"{link}/apps", headers=_bearer(outsider)).status_code == 403
        request = {"client_id": app["client_id"], "redirect_uri": REDIRECT_URI}
        assert (
            client.get(
                f"{link}/consent", headers=_bearer(outsider), params=request
            ).json()["plans"]
            == []
        )

        # The consent page offers the plans the app asked for, and marks a
        # Claude plan unusable unless the app runs Claude Code.
        plans = client.get(
            f"{link}/consent", headers=_bearer(owner), params=request
        ).json()["plans"]
        assert {plan["id"]: (plan["serves"], plan["usable"]) for plan in plans} == {
            codex["id"]: ("any_app", True),
            claude["id"]: ("claude_code", False),
        }
        only_codex = client.get(
            f"{link}/consent",
            headers=_bearer(owner),
            params={**request, "plans": "openai_codex"},
        ).json()["plans"]
        assert [plan["id"] for plan in only_codex] == [codex["id"]]
        runs_claude = client.get(
            f"{link}/consent",
            headers=_bearer(owner),
            params={**request, "client": "claude_code codex"},
        ).json()["plans"]
        assert all(plan["usable"] for plan in runs_claude)

        approval = {**request, "code_challenge": CHALLENGE}
        # A plan the app cannot use, or did not ask for, is refused.
        for refused in (
            {"credential_ids": [claude["id"]]},
            {"credential_ids": [codex["id"]], "plans": ["anthropic_claude_code"]},
        ):
            response = client.post(
                f"{link}/consent", headers=_bearer(owner), json={**approval, **refused}
            )
            assert response.status_code == 400
            assert response.json()["detail"] == (
                "Bench cannot use one of the plans you chose."
            )
        approved = client.post(
            f"{link}/consent",
            headers=_bearer(owner),
            json={
                **approval,
                "credential_ids": [codex["id"], claude["id"]],
                "clients": ["claude_code"],
                "budget": [{"window_minutes": 10080, "max_tokens": 500000}],
            },
        )
        assert approved.status_code == 200
        tokens = client.post(
            "/internal/link/token/code",
            headers=INTERNAL,
            json={
                **approval,
                "client_secret": app["client_secret"],
                "code": approved.json()["code"],
            },
        )
        assert tokens.status_code == 200

        # Connected Apps: what the user shared, its budget, and its usage.
        grants = client.get(f"{link}/grants", headers=_bearer(owner)).json()["grants"]
        assert len(grants) == 1
        grant = grants[0]
        assert grant["app_name"] == "Bench"
        assert {plan["provider"] for plan in grant["plans"]} == {
            "openai_codex",
            "anthropic_claude_code",
        }
        assert grant["budget"] == [
            {
                "window_minutes": 10080,
                "max_tokens": 500000,
                "used_tokens": 0,
                "resets_at": None,
            }
        ]
        assert grant["usage"]["requests"] == 0
        router_id = client.get(
            f"/v1/organizations/{organization_id}/routers", headers=_bearer(owner)
        ).json()["routers"][0]["id"]
        ingested = client.post(
            "/internal/routing/requests",
            headers=INTERNAL,
            json={
                **_ingest_payload(
                    organization_id=organization_id,
                    router_id=router_id,
                    request_id="link-app-usage-1",
                ),
                "link": {"grant_id": grant["id"], "thinking": "high", "tags": {}},
            },
        )
        assert ingested.status_code == 202, ingested.text
        used = client.get(f"{link}/grants", headers=_bearer(owner)).json()["grants"][0]
        assert used["usage"]["requests"] == 1
        assert used["usage"]["output_tokens"] > 0
        assert client.get(f"{link}/grants", headers=_bearer(outsider)).json() == {
            "grants": []
        }
        access_token = tokens.json()["access_token"]
        # One request's usage, by the gateway's request id.
        for request_id, count in (("link-app-usage-1", 1), ("nope", 0)):
            one = client.post(
                "/internal/link/usage",
                headers=INTERNAL,
                json={"access_token": access_token, "request_id": request_id},
            )
            assert one.status_code == 200
            assert one.json()["usage"]["requests"] == count
        # The app sees who approved the grant.
        detail = client.post(
            "/internal/link/grant",
            headers=INTERNAL,
            json={"access_token": access_token},
        ).json()["grant"]
        assert detail["user"] == {"email": "owner@example.test", "name": "User"}

        # Update mode: the consent page opens on the grant as it stands, and
        # saving changes it in place; its tokens keep working.
        updating = {**request, "grant_id": grant["id"]}
        current = client.get(f"{link}/consent", headers=_bearer(owner), params=updating)
        assert current.status_code == 200
        assert sorted(current.json()["grant"]["credential_ids"]) == sorted(
            [codex["id"], claude["id"]]
        )
        assert (
            client.get(
                f"{link}/consent",
                headers=_bearer(owner),
                params={**request, "grant_id": "lgr_nope"},
            ).status_code
            == 404
        )
        updated = client.post(
            f"{link}/consent",
            headers=_bearer(owner),
            json={**approval, "grant_id": grant["id"], "credential_ids": [codex["id"]]},
        )
        assert updated.status_code == 200
        assert (
            client.post(
                f"{link}/consent",
                headers=_bearer(owner),
                json={
                    **approval,
                    "grant_id": "lgr_nope",
                    "credential_ids": [codex["id"]],
                },
            ).status_code
            == 400
        )
        after = client.post(
            "/internal/link/grant",
            headers=INTERNAL,
            json={"access_token": access_token},
        ).json()["grant"]
        assert after["id"] == grant["id"]
        assert [item["id"] for item in after["subscriptions"]] == [codex["id"]]
        more = client.post(
            "/internal/link/token/code",
            headers=INTERNAL,
            json={
                **approval,
                "client_secret": app["client_secret"],
                "code": updated.json()["code"],
            },
        )
        assert more.status_code == 200
        assert client.get(f"{link}/grants", headers=_bearer(owner)).json()["grants"][0][
            "credential_ids"
        ] == [codex["id"]]

        budget = client.put(
            f"{link}/grants/{grant['id']}/budget",
            headers=_bearer(owner),
            json={"budget": []},
        )
        assert budget.json() == {"updated": True}
        assert (
            client.get(f"{link}/grants", headers=_bearer(owner)).json()["grants"][0][
                "budget"
            ]
            == []
        )
        assert (
            client.put(
                f"{link}/grants/lgr_nope/budget",
                headers=_bearer(owner),
                json={"budget": []},
            ).status_code
            == 404
        )
        # Only five-hour and weekly windows, each with a positive token cap.
        for invalid in (
            {"window_minutes": 60, "max_tokens": 1000},
            {"window_minutes": 300, "max_tokens": 0},
        ):
            assert (
                client.put(
                    f"{link}/grants/{grant['id']}/budget",
                    headers=_bearer(owner),
                    json={"budget": [invalid]},
                ).status_code
                == 422
            )
        revoked = client.delete(f"{link}/grants/{grant['id']}", headers=_bearer(owner))
        assert revoked.json() == {"revoked": True}
        assert (
            client.delete(
                f"{link}/grants/{grant['id']}", headers=_bearer(owner)
            ).status_code
            == 404
        )
        assert client.get(f"{link}/grants", headers=_bearer(owner)).json() == {
            "grants": []
        }
        dead = client.post(
            "/internal/routing/routers/default/resolve",
            headers=INTERNAL,
            json={"api_key": tokens.json()["access_token"]},
        )
        assert dead.status_code == 401
        assert dead.json()["detail"]["code"] == "grant_revoked"


class _KeyChecker:
    """The provider refuses exactly these keys."""

    def __init__(self, rejected: set[str]) -> None:
        self.rejected = rejected

    async def rejects(self, *, provider: str, key: str) -> bool:
        return key in self.rejected


def test_link_keys_history_and_the_personal_organization() -> None:
    with build_test_client(
        allow_test_api_keys=False, routing_log_bucket="test-routing-logs"
    ) as client:
        user = install_test_supabase_user(
            client.app,
            token="header.keys.payload",
            subject="sup_keys",
            email="keys@example.test",
        )
        personal_id = client.post("/v1/me/bootstrap", headers=_bearer(user)).json()[
            "organizations"
        ][0]["id"]
        team_id = client.post(
            "/v1/organizations", headers=_bearer(user), json={"name": "Team"}
        ).json()["id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        client.app.state.organization_credential_service._key_checker = _KeyChecker(
            {"sk-or-revoked"}
        )
        codex = _connect(client, personal_id, user, "openai_codex")
        app = client.post(
            f"/v1/organizations/{team_id}/link/apps",
            headers=_bearer(user),
            json={"name": "Notes", "redirect_uris": [REDIRECT_URI]},
        ).json()
        # The consent page may name any of the user's organizations; plans,
        # keys, and grants are the user's own.
        link = f"/v1/organizations/{team_id}/link"

        # Only a signed-in user manages Link: an API key is refused.
        cli_key = client.post(
            f"/v1/organizations/{personal_id}/managed-cli-key/ensure",
            headers=_bearer(user),
            json={"device_name": "laptop"},
        ).json()["api_key"]
        for method, path in (
            ("GET", "/grants"),
            ("POST", "/keys"),
            ("DELETE", f"/plans/{codex['id']}"),
        ):
            refused = client.request(
                method,
                f"/v1/organizations/current/link{path}",
                headers=_bearer(cli_key),
                json={"provider": "openrouter", "api_key": "sk-or-1"},
            )
            assert refused.status_code == 403, path

        # The user adds an API key once its provider accepts it.
        for provider, key, detail in (
            ("fal", "sk-fal-1", "Dari Link takes no API keys for fal."),
            ("openrouter", "sk-or-revoked", "openrouter rejected this API key."),
        ):
            bad = client.post(
                f"{link}/keys",
                headers=_bearer(user),
                json={"provider": provider, "api_key": key},
            )
            assert bad.status_code == 400
            assert bad.json()["detail"].startswith(detail)
        added = client.post(
            f"{link}/keys",
            headers=_bearer(user),
            json={"provider": "openrouter", "api_key": "sk-or-secret-4f2a"},
        )
        assert added.status_code == 201
        key = added.json()
        assert (key["kind"], key["provider"], key["title"], key["label"]) == (
            "api_key",
            "openrouter",
            "OpenRouter",
            "Key ending 4f2a",
        )
        assert "sk-or-secret" not in added.text

        # The consent page offers what the app asked for: here, only keys.
        request = {"client_id": app["client_id"], "redirect_uri": REDIRECT_URI}
        everything = client.get(
            f"{link}/consent", headers=_bearer(user), params=request
        ).json()
        assert [plan["id"] for plan in everything["plans"]] == [codex["id"], key["id"]]
        assert everything["connectable"] == ["openai_codex", "opencode_go"]
        assert {"openai", "openrouter", "vercel-ai-gateway"} <= {
            provider["id"] for provider in everything["key_providers"]
        }
        only_keys = client.get(
            f"{link}/consent",
            headers=_bearer(user),
            params={**request, "plans": "api_key", "key_providers": "openrouter"},
        ).json()
        assert [plan["id"] for plan in only_keys["plans"]] == [key["id"]]
        assert only_keys["connectable"] == []
        assert only_keys["key_providers"] == [
            {"id": "openrouter", "name": "OpenRouter"}
        ]

        approval = {**request, "code_challenge": CHALLENGE}
        code = client.post(
            f"{link}/consent",
            headers=_bearer(user),
            json={**approval, "credential_ids": [codex["id"], key["id"]]},
        ).json()["code"]
        access_token = client.post(
            "/internal/link/token/code",
            headers=INTERNAL,
            json={**approval, "code": code},
        ).json()["access_token"]

        # The app sees the key as a plan, never the key itself.
        detail = client.post(
            "/internal/link/grant",
            headers=INTERNAL,
            json={"access_token": access_token},
        )
        plans = {plan["id"]: plan for plan in detail.json()["grant"]["subscriptions"]}
        assert (plans[key["id"]]["kind"], plans[key["id"]]["provider"]) == (
            "api_key",
            "openrouter",
        )
        assert plans[codex["id"]]["kind"] == "openai_codex"
        assert "sk-or-secret" not in detail.text

        # The grant routes in the personal organization and, by default,
        # saves no history.
        def resolve() -> dict:
            return client.post(
                "/internal/routing/routers/default/resolve",
                headers=INTERNAL,
                json={"api_key": access_token},
            ).json()

        resolved = resolve()
        assert resolved["organization_id"] == personal_id
        assert resolved["zdr"] is True
        [grant] = client.get(f"{link}/grants", headers=_bearer(user)).json()["grants"]
        assert grant["save_history"] is False
        assert {plan["kind"] for plan in grant["plans"]} == {"openai_codex", "api_key"}

        # A request reported without ZDR is still stored ZDR while the grant
        # saves no history.
        ingested = client.post(
            "/internal/routing/requests",
            headers=INTERNAL,
            json={
                **_ingest_payload(
                    organization_id=personal_id,
                    router_id=resolved["router_id"],
                    request_id="link-zdr-1",
                ),
                "link": {"grant_id": grant["id"], "thinking": None, "tags": {}},
            },
        )
        assert ingested.status_code == 202, ingested.text

        async def stored_zdr() -> bool:
            async with client.app.state.db_session_factory() as session:
                return await session.scalar(
                    select(RoutingRequest.zdr).where(
                        RoutingRequest.request_id == "link-zdr-1"
                    )
                )

        assert asyncio.run(stored_zdr()) is True

        history = client.put(
            f"{link}/grants/{grant['id']}/history",
            headers=_bearer(user),
            json={"save_history": True},
        )
        assert history.json() == {"updated": True}
        assert resolve()["zdr"] is False
        assert (
            client.put(
                f"{link}/grants/lgr_nope/history",
                headers=_bearer(user),
                json={"save_history": True},
            ).status_code
            == 404
        )

        # Removing a plan takes it from the grant; removing the last ends it.
        removed = client.delete(f"{link}/plans/{key['id']}", headers=_bearer(user))
        assert removed.json() == {"id": key["id"], "removed": True}
        assert client.get(f"{link}/grants", headers=_bearer(user)).json()["grants"][0][
            "credential_ids"
        ] == [codex["id"]]
        client.delete(f"{link}/plans/{codex['id']}", headers=_bearer(user))
        assert client.get(f"{link}/grants", headers=_bearer(user)).json() == {
            "grants": []
        }
        assert resolve()["detail"]["code"] == "grant_revoked"
        assert (
            client.delete(
                f"{link}/plans/{key['id']}", headers=_bearer(user)
            ).status_code
            == 404
        )


def test_admins_disable_apps_and_rotate_their_secrets() -> None:
    with build_test_client(
        allow_test_api_keys=False, routing_log_bucket="test-routing-logs"
    ) as client:
        owner = install_test_supabase_user(
            client.app,
            token="header.admin.payload",
            subject="sup_admin",
            email="admin@example.test",
        )
        member = install_test_supabase_user(
            client.app,
            token="header.member.payload",
            subject="sup_member",
            email="member@example.test",
        )
        organization_id = client.post(
            "/v1/me/bootstrap", headers=_bearer(owner)
        ).json()["organizations"][0]["id"]
        member_id = client.post("/v1/me/bootstrap", headers=_bearer(member)).json()[
            "user_id"
        ]

        async def add_member() -> None:
            async with client.app.state.db_session_factory() as session:
                session.add(
                    OrganizationMembership(
                        organization_id=organization_id,
                        user_id=member_id,
                        role=OrganizationRole.MEMBER,
                    )
                )
                await session.commit()

        asyncio.run(add_member())
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        codex = _connect(client, organization_id, owner, "openai_codex")
        link = f"/v1/organizations/{organization_id}/link"
        app = client.post(
            f"{link}/apps",
            headers=_bearer(owner),
            json={
                "name": "Bench",
                "redirect_uris": [REDIRECT_URI],
                "confidential": True,
            },
        ).json()
        app_path = f"{link}/apps/{app['client_id']}"

        # A member who is not an admin registers, rotates, and disables nothing.
        member_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_bearer(member),
            json={"device_name": "laptop"},
        ).json()["api_key"]
        registered = client.post(
            "/internal/link/apps",
            headers=INTERNAL,
            json={
                "api_key": member_key,
                "name": "Sneaky",
                "redirect_uris": [REDIRECT_URI],
            },
        )
        assert registered.status_code == 403
        assert registered.json()["detail"]["code"] == "permission_denied"
        assert client.delete(app_path, headers=_bearer(member)).status_code == 403
        assert (
            client.post(f"{app_path}/secret", headers=_bearer(member)).status_code
            == 403
        )

        # An admin rotates the secret with their organization key, as
        # through the API; the old secret stops at once.
        owner_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_bearer(owner),
            json={"device_name": "laptop"},
        ).json()["api_key"]
        rotated = client.post(
            f"/v1/organizations/current/link/apps/{app['client_id']}/secret",
            headers=_bearer(owner_key),
        )
        assert rotated.status_code == 200
        secret = rotated.json()["client_secret"]
        assert secret.startswith("dlk_cs_") and secret != app["client_secret"]
        request = {"client_id": app["client_id"], "redirect_uri": REDIRECT_URI}
        approval = {**request, "code_challenge": CHALLENGE}
        code = client.post(
            f"{link}/consent",
            headers=_bearer(owner),
            json={**approval, "credential_ids": [codex["id"]]},
        ).json()["code"]
        stale = client.post(
            "/internal/link/token/code",
            headers=INTERNAL,
            json={**approval, "code": code, "client_secret": app["client_secret"]},
        )
        assert stale.json()["detail"]["code"] == "invalid_client"
        tokens = client.post(
            "/internal/link/token/code",
            headers=INTERNAL,
            json={**approval, "code": code, "client_secret": secret},
        ).json()

        # Disabling ends its grants and refuses it everywhere.
        disabled = client.delete(app_path, headers=_bearer(owner))
        assert disabled.json() == {"client_id": app["client_id"], "disabled": True}
        assert (
            client.delete(f"{link}/apps/lnk_nope", headers=_bearer(owner)).status_code
            == 404
        )
        assert client.post(
            "/internal/link/apps/lookup",
            headers=INTERNAL,
            json={"client_id": app["client_id"]},
        ).json() == {"app": None}
        assert (
            client.get(
                f"{link}/consent", headers=_bearer(owner), params=request
            ).status_code
            == 404
        )
        refreshed = client.post(
            "/internal/link/token/refresh",
            headers=INTERNAL,
            json={
                "client_id": app["client_id"],
                "client_secret": secret,
                "refresh_token": tokens["refresh_token"],
            },
        )
        assert refreshed.json()["detail"]["code"] == "invalid_client"
        [listed] = client.get(f"{link}/apps", headers=_bearer(owner)).json()["apps"]
        assert listed["disabled_at"] is not None
        assert client.get(f"{link}/grants", headers=_bearer(owner)).json() == {
            "grants": []
        }

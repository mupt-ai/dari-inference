"""Dari Link through the internal storage routes the routing gateway calls and
the public app registration routes of the Dari app."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import time
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from agent_host.application import RoutingInternalClient
from agent_host.application.link import RoutingLinkApps
from agent_host.contracts import SubscriptionOAuthProvider
from agent_host.db import OrganizationMembership, RoutingRequest
from agent_host.domain import OrganizationRole
from agent_host.execution import SubscriptionOAuthProviderError
from tests.helpers import build_test_client, install_test_supabase_user
from tests.test_credentials import FakeSubscriptionOAuthClient
from tests.test_routing_ingest import _ingest_payload

INTERNAL = {"X-Dari-Internal-Token": "test-routing-internal-token"}
REDIRECT_URI = "https://notes.example/callback"
CHALLENGE = "c" * 43


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> int:
    return round(time.time() * 1000)


_PREFIXES = {"access": "dlk_at_", "refresh": "dlk_rt_", "child": "dlk_ct_"}


def _post(client, path: str, body: dict, status: int = 200) -> dict:
    response = client.post(f"/internal/link{path}", headers=INTERNAL, json=body)
    assert response.status_code == status, response.text
    return response.json()


def _save(client, user_id: str, client_id: str, credential_ids: list[str], **fields):
    """Store an approval as the gateway's consent does; its id and code."""
    code = f"dlk_code_{secrets.token_urlsafe(16)}"
    saved = _post(
        client,
        "/grants/save",
        {
            "user_id": user_id,
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "code_hash": _hash(code),
            "code_challenge": CHALLENGE,
            "code_expires_at": _now() + 600_000,
            "credential_ids": credential_ids,
            "now": _now(),
            **fields,
        },
    )
    return saved["grant_id"], code


def _redeem(client, client_id: str, code: str) -> str | None:
    return _post(
        client,
        "/codes/redeem",
        {
            "code_hash": _hash(code),
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "code_challenge": CHALLENGE,
            "tokens": [{"token_hash": _hash(code + "rt"), "kind": "refresh"}],
            "now": _now(),
        },
    )["grant_id"]


def _issue(client, grant_id: str, kind: str = "access", **fields) -> str:
    """A token stored for the grant, as the gateway's protocol would."""
    token = f"{_PREFIXES[kind]}{secrets.token_urlsafe(16)}"
    issued = _post(
        client,
        "/tokens/issue",
        {
            "grant_id": grant_id,
            "tokens": [
                {
                    "token_hash": _hash(token),
                    "kind": kind,
                    "expires_at": None if kind == "refresh" else _now() + 3_600_000,
                    **fields,
                }
            ],
            "now": _now(),
            "forget_before": _now() - 86_400_000,
        },
    )
    assert issued == {"result": "ok"}
    return token


def _record(client, token: str) -> dict | None:
    return _post(client, "/tokens/record", {"token_hash": _hash(token)})["token"]


def _resolve(client, body: dict, router: str = "default"):
    return client.post(
        f"/internal/routing/routers/{router}/resolve", headers=INTERNAL, json=body
    )


def _connect(client, organization_id: str, token: str, provider: str) -> dict:
    """The signed-in user connects a subscription on the Dari app."""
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


def test_the_gateway_stores_grants_and_resolves_them() -> None:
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
        boot = client.post("/v1/me/bootstrap", headers=_bearer(user_token)).json()
        organization_id = boot["organizations"][0]["id"]
        user_id = boot["user_id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        connected = _connect(client, organization_id, user_token, "openai_codex")
        personal_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_bearer(user_token),
            json={"device_name": "laptop"},
        ).json()["api_key"]
        organization_key = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_bearer(user_token),
            json={"label": "Link apps", "key_type": "management"},
        ).json()["api_key"]

        # A personal key names the user who manages their grants.
        assert _post(client, "/manager", {"api_key": personal_key}) == {
            "user_id": user_id
        }
        _post(client, "/manager", {"api_key": "dak_nope"}, 401)

        # The gateway registers an app as the developer's organization's.
        client_id = "lnk_notes"
        secret_hash = _hash("dlk_cs_secret")
        assert (
            _post(
                client,
                "/apps",
                {
                    "client_id": client_id,
                    "name": "Notes",
                    "redirect_uris": [REDIRECT_URI],
                    "client_secret_hash": secret_hash,
                    "api_key": organization_key,
                },
                201,
            )
            == {}
        )
        assert _post(client, "/apps/record", {"client_id": client_id})["app"] == {
            "client_id": client_id,
            "name": "Notes",
            "redirect_uris": [REDIRECT_URI],
            "confidential": True,
            "client_secret_hash": secret_hash,
        }
        assert _post(client, "/apps/record", {"client_id": "lnk_missing"}) == {
            "app": None
        }
        listed = client.get(
            f"/v1/organizations/{organization_id}/link/apps",
            headers=_bearer(user_token),
        ).json()["apps"]
        assert [app["client_id"] for app in listed] == [client_id]

        # The user's plans, as the consent popup shows them.
        [plan] = _post(client, "/plans", {"user_id": user_id})["plans"]
        assert plan["id"] == connected["id"]
        assert (plan["kind"], plan["provider"]) == ("openai_codex", "openai_codex")
        assert (plan["unavailable_until"], plan["usage"]) == (None, [])
        assert "account_email" in plan

        budget = [{"window_minutes": 10080, "max_tokens": 500000}]
        grant_id, code = _save(
            client, user_id, client_id, [connected["id"]], budget=budget
        )
        assert grant_id is not None
        record = _post(client, "/grants/get", {"grant_id": grant_id})["grant"]
        assert {k: v for k, v in record.items() if k != "created_at"} == {
            "id": grant_id,
            "client_id": client_id,
            "app_name": "Notes",
            "user_id": user_id,
            "credential_ids": [connected["id"]],
            "budget": budget,
            "limits": [],
        }
        assert _post(client, "/grants/list", {"user_id": user_id})["grants"] == [record]
        assert _post(client, "/grants/list", {"user_id": None})["grants"] == [record]
        assert _post(client, "/grants/get", {"grant_id": "lgr_nope"}) == {"grant": None}

        # The code redeems once; the grant's tokens carry its budget.
        assert _redeem(client, client_id, code) == grant_id
        assert _redeem(client, client_id, code) is None
        access_token = _issue(client, grant_id)
        refresh_token = _issue(client, grant_id, "refresh")
        token = _record(client, access_token)
        assert (token["kind"], token["grant_id"], token["client_id"]) == (
            "access",
            grant_id,
            client_id,
        )
        assert (token["credential_ids"], token["budget"]) == (
            [connected["id"]],
            budget,
        )
        assert (token["pins"], token["usable"], token["revoked_at"]) == (
            None,
            True,
            None,
        )
        assert _record(client, "dlk_at_unknown") is None

        # The routing service resolves the grant it authenticated, on the
        # personal organization's default router only.
        resolved = _resolve(client, {"link_grant": {"id": grant_id}})
        assert resolved.status_code == 200, resolved.text
        resolved = resolved.json()
        assert (resolved["organization_id"], resolved["link_grant_id"]) == (
            organization_id,
            grant_id,
        )
        assert resolved["zdr"] is True
        child = _resolve(
            client,
            {
                "link_grant": {
                    "id": grant_id,
                    "pins": [{"model": "openai/gpt-5.6-terra", "thinking": "high"}],
                    "tags": {"run": "r1"},
                }
            },
        ).json()
        assert child["enabled_models"] == ["openai/gpt-5.6-terra"]
        assert child["link_pins"] == [
            {"model": "openai/gpt-5.6-terra", "thinking": "high"}
        ]
        assert child["link_tags"] == {"run": "r1"}
        router_id = resolved["router_id"]
        assert (
            _resolve(client, {"link_grant": {"id": grant_id}}, router_id).status_code
            == 401
        )
        assert _resolve(client, {"link_grant": {"id": "lgr_nope"}}).status_code == 401
        # Exactly one of a key and a grant.
        for body in ({}, {"api_key": personal_key, "link_grant": {"id": grant_id}}):
            assert _resolve(client, body).status_code == 422

        # A link token is not a Dari key: management routes, resolve, and the
        # Auto Router API all refuse it.
        for path in (
            "/v1/organizations/current/api-keys",
            f"/v1/organizations/{organization_id}/api-keys",
        ):
            assert client.get(path, headers=_bearer(access_token)).status_code == 401
        assert _resolve(client, {"api_key": access_token}).status_code == 401
        _post(client, "/manager", {"api_key": access_token}, 401)
        assert (
            client.post(
                "/internal/routing/auto-router/authorize",
                headers=INTERNAL,
                json={"api_key": access_token},
            ).status_code
            == 401
        )

        # The routing report of a link request records its usage, which the
        # gateway reads back to total it and to hold the grant to its budget.
        since = _now() - 1000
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
                        "grant_id": grant_id,
                        "thinking": "high",
                        "tags": {"run": "r1", "trial": trial},
                    },
                },
            )
            assert ingested.status_code == 202, ingested.text

        def usage(**query) -> list[dict]:
            return _post(client, "/grant/usage", {"grant_id": grant_id, **query})[
                "records"
            ]

        assert sorted(record["tags"]["trial"] for record in usage()) == ["1", "2"]
        assert usage(request_id="link-usage-2") == [
            {
                "status": "completed",
                "model": "openai/gpt-5.6-sol",
                "thinking": "high",
                "tags": {"run": "r1", "trial": "2"},
                "input_tokens": 10,
                "output_tokens": 40,
                "cache_read_tokens": 2000,
                "cache_write_tokens": 500,
            }
        ]
        assert usage(until="2000-01-01T00:00:00Z") == []
        uses = _post(
            client, "/grants/budget-uses", {"grant_id": grant_id, "since": since}
        )["uses"]
        assert [
            (
                use["input_tokens"],
                use["output_tokens"],
                use["cache_read_tokens"],
                use["cache_write_tokens"],
            )
            for use in uses
        ] == [(10, 40, 2000, 500)] * 2
        assert all(use["at"] > since for use in uses)
        assert _post(
            client, "/grants/budget-uses", {"grant_id": grant_id, "since": _now()}
        ) == {"uses": []}

        # The developer sees who connected to their apps and what they used.
        connections = client.get(
            f"/v1/organizations/{organization_id}/link/connections",
            headers=_bearer(user_token),
        ).json()
        assert (
            connections["total"],
            connections["requests"],
            connections["tokens"],
        ) == (1, 2, 5100)
        [connection] = connections["connections"]
        assert (
            connection["grant_id"],
            connection["client_id"],
            connection["app_name"],
            connection["requests"],
            connection["tokens"],
        ) == (grant_id, client_id, "Notes", 2, 5100)
        assert connection["last_used_at"] is not None
        assert [(plan["kind"], plan["provider"]) for plan in connection["plans"]] == [
            ("openai_codex", "openai_codex")
        ]
        assert "user_id" not in connection

        # The user changes the grant: omitted fields stay, an empty budget is
        # none, and update mode keeps the same grant and its tokens.
        claude = _connect(client, organization_id, user_token, "anthropic_claude_code")
        update = {"grant_id": grant_id, "budget": []}
        assert _post(client, "/grants/update", update) == {"updated": True}
        assert _post(
            client,
            "/grants/update",
            {"grant_id": grant_id, "credential_ids": [claude["id"]]},
        ) == {"updated": True}
        record = _post(client, "/grants/get", {"grant_id": grant_id})["grant"]
        assert (record["credential_ids"], record["budget"]) == ([claude["id"]], [])
        again, code = _save(
            client,
            user_id,
            client_id,
            [connected["id"], claude["id"]],
            grant_id=grant_id,
        )
        assert again == grant_id
        assert _redeem(client, client_id, code) == grant_id
        assert _record(client, access_token)["revoked_at"] is None
        assert (
            _save(client, "usr_other", client_id, [claude["id"]], grant_id=grant_id)[0]
            is None
        )

        # Plans by id are whoever's they are; a removed one is gone and the
        # grant that names it is the gateway's to change.
        by_id = _post(
            client, "/plans/by-id", {"credential_ids": [claude["id"], "cred_nope"]}
        )["plans"]
        assert [plan["id"] for plan in by_id] == [claude["id"]]
        remove = {"user_id": user_id, "credential_id": claude["id"]}
        assert _post(client, "/plans/remove", remove) == {"removed": True}
        assert _post(client, "/plans/remove", remove) == {"removed": False}
        assert [
            plan["id"]
            for plan in _post(client, "/plans", {"user_id": user_id})["plans"]
        ] == [connected["id"]]
        assert (
            claude["id"]
            in _post(client, "/grants/get", {"grant_id": grant_id})["grant"][
                "credential_ids"
            ]
        )

        # Ending the grant drops its refresh tokens; it resolves nothing.
        end = {"grant_id": grant_id, "by": "user", "now": _now()}
        assert _post(client, "/grant/end", end) == {"revoked": True}
        assert _post(client, "/grant/end", end) == {"revoked": False}
        assert _record(client, refresh_token) is None
        assert _record(client, access_token)["revoked_by"] == "user"
        assert _resolve(client, {"link_grant": {"id": grant_id}}).status_code == 401
        assert _post(client, "/grants/list", {"user_id": user_id}) == {"grants": []}
        assert _post(
            client, "/grants/update", {"grant_id": grant_id, "budget": []}
        ) == {"updated": False}

        # Deleting a token forgets only it.
        other, _ = _save(client, user_id, client_id, [connected["id"]])
        kept = _issue(client, other)
        gone = _issue(client, other, "child", pins=[{"model": "openai/gpt-5.6-terra"}])
        response = client.post(
            "/internal/link/tokens/delete",
            headers=INTERNAL,
            json={"token_hash": _hash(gone)},
        )
        assert response.status_code == 204
        assert _record(client, gone) is None
        assert _record(client, kept) is not None

        # An app registers itself without a key: no one owns it.
        _post(
            client,
            "/apps",
            {"client_id": "lnk_open", "name": "Open", "redirect_uris": [REDIRECT_URI]},
            201,
        )
        assert (
            _post(client, "/apps/record", {"client_id": "lnk_open"})["app"][
                "confidential"
            ]
            is False
        )


def _gateway_link_apps() -> RoutingLinkApps:
    """The routing service's Link app routes, standing in for the gateway,
    which refuses an app named "Refused"."""

    def made_secret() -> dict[str, str]:
        secret = f"dlk_cs_{secrets.token_urlsafe(8)}"
        return {"client_secret": secret, "client_secret_hash": _hash(secret)}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Dari-Internal-Token"] == "internal"
        if request.url.path == "/internal/link/client-secrets/new":
            return httpx.Response(200, json=made_secret())
        body = json.loads(request.content)
        if body["name"] == "Refused":
            return httpx.Response(
                400, json={"error": {"message": "The gateway refused it."}}
            )
        secret = made_secret() if body["confidential"] else None
        return httpx.Response(
            200,
            json={
                "client_id": f"lnk_{secrets.token_hex(8)}",
                "name": body["name"],
                "redirect_uris": body["redirect_uris"],
                "client_secret": secret and secret["client_secret"],
                "client_secret_hash": secret and secret["client_secret_hash"],
            },
        )

    return RoutingLinkApps(
        RoutingInternalClient(
            routing_url="https://routing.test",
            internal_token="internal",
            transport=httpx.MockTransport(handler),
        )
    )


class _KeyChecker:
    """The provider refuses exactly these keys."""

    def __init__(self, rejected: set[str]) -> None:
        self.rejected = rejected

    async def rejects(self, *, provider: str, key: str) -> bool:
        return key in self.rejected


class _LinkOAuthClient(FakeSubscriptionOAuthClient):
    """A provider whose approval is pending until approved, or that is down."""

    def __init__(self) -> None:
        self.approved = False
        self.down = False

    async def start(self, provider: SubscriptionOAuthProvider):
        if self.down:
            raise SubscriptionOAuthProviderError("The provider is down.")
        return await super().start(provider)

    async def complete(self, provider, *, flow_payload, authorization_response):
        if not self.approved:
            raise ValueError("OpenAI approval is still pending. Finish approval.")
        return await super().complete(
            provider,
            flow_payload=flow_payload,
            authorization_response=authorization_response,
        )


def test_a_signed_in_user_links_with_the_plans_their_account_has() -> None:
    with build_test_client(
        allow_test_api_keys=False, routing_log_bucket="test-routing-logs"
    ) as client:
        client.app.state.organization_credential_service._key_checker = _KeyChecker(
            {"sk-or-revoked"}
        )
        oauth = _LinkOAuthClient()
        client.app.state.organization_credential_oauth_service._oauth_client = oauth
        token = install_test_supabase_user(
            client.app,
            token="header.linker.payload",
            subject="sup_linker",
            email="linker@example.test",
        )

        # Signed in on the Dari app, the user gets a ticket for the Link
        # pages' state; the gateway reads who and which state it names.
        assert (
            client.post("/v1/link/sign-in", json={"state": "st_1"}).status_code == 401
        )
        user_id = client.post("/v1/me/bootstrap", headers=_bearer(token)).json()[
            "user_id"
        ]
        ticket = client.post(
            "/v1/link/sign-in", headers=_bearer(token), json={"state": "st_1"}
        ).json()["ticket"]
        sign_in = _post(client, "/sign-in/redeem", {"ticket": ticket})["sign_in"]
        assert (sign_in["user_id"], sign_in["state"]) == (user_id, "st_1")
        assert abs(sign_in["issued_at"] - _now()) < 60_000
        # Nothing else is a ticket, a subscription flow's session included.
        flow = _post(client, "/connect/start", {"kind": "openai_codex"})["session"]
        for other in ("not-a-ticket", flow):
            assert _post(client, "/sign-in/redeem", {"ticket": other}) == {
                "sign_in": None
            }

        # A key the provider refuses is not stored. (Which providers Link
        # takes keys for is the gateway's rule.)
        refused = _post(
            client,
            "/keys",
            {"user_id": user_id, "provider": "openrouter", "api_key": "sk-or-revoked"},
            400,
        )
        assert refused["detail"]["code"] == "invalid_request"
        assert refused["detail"]["message"].startswith(
            "openrouter rejected this API key."
        )
        stored = _post(
            client,
            "/keys",
            {
                "user_id": user_id,
                "provider": "openrouter",
                "api_key": "sk-or-secret-4f2a",
            },
        )
        assert stored["user_id"] == user_id
        [plan] = _post(client, "/plans", {"user_id": user_id})["plans"]
        assert (plan["kind"], plan["provider"], plan["label"]) == (
            "api_key",
            "openrouter",
            "Key ending 4f2a",
        )
        assert "sk-or-secret" not in str(plan)

        # Their grant routes through their personal organization's router.
        _post(
            client,
            "/apps",
            {"client_id": "lnk_app", "name": "App", "redirect_uris": [REDIRECT_URI]},
            201,
        )
        grant_id, _ = _save(client, user_id, "lnk_app", [stored["credential_id"]])
        resolved = _resolve(client, {"link_grant": {"id": grant_id}})
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["provider_keys"] == {"openrouter": "sk-or-secret-4f2a"}

        # A subscription: the flow is bound to no one and pending until the
        # user approves it at the provider; then it joins their plans.
        assert _post(client, "/connect/start", {"kind": "openai_codex"}) | {
            "session": "-"
        } == {
            "session": "-",
            "authorization_url": "https://auth.example.test/openai_codex",
            "user_code": "ABCD-EFGH",
        }
        session = _post(client, "/connect/start", {"kind": "openai_codex"})["session"]
        complete = {
            "user_id": user_id,
            "session": session,
            "authorization_response": "",
        }
        assert _post(client, "/connect/complete", complete) == {
            "user_id": None,
            "credential_id": None,
        }
        oauth.approved = True
        connected = _post(client, "/connect/complete", complete)
        assert connected["user_id"] == user_id
        assert [
            plan["kind"]
            for plan in _post(client, "/plans", {"user_id": user_id})["plans"]
        ] == [
            "api_key",
            "openai_codex",
        ]

        # A session that is not a Link flow's is refused; a provider that is
        # down says so.
        organization_id = client.post(
            "/v1/me/bootstrap", headers=_bearer(token)
        ).json()["organizations"][0]["id"]
        dashboard = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_bearer(token),
            json={"provider": "openai_codex"},
        ).json()["session_token"]
        for other in (dashboard, "not-a-session"):
            invalid = _post(
                client,
                "/connect/complete",
                {"user_id": user_id, "session": other},
                400,
            )
            assert invalid["detail"]["code"] == "invalid_request"
        oauth.down = True
        down = _post(client, "/connect/start", {"kind": "openai_codex"}, 502)
        assert down["detail"] == {
            "code": "provider_error",
            "message": "The provider is down.",
        }


def test_link_routes_require_the_internal_token() -> None:
    hashed = {"token_hash": "a" * 64}
    grant = {"grant_id": "lgr_1"}
    user = {"user_id": "usr_1"}
    bodies = {
        "/apps": {
            "client_id": "lnk_1",
            "name": "Notes",
            "redirect_uris": [REDIRECT_URI],
        },
        "/apps/record": {"client_id": "lnk_1"},
        "/manager": {"api_key": "dak_1"},
        "/plans": user,
        "/plans/by-id": {"credential_ids": []},
        "/plans/remove": {**user, "credential_id": "cred_1"},
        "/keys": {**user, "provider": "openai", "api_key": "sk-1"},
        "/connect/start": {"kind": "openai_codex"},
        "/connect/complete": {**user, "session": "s"},
        "/grants/list": user,
        "/grants/get": grant,
        "/grants/save": {
            **user,
            "client_id": "lnk_1",
            "redirect_uri": REDIRECT_URI,
            "code_hash": "a" * 64,
            "code_challenge": CHALLENGE,
            "code_expires_at": 0,
            "credential_ids": ["cred_1"],
            "now": 0,
        },
        "/grants/update": grant,
        "/grants/budget-uses": {**grant, "since": 0},
        "/codes/redeem": {
            "code_hash": "a" * 64,
            "client_id": "lnk_1",
            "redirect_uri": REDIRECT_URI,
            "code_challenge": CHALLENGE,
            "tokens": [{**hashed, "kind": "access"}],
            "now": 0,
        },
        "/tokens/record": hashed,
        "/tokens/issue": {
            **grant,
            "tokens": [{**hashed, "kind": "access"}],
            "now": 0,
            "forget_before": 0,
        },
        "/tokens/delete": hashed,
        "/grant/end": {**grant, "by": "app", "now": 0},
        "/grant/usage": grant,
        "/sign-in/redeem": {"ticket": "t"},
    }
    with build_test_client() as client:
        for path, body in bodies.items():
            response = client.post(f"/internal/link{path}", json=body)
            assert response.status_code == 401, path


def test_admins_register_disable_apps_and_rotate_their_secrets() -> None:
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
        boot = client.post("/v1/me/bootstrap", headers=_bearer(owner)).json()
        organization_id = boot["organizations"][0]["id"]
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
        client.app.state.link_apps = _gateway_link_apps()

        # A developer registers an app on the Dari app, as the gateway makes
        # it; what the gateway refuses is refused.
        bad = client.post(
            f"{link}/apps",
            headers=_bearer(owner),
            json={"name": "Refused", "redirect_uris": [REDIRECT_URI]},
        )
        assert (bad.status_code, bad.json()["detail"]) == (
            400,
            "The gateway refused it.",
        )
        registered = client.post(
            f"{link}/apps",
            headers=_bearer(owner),
            json={
                "name": "Bench",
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
        app_path = f"{link}/apps/{app['client_id']}"

        # A member who is not an admin registers, rotates, and disables nothing.
        assert client.get(f"{link}/apps", headers=_bearer(member)).status_code == 403
        assert (
            client.get(f"{link}/connections", headers=_bearer(member)).status_code
            == 403
        )
        member_key = client.post(
            f"/v1/organizations/{organization_id}/managed-cli-key/ensure",
            headers=_bearer(member),
            json={"device_name": "laptop"},
        ).json()["api_key"]
        sneaky = _post(
            client,
            "/apps",
            {
                "client_id": "lnk_sneaky",
                "name": "Sneaky",
                "redirect_uris": [REDIRECT_URI],
                "api_key": member_key,
            },
            403,
        )
        assert sneaky["detail"]["code"] == "permission_denied"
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
        assert _post(client, "/apps/record", {"client_id": app["client_id"]})["app"][
            "client_secret_hash"
        ] == _hash(secret)
        grant_id, _ = _save(client, boot["user_id"], app["client_id"], [codex["id"]])
        access_token = _issue(client, grant_id)

        # Disabling ends its grants and the gateway finds no app to serve.
        disabled = client.delete(app_path, headers=_bearer(owner))
        assert disabled.json() == {"client_id": app["client_id"], "disabled": True}
        assert (
            client.delete(f"{link}/apps/lnk_nope", headers=_bearer(owner)).status_code
            == 404
        )
        assert _post(client, "/apps/record", {"client_id": app["client_id"]}) == {
            "app": None
        }
        assert _record(client, access_token)["revoked_by"] == "app"
        [listed] = client.get(f"{link}/apps", headers=_bearer(owner)).json()["apps"]
        assert listed["disabled_at"] is not None
        # A disabled app's connections ended with it.
        assert client.get(f"{link}/connections", headers=_bearer(owner)).json() == {
            "connections": [],
            "total": 0,
            "requests": 0,
            "tokens": 0,
        }


def test_a_personal_endpoint_is_a_grant_with_a_key_and_monthly_limits() -> None:
    with build_test_client(routing_log_bucket="test-routing-logs") as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.endpoint.payload",
            subject="sup_endpoint_123",
            email="endpoint@example.test",
        )
        boot = client.post("/v1/me/bootstrap", headers=_bearer(user_token)).json()
        organization_id = boot["organizations"][0]["id"]
        user_id = boot["user_id"]
        client.app.state.organization_credential_oauth_service._oauth_client = (
            FakeSubscriptionOAuthClient()
        )
        codex = _connect(client, organization_id, user_token, "openai_codex")["id"]

        # The Dari app manages endpoints with the user's signed-in session.
        assert _post(client, "/manager", {"api_key": user_token}) == {
            "user_id": user_id
        }
        _post(client, "/manager", {"api_key": "header.forged.session"}, 401)

        key = f"dlk_key_{secrets.token_urlsafe(16)}"
        created = _post(
            client,
            "/grants/create-endpoint",
            {
                "user_id": user_id,
                "name": "Cursor",
                "credential_ids": [codex],
                "limits": [{"credential_id": codex, "max_percent": 80}],
                "key": {"token_hash": _hash(key), "kind": "key", "expires_at": None},
                "now": _now(),
            },
        )
        grant_id = created["grant_id"]
        grant = _post(client, "/grants/get", {"grant_id": grant_id})["grant"]
        assert grant["client_id"] == "lnk_personal"
        assert grant["app_name"] == "Cursor"
        assert grant["limits"] == [
            {"credential_id": codex, "max_percent": 80.0, "monthly_usd": None}
        ]
        token = _record(client, key)
        # The router keeps a grant's leases under the grant's id.
        lease = client.post(
            "/internal/routing/leases",
            headers=INTERNAL,
            json={
                "router_id": grant_id,
                "lease_key": "speculation:conv-1",
                "model": "openai/gpt-5.6-sol",
                "reasoning_effort": "medium",
                "start_turn": 0,
                "turns_remaining": 2,
                "expires_at": (datetime.now(tz=UTC) + timedelta(minutes=5)).isoformat(),
            },
        )
        assert lease.status_code == 200, lease.text
        assert token is not None
        assert (token["kind"], token["expires_at"], token["usable"]) == (
            "key",
            None,
            True,
        )
        assert token["limits"] == grant["limits"]

        # Changing its name and limits.
        assert _post(
            client,
            "/grants/update",
            {
                "grant_id": grant_id,
                "name": "Zed",
                "limits": [{"credential_id": codex, "monthly_usd": 5.5}],
            },
        ) == {"updated": True}
        grant = _post(client, "/grants/get", {"grant_id": grant_id})["grant"]
        assert (grant["app_name"], grant["limits"]) == (
            "Zed",
            [{"credential_id": codex, "max_percent": None, "monthly_usd": 5.5}],
        )

        # A grant runs apart from any router: on its own id, with every model
        # its plan serves.
        resolved = _resolve(
            client, {"link_grant": {"id": grant_id, "credential_ids": [codex]}}
        )
        assert resolved.status_code == 200, resolved.text
        body = resolved.json()
        assert body["router_id"] == grant_id
        assert body["link_models"]
        assert body["enabled_models"] == body["link_models"]
        assert all(model.startswith("openai/") for model in body["link_models"])
        # With every plan at its limit, nothing serves.
        assert (
            _resolve(
                client, {"link_grant": {"id": grant_id, "credential_ids": []}}
            ).status_code
            == 424
        )

        # Its request's cost counts toward the plan that served it.
        payload = _ingest_payload(
            organization_id=organization_id,
            router_id=grant_id,
            request_id="endpoint-usage-1",
        )
        ingested = client.post(
            "/internal/routing/requests",
            headers=INTERNAL,
            json={
                **payload,
                # As the gateway reports it: the grant's user, with no API key.
                "attributed_user_id": user_id,
                "link": {
                    "grant_id": grant_id,
                    "tags": {},
                    "cost_usd": "0.25",
                    "credential_id": codex,
                },
            },
        )
        assert ingested.status_code == 202, ingested.text
        uses = _post(client, "/grants/budget-uses", {"grant_id": grant_id, "since": 0})[
            "uses"
        ]
        assert [(use["cost_usd"], use["credential_id"]) for use in uses] == [
            (0.25, codex)
        ]

        async def router_of_request() -> str | None:
            async with client.app.state.db_session_factory() as session:
                return await session.scalar(
                    select(RoutingRequest.router_id).where(
                        RoutingRequest.request_id == "endpoint-usage-1"
                    )
                )

        # The request row names no router.
        assert asyncio.run(router_of_request()) is None


def test_binding_only_usage_is_one_window() -> None:
    from agent_host.contracts.credentials import SubscriptionUsage

    from app.routes.internal.link import _usage_windows

    resets_at = datetime.now(tz=UTC) + timedelta(hours=2)
    [window] = _usage_windows(SubscriptionUsage(utilization=0.8, resets_at=resets_at))
    assert (window.utilization, window.resets_at, window.model_family) == (
        0.8,
        resets_at,
        None,
    )
    assert 119 <= window.minutes <= 120
    assert _usage_windows(None) == []

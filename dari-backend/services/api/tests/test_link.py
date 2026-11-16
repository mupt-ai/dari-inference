"""Dari Link through the internal storage routes the routing gateway calls and
the public app registration routes of the Dari app."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time

from sqlalchemy import func, select

from agent_host.contracts import SubscriptionOAuthProvider
from agent_host.db import OrganizationMembership, User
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
        assert (plan["kind"], plan["title"], plan["provider"]) == (
            "openai_codex",
            "ChatGPT",
            "openai_codex",
        )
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
        assert [use["tokens"] for use in uses] == [2550, 2550]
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
        assert [plan["kind"] for plan in connection["plans"]] == ["openai_codex"]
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


def test_a_consumer_gets_an_account_from_their_first_plan() -> None:
    with build_test_client(
        allow_test_api_keys=False, routing_log_bucket="test-routing-logs"
    ) as client:
        client.app.state.organization_credential_service._key_checker = _KeyChecker(
            {"sk-or-revoked"}
        )
        oauth = _LinkOAuthClient()
        client.app.state.organization_credential_oauth_service._oauth_client = oauth

        async def users() -> int:
            async with client.app.state.db_session_factory() as session:
                return await session.scalar(select(func.count()).select_from(User))

        # A key the provider refuses, or of a provider Link takes none of,
        # leaves no account behind.
        for provider, key, message in (
            ("fal", "sk-fal-1", "Dari Link takes no API keys for fal."),
            ("openrouter", "sk-or-revoked", "openrouter rejected this API key."),
        ):
            refused = _post(
                client,
                "/keys",
                {"user_id": None, "provider": provider, "api_key": key},
                400,
            )
            assert refused["detail"]["code"] == "invalid_request"
            assert refused["detail"]["message"].startswith(message)
        assert asyncio.run(users()) == 0

        # The first accepted key makes the consumer's account and personal
        # organization; their next is added to it.
        stored = _post(
            client,
            "/keys",
            {"user_id": None, "provider": "openrouter", "api_key": "sk-or-secret-4f2a"},
        )
        consumer = stored["user_id"]
        assert consumer is not None and stored["credential_id"] is not None
        added = _post(
            client,
            "/keys",
            {"user_id": consumer, "provider": "openai", "api_key": "sk-openai-user"},
        )
        assert added["user_id"] == consumer
        plans = _post(client, "/plans", {"user_id": consumer})["plans"]
        assert [(plan["kind"], plan["title"], plan["label"]) for plan in plans] == [
            ("api_key", "OpenRouter", "Key ending 4f2a"),
            ("api_key", "OpenAI", "Key ending user"),
        ]
        assert "sk-or-secret" not in str(plans)
        assert asyncio.run(users()) == 1

        # Their grant routes through their personal organization's router.
        _post(
            client,
            "/apps",
            {"client_id": "lnk_app", "name": "App", "redirect_uris": [REDIRECT_URI]},
            201,
        )
        grant_id, _ = _save(client, consumer, "lnk_app", [stored["credential_id"]])
        resolved = _resolve(client, {"link_grant": {"id": grant_id}})
        assert resolved.status_code == 200, resolved.text
        assert resolved.json()["provider_keys"] == {"openrouter": "sk-or-secret-4f2a"}

        # A subscription: the flow is bound to no one, pending until the
        # user approves it at the provider, and makes an account only then.
        assert _post(client, "/connect/start", {"kind": "openai_codex"}) | {
            "session": "-"
        } == {
            "session": "-",
            "authorization_url": "https://auth.example.test/openai_codex",
            "user_code": "ABCD-EFGH",
        }
        session = _post(client, "/connect/start", {"kind": "openai_codex"})["session"]
        complete = {"user_id": None, "session": session, "authorization_response": ""}
        assert _post(client, "/connect/complete", complete) == {
            "user_id": None,
            "credential_id": None,
        }
        assert asyncio.run(users()) == 1
        oauth.approved = True
        connected = _post(client, "/connect/complete", complete)
        assert connected["user_id"] not in (None, consumer)
        [plan] = _post(client, "/plans", {"user_id": connected["user_id"]})["plans"]
        assert (plan["id"], plan["kind"]) == (
            connected["credential_id"],
            "openai_codex",
        )
        # An existing user's subscription joins their plans.
        session = _post(client, "/connect/start", {"kind": "openai_codex"})["session"]
        mine = _post(
            client,
            "/connect/complete",
            {"user_id": consumer, "session": session, "authorization_response": ""},
        )
        assert mine["user_id"] == consumer
        assert len(_post(client, "/plans", {"user_id": consumer})["plans"]) == 3

        # A session that is not a Link flow's is refused; a provider that is
        # down says so.
        user_token = install_test_supabase_user(
            client.app,
            token="header.dash.payload",
            subject="sup_dash",
            email="dash@example.test",
        )
        organization_id = client.post(
            "/v1/me/bootstrap", headers=_bearer(user_token)
        ).json()["organizations"][0]["id"]
        dashboard = client.post(
            f"/v1/organizations/{organization_id}/credentials/oauth/sessions",
            headers=_bearer(user_token),
            json={"provider": "openai_codex"},
        ).json()["session_token"]
        for token in (dashboard, "not-a-session"):
            invalid = _post(
                client,
                "/connect/complete",
                {"user_id": None, "session": token},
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
        },
        "/tokens/delete": hashed,
        "/grant/end": {**grant, "by": "app", "now": 0},
        "/grant/usage": grant,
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

        # A developer registers an app on the Dari app: https redirect URIs,
        # or http on localhost.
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

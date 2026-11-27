"""Dari Link's app registration routes on the Dari app."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx

from agent_host.application import RoutingInternalClient
from agent_host.application.link import RoutingLinkApps
from agent_host.db import (
    LinkApp,
    LinkGrant,
    LinkUsage,
    OrganizationCredential,
    OrganizationMembership,
)
from agent_host.domain import OrganizationRole
from tests.helpers import build_test_client, install_test_supabase_user

REDIRECT_URI = "https://notes.example/callback"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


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
        if request.url.path == "/internal/link/apps/check":
            return httpx.Response(
                200,
                json={
                    "name": body["name"].strip(),
                    "redirect_uris": list(dict.fromkeys(body["redirect_uris"])),
                },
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


def _stored_app(client, client_id: str) -> LinkApp:
    async def load() -> LinkApp:
        async with client.app.state.db_session_factory() as session:
            app = await session.get(LinkApp, client_id)
            assert app is not None
            return app

    return asyncio.run(load())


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

        # An admin renames the app and changes its redirect URIs, as the
        # gateway checks them; a field left out stays.
        changed = client.patch(
            app_path,
            headers=_bearer(owner),
            json={"redirect_uris": [REDIRECT_URI, "https://bench.example/cb"]},
        )
        assert changed.status_code == 200
        assert changed.json()["name"] == "Bench"
        assert changed.json()["redirect_uris"] == [
            REDIRECT_URI,
            "https://bench.example/cb",
        ]
        renamed = client.patch(
            app_path, headers=_bearer(owner), json={"name": " Bench 2 "}
        ).json()
        assert renamed["name"] == "Bench 2"
        assert renamed["redirect_uris"] == changed.json()["redirect_uris"]
        refused = client.patch(
            app_path, headers=_bearer(owner), json={"name": "Refused"}
        )
        assert (refused.status_code, refused.json()["detail"]) == (
            400,
            "The gateway refused it.",
        )
        assert _stored_app(client, app["client_id"]).name == "Bench 2"
        assert (
            client.patch(
                f"{link}/apps/lnk_nope", headers=_bearer(owner), json={"name": "X"}
            ).status_code
            == 404
        )

        # A member who is not an admin registers, rotates, and disables nothing.
        assert client.get(f"{link}/apps", headers=_bearer(member)).status_code == 403
        assert (
            client.get(f"{link}/connections", headers=_bearer(member)).status_code
            == 403
        )
        assert client.delete(app_path, headers=_bearer(member)).status_code == 403
        assert (
            client.patch(
                app_path, headers=_bearer(member), json={"name": "Mine"}
            ).status_code
            == 403
        )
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
        assert _stored_app(client, app["client_id"]).client_secret_hash == _hash(secret)

        # Disabling ends its grants and the gateway finds no app to serve.
        disabled = client.delete(app_path, headers=_bearer(owner))
        assert disabled.json() == {"client_id": app["client_id"], "disabled": True}
        assert (
            client.delete(f"{link}/apps/lnk_nope", headers=_bearer(owner)).status_code
            == 404
        )
        [listed] = client.get(f"{link}/apps", headers=_bearer(owner)).json()["apps"]
        assert listed["disabled_at"] is not None
        assert (
            client.patch(app_path, headers=_bearer(owner), json={"name": "Back"})
        ).status_code == 400
        # A disabled app's connections ended with it.
        assert client.get(f"{link}/connections", headers=_bearer(owner)).json() == {
            "connections": [],
            "total": 0,
            "requests": 0,
            "tokens": 0,
        }


def test_admins_see_each_apps_users_and_what_they_used() -> None:
    with build_test_client(
        allow_test_api_keys=False, routing_log_bucket="test-routing-logs"
    ) as client:
        owner = install_test_supabase_user(
            client.app,
            token="header.admin.payload",
            subject="sup_admin",
            email="admin@example.test",
        )
        boot = client.post("/v1/me/bootstrap", headers=_bearer(owner)).json()
        organization_id, user_id = boot["organizations"][0]["id"], boot["user_id"]
        link = f"/v1/organizations/{organization_id}/link"
        client.app.state.link_apps = _gateway_link_apps()

        def register(name: str) -> str:
            return client.post(
                f"{link}/apps",
                headers=_bearer(owner),
                json={"name": name, "redirect_uris": [REDIRECT_URI]},
            ).json()["client_id"]

        notes, bench = register("Notes"), register("Bench")
        now = datetime.now(tz=UTC)

        async def connect_and_use() -> None:
            async with client.app.state.db_session_factory() as session:
                session.add(
                    OrganizationCredential(
                        id="cred_codex",
                        organization_id=None,
                        owner_user_id=user_id,
                        scope="user",
                        name="Codex",
                        label="me@example.test",
                        oauth_provider="openai_codex",
                        provider="openai_codex",
                        credential_kind="oauth",
                        ciphertext="x",
                        kms_key_name="test",
                        value_fingerprint="x",
                        created_by_user_id=user_id,
                        updated_by_user_id=user_id,
                        created_at=now,
                        updated_at=now,
                    )
                )
                for grant_id, app_id, revoked in (
                    ("grant_a", notes, None),
                    ("grant_b", notes, now),
                    ("grant_c", bench, None),
                ):
                    session.add(
                        LinkGrant(
                            id=grant_id,
                            app_id=app_id,
                            user_id=user_id,
                            organization_id=organization_id,
                            credential_ids=["cred_codex"],
                            created_at=now - timedelta(days=5),
                            revoked_at=revoked,
                            credential_limits=[
                                {"credential_id": "cred_codex", "max_percent": 80}
                            ],
                        )
                    )
                # grant_a used gpt twice today and once 40 days ago; the
                # disconnected grant_b used it yesterday; grant_c used nothing.
                for request_id, grant_id, days_ago in (
                    ("req_1", "grant_a", 0),
                    ("req_2", "grant_a", 0),
                    ("req_3", "grant_a", 40),
                    ("req_4", "grant_b", 1),
                ):
                    session.add(
                        LinkUsage(
                            routing_request_id=request_id,
                            grant_id=grant_id,
                            received_at=now - timedelta(days=days_ago),
                            model="openai/gpt-6",
                            tags={},
                            input_tokens=100,
                            output_tokens=10,
                            cache_read_tokens=0,
                            cache_write_tokens=0,
                            cost_usd=Decimal("0.25"),
                            credential_id="cred_codex",
                        )
                    )
                await session.commit()

        asyncio.run(connect_and_use())

        # One app's users are its live connections, with everything they used.
        listed = client.get(
            f"{link}/connections", params={"client_id": notes}, headers=_bearer(owner)
        ).json()
        assert [c["grant_id"] for c in listed["connections"]] == ["grant_a"]
        assert (listed["total"], listed["requests"], listed["tokens"]) == (1, 3, 330)
        assert listed["connections"][0]["plans"] == [
            {
                "kind": "openai_codex",
                "provider": "openai_codex",
                "label": "me@example.test",
            }
        ]
        everyone = client.get(f"{link}/connections", headers=_bearer(owner)).json()
        assert {c["grant_id"] for c in everyone["connections"]} == {
            "grant_a",
            "grant_c",
        }

        # The app's usage covers the last 30 days, disconnected users included.
        usage = client.get(f"{link}/apps/{notes}/usage", headers=_bearer(owner)).json()
        assert usage["connections"] == 1
        assert usage["total"] == {
            "requests": 3,
            "tokens": 330,
            "cost_usd": 0.75,
            "users": 2,
        }
        assert len(usage["days"]) == 30
        assert usage["days"][-1]["day"] == now.date().isoformat()
        assert (usage["days"][-1]["requests"], usage["days"][-1]["users"]) == (2, 1)
        assert (usage["days"][-2]["requests"], usage["days"][-2]["users"]) == (1, 1)
        assert [(m["model"], m["requests"]) for m in usage["models"]] == [
            ("openai/gpt-6", 3)
        ]
        assert (
            client.get(
                f"{link}/apps/lnk_nope/usage", headers=_bearer(owner)
            ).status_code
            == 404
        )

        # One user: what they share, their limits, and what they used lately.
        detail = client.get(
            f"{link}/connections/grant_a", headers=_bearer(owner)
        ).json()
        assert (detail["requests"], detail["tokens"]) == (3, 330)
        assert detail["usage"]["total"]["requests"] == 2
        [plan] = detail["plans"]
        assert plan["label"] == "me@example.test"
        assert plan["limit_percent"] == 80
        assert plan["monthly_limit_usd"] is None
        assert plan["usage"] == {
            "requests": 2,
            "tokens": 220,
            "cost_usd": 0.5,
            "users": 1,
        }
        # A disconnected user is gone.
        assert (
            client.get(
                f"{link}/connections/grant_b", headers=_bearer(owner)
            ).status_code
            == 404
        )

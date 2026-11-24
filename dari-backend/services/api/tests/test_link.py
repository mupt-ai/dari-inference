"""Dari Link's app registration routes on the Dari app."""

from __future__ import annotations

import asyncio
import hashlib
import json
import secrets

import httpx

from agent_host.application import RoutingInternalClient
from agent_host.application.link import RoutingLinkApps
from agent_host.db import LinkApp, OrganizationMembership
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

        # A member who is not an admin registers, rotates, and disables nothing.
        assert client.get(f"{link}/apps", headers=_bearer(member)).status_code == 403
        assert (
            client.get(f"{link}/connections", headers=_bearer(member)).status_code
            == 403
        )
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
        # A disabled app's connections ended with it.
        assert client.get(f"{link}/connections", headers=_bearer(owner)).json() == {
            "connections": [],
            "total": 0,
            "requests": 0,
            "tokens": 0,
        }

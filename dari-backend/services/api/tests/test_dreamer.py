"""The dreamer lifecycle and what its key can and cannot reach."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agent_host.application import DreamerService
from agent_host.execution import DaytonaExecution, DaytonaSandbox

from tests.helpers import build_test_client, install_test_supabase_user

API_URL = "https://api.dari.test"
ROUTING_URL = "https://routing.dari.test"
INTERNAL = {"X-Dari-Internal-Token": "test-routing-internal-token"}


class FakeSandboxes:
    """Daytona as the dreamer uses it: labeled sandboxes, one volume."""

    def __init__(self) -> None:
        self.sandboxes: dict[str, dict] = {}
        self.commands: list[str] = []

    async def ensure_volume(self, name: str) -> str:
        return f"vol-{name}"

    async def find_sandbox(self, labels: dict[str, str]) -> DaytonaSandbox | None:
        for sandbox_id, created in self.sandboxes.items():
            if created["labels"] == labels:
                return DaytonaSandbox(
                    sandbox_id,
                    "started",
                    "2026-11-12T08:00:00Z",
                    "https://toolbox.test",
                )
        return None

    async def create_sandbox(
        self,
        *,
        labels: dict[str, str],
        env: dict[str, str],
        volume_id: str,
        mount_path: str,
        volume_subpath: str,
        auto_stop_minutes: int,
        ttl_minutes: int,
    ) -> DaytonaSandbox:
        sandbox_id = f"sbx-{len(self.sandboxes) + 1}"
        self.sandboxes[sandbox_id] = {"labels": labels, "env": env, "volume_subpath": volume_subpath}
        return DaytonaSandbox(
            sandbox_id, "started", "2026-11-12T08:00:00Z", "https://toolbox.test"
        )

    async def delete_sandbox(self, sandbox_id: str) -> None:
        self.sandboxes.pop(sandbox_id, None)

    async def execute(
        self, sandbox: DaytonaSandbox, command: str, *, timeout_seconds: int
    ) -> DaytonaExecution:
        self.commands.append(f"{command} ({timeout_seconds}s)")
        return DaytonaExecution(exit_code=3, output=f"ran in {sandbox.id}")


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _dreamer_app(client) -> FakeSandboxes:  # noqa: ANN001
    sandboxes = FakeSandboxes()
    client.app.state.dreamer_service = DreamerService(
        sandboxes=sandboxes,
        organization_service=client.app.state.organization_service,
        api_url=API_URL,
        routing_url=ROUTING_URL,
    )
    return sandboxes


def test_without_daytona_the_dreamer_reports_itself_off() -> None:
    with build_test_client() as client:
        token = install_test_supabase_user(
            client.app, token="header.dreamer.off", subject="sup_dreamer_off"
        )
        organization_id = client.post(
            "/v1/me/bootstrap", headers=_headers(token)
        ).json()["organizations"][0]["id"]
        base = f"/v1/organizations/{organization_id}/dreamer"

        status = client.get(base, headers=_headers(token))
        assert status.status_code == 200
        assert status.json()["available"] is False
        assert client.post(f"{base}/start", headers=_headers(token)).status_code == 503


def test_a_dreamer_starts_once_runs_commands_and_stops() -> None:
    with build_test_client() as client:
        sandboxes = _dreamer_app(client)
        token = install_test_supabase_user(
            client.app, token="header.dreamer.user", subject="sup_dreamer"
        )
        user = client.post("/v1/me/bootstrap", headers=_headers(token)).json()
        organization_id = user["organizations"][0]["id"]
        base = f"/v1/organizations/{organization_id}/dreamer"

        assert client.get(base, headers=_headers(token)).json()["running"] is False
        assert (
            client.post(
                f"{base}/run", headers=_headers(token), json={"command": "ls"}
            ).status_code
            == 409
        )

        started = client.post(f"{base}/start", headers=_headers(token))
        again = client.post(f"{base}/start", headers=_headers(token))
        assert started.status_code == 200
        assert started.json()["running"] is True
        assert again.json()["sandbox_id"] == started.json()["sandbox_id"]
        assert len(sandboxes.sandboxes) == 1
        created = next(iter(sandboxes.sandboxes.values()))
        assert (
            created["volume_subpath"]
            == f"organizations/{organization_id}/users/{user['user_id']}"
        )
        assert created["env"]["DARI_API_URL"] == API_URL
        assert created["env"]["ANTHROPIC_BASE_URL"] == ROUTING_URL
        assert created["env"]["ANTHROPIC_AUTH_TOKEN"] == created["env"]["DARI_API_KEY"]

        ran = client.post(
            f"{base}/run",
            headers=_headers(token),
            json={"command": "ls -la", "timeout_seconds": 5},
        )
        assert ran.json() == {
            "exit_code": 3,
            "output": f"ran in {started.json()['sandbox_id']}",
        }
        assert sandboxes.commands == ["ls -la (5s)"]

        stopped = client.post(f"{base}/stop", headers=_headers(token))
        assert stopped.json()["running"] is False
        assert sandboxes.sandboxes == {}


def test_the_dreamer_key_routes_and_reads_conversations_but_manages_nothing() -> None:
    with build_test_client() as client:
        sandboxes = _dreamer_app(client)
        token = install_test_supabase_user(
            client.app, token="header.dreamer.owner", subject="sup_dreamer_owner"
        )
        organization_id = client.post(
            "/v1/me/bootstrap", headers=_headers(token)
        ).json()["organizations"][0]["id"]
        router = client.post(
            f"/v1/organizations/{organization_id}/routers",
            headers=_headers(token),
            json={
                "name": "Named",
                "enabled_models": ["openai/gpt-5.6-sol"],
                "provider_keys": {"openai": "sk-openai"},
            },
        ).json()
        client.post(
            f"/v1/organizations/{organization_id}/dreamer/start",
            headers=_headers(token),
        )
        key = next(iter(sandboxes.sandboxes.values()))["env"]["DARI_API_KEY"]
        window = {
            "from": (datetime.now(tz=UTC) - timedelta(days=1)).isoformat(),
            "to": datetime.now(tz=UTC).isoformat(),
        }

        def conversations():  # noqa: ANN202
            return client.get(
                "/v1/organizations/current/routing/activity/conversations",
                headers=_headers(key),
                params=window,
            )

        def resolve():  # noqa: ANN202
            return client.post(
                f"/internal/routing/routers/{router['id']}/resolve",
                headers=INTERNAL,
                json={"api_key": key},
            )

        assert conversations().status_code == 200
        assert resolve().status_code == 200
        for method, path in [
            ("GET", "/v1/organizations/current/members"),
            ("GET", "/v1/organizations/current/credentials"),
            ("POST", "/v1/organizations/current/dreamer/stop"),
            ("GET", "/v1/organizations/current/routing/activity/overview"),
        ]:
            assert (
                client.request(
                    method, path, headers=_headers(key), params=window
                ).status_code
                == 401
            ), path

        keys = client.get(
            f"/v1/organizations/{organization_id}/api-keys", headers=_headers(token)
        ).json()
        assert all(listed["key_type"] != "dreamer" for listed in keys["api_keys"])
        minted = client.post(
            f"/v1/organizations/{organization_id}/api-keys",
            headers=_headers(token),
            json={"label": "Fake dreamer", "key_type": "dreamer"},
        )
        assert minted.status_code == 422

        # Stopping the dreamer revokes its key.
        client.post(
            f"/v1/organizations/{organization_id}/dreamer/stop", headers=_headers(token)
        )
        assert conversations().status_code == 401
        assert resolve().status_code == 401

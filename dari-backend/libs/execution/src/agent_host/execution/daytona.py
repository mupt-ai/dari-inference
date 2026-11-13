"""Daytona sandboxes and volumes, over Daytona's REST API.

Dari's Daytona organization allows only ephemeral sandboxes: stopping one
deletes it. What must outlive a sandbox lives on a volume, which Daytona
backs with S3. A volume file can be written, overwritten, and deleted, but
not appended to or edited in place, so a git repository cannot live on it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

DEFAULT_DAYTONA_API_URL = "https://app.daytona.io/api"

# Sandboxes start in seconds and volumes are ready about as fast; these bound
# a stuck provisioning, not a slow one.
_READY_TIMEOUT_SECONDS = 120
_POLL_SECONDS = 1.0
_GONE = ("destroyed", "destroying", "stopping", "stopped")


@dataclass(frozen=True, slots=True)
class DaytonaSandbox:
    """One sandbox as Daytona reports it."""

    id: str
    state: str
    created_at: str
    toolbox_url: str


@dataclass(frozen=True, slots=True)
class DaytonaExecution:
    """A finished command: its exit code and combined output."""

    exit_code: int
    output: str


class DaytonaError(RuntimeError):
    """Daytona refused a request or never reached the state asked for."""


class DaytonaClient:
    """The Daytona endpoints Dari uses, authenticated with one API key."""

    def __init__(self, *, api_key: str, api_url: str = DEFAULT_DAYTONA_API_URL) -> None:
        self._api_key = api_key
        self._api_url = api_url.rstrip("/")

    async def ensure_volume(self, name: str) -> str:
        """The id of the named volume, created on first use, once it is ready."""
        volume = await self._request(
            "GET", f"/volumes/by-name/{quote(name)}", missing_ok=True
        )
        if volume is None:
            volume = await self._request("POST", "/volumes", {"name": name})
        deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
        while volume["state"] != "ready":
            if volume["state"] == "error" or time.monotonic() > deadline:
                raise DaytonaError(f"Daytona volume {name!r} is {volume['state']}.")
            await asyncio.sleep(_POLL_SECONDS)
            volume = await self._request("GET", f"/volumes/{volume['id']}")
        return str(volume["id"])

    async def find_sandbox(self, labels: dict[str, str]) -> DaytonaSandbox | None:
        """The live sandbox carrying every label, or None."""
        page = await self._request(
            "GET", f"/sandbox?labels={quote(json.dumps(labels))}"
        )
        # Listings lag a deletion by a few seconds, still showing the sandbox
        # as started; reading one by id is current.
        for item in page["items"]:
            current = await self._request(
                "GET", f"/sandbox/{item['id']}", missing_ok=True
            )
            if current is not None and current["state"] not in _GONE:
                return _sandbox(current)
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
        """Create an ephemeral sandbox and wait until it has started."""
        created = await self._request(
            "POST",
            "/sandbox",
            {
                "labels": labels,
                "env": env,
                "autoStopInterval": auto_stop_minutes,
                # Ephemeral: deleted as soon as it stops.
                "autoDeleteInterval": 0,
                "ttlMinutes": ttl_minutes,
                "volumes": [
                    {
                        "volumeId": volume_id,
                        "mountPath": mount_path,
                        "subpath": volume_subpath,
                    }
                ],
            },
        )
        deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
        sandbox = created
        while sandbox["state"] != "started":
            if (
                sandbox["state"] in ("error", "build_failed")
                or time.monotonic() > deadline
            ):
                reason = sandbox.get("errorReason") or sandbox["state"]
                await self.delete_sandbox(created["id"])
                raise DaytonaError(f"Daytona sandbox did not start: {reason}.")
            await asyncio.sleep(_POLL_SECONDS)
            sandbox = await self._request("GET", f"/sandbox/{created['id']}")
        return _sandbox(sandbox)

    async def delete_sandbox(self, sandbox_id: str) -> None:
        """Delete a sandbox and wait until Daytona stops listing it; one
        already gone is not an error."""
        await self._request("DELETE", f"/sandbox/{sandbox_id}", missing_ok=True)
        # Listings keep a deleted sandbox for a second or two; a start right
        # after a stop must not find it.
        deadline = time.monotonic() + _READY_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            sandbox = await self._request("GET", f"/sandbox/{sandbox_id}", missing_ok=True)
            if sandbox is None or sandbox["state"] in _GONE:
                return
            await asyncio.sleep(_POLL_SECONDS)
        raise DaytonaError(f"Daytona sandbox {sandbox_id} was not deleted.")

    async def execute(
        self,
        sandbox: DaytonaSandbox,
        command: str,
        *,
        timeout_seconds: int,
        cwd: str | None = None,
    ) -> DaytonaExecution:
        """Run a shell command in a started sandbox and wait for it to finish."""
        body: dict[str, Any] = {"command": command, "timeout": timeout_seconds}
        if cwd is not None:
            body["cwd"] = cwd
        result = await self._request(
            "POST",
            f"{sandbox.toolbox_url}/{sandbox.id}/process/execute",
            body,
            timeout_seconds=timeout_seconds + 30,
        )
        return DaytonaExecution(
            exit_code=int(result.get("exitCode") or 0),
            output=str(result.get("result") or ""),
        )

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        missing_ok: bool = False,
        timeout_seconds: float = 30,
    ) -> Any:
        url = path if path.startswith("https://") else f"{self._api_url}{path}"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
        }
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, method=method, headers=headers)
        return await asyncio.to_thread(_read_json, request, missing_ok, timeout_seconds)


def _read_json(request: Request, missing_ok: bool, timeout_seconds: float) -> Any:
    try:
        with urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310 - fixed Daytona URL
            raw = response.read()
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        if missing_ok and exc.code == 404:
            return None
        try:
            detail = json.loads(detail).get("message", detail)
        except (json.JSONDecodeError, AttributeError):
            pass
        raise DaytonaError(
            f"Daytona {request.get_method()} failed with status {exc.code}: {detail}"
        ) from exc
    except (TimeoutError, URLError) as exc:
        raise DaytonaError(f"Daytona {request.get_method()} failed: {exc}") from exc
    return json.loads(raw) if raw else None


def _sandbox(body: dict[str, Any]) -> DaytonaSandbox:
    return DaytonaSandbox(
        id=str(body["id"]),
        state=str(body["state"]),
        created_at=str(body["createdAt"]),
        toolbox_url=str(body["toolboxProxyUrl"]).rstrip("/"),
    )

"""Sandbox-side runtime lifecycle for upstream Pi steppable RPC."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from importlib import resources
import json
from pathlib import PurePosixPath
from typing import Any
from urllib import error as urllib_error
from urllib import request as urllib_request
from uuid import uuid4

from agent_host.contracts import PreparedSessionExecution

from ..source_bundle_paths import build_managed_extensions_root

_RPC_DIR = PurePosixPath(".dari") / "agent-resources" / "pi-steppable-rpc"
_SERVER = _RPC_DIR / "server.cjs"
_HTTP_SERVER = _RPC_DIR / "http_server.cjs"
_PID = _RPC_DIR / "rpc.pid"
_STARTER = _RPC_DIR / "start.sh"
_RUNTIME_ASSET_DIR = "runtime_assets"
_SERVER_RESOURCE = "steppable_server.cjs"
_HTTP_SERVER_RESOURCE = "steppable_http_server.cjs"
_STARTER_RESOURCE = "steppable_start.sh"
_DEFAULT_HTTP_PORT = 8765


class PiSandboxRpcStartError(RuntimeError):
    """The sandbox-local Pi RPC process could not be started."""


class PiSandboxRpcRuntime:
    """Manage the sandbox-local Pi steppable RPC process and client protocol."""

    def __init__(
        self,
        *,
        timeout_seconds: int = 1800,
    ) -> None:
        self._timeout_seconds = timeout_seconds

    async def install(self, sandbox: Any) -> None:
        """Install the sandbox-local RPC server and client scripts."""
        root = PurePosixPath(sandbox.workspace_root)
        await sandbox.make_dir(str(root / _RPC_DIR))
        await sandbox.write_file(
            str(root / _SERVER),
            _read_runtime_asset(_SERVER_RESOURCE),
        )
        await sandbox.write_file(
            str(root / _HTTP_SERVER),
            _read_runtime_asset(_HTTP_SERVER_RESOURCE),
        )
        await sandbox.write_file(
            str(root / _STARTER),
            _read_runtime_asset(_STARTER_RESOURCE),
        )

    async def ensure_started(
        self,
        sandbox: Any,
        *,
        runtime_environment: dict[str, str],
        prepared: PreparedSessionExecution,
    ) -> None:
        """Start a fresh sandbox-local RPC server for the prepared turn."""
        root = PurePosixPath(sandbox.workspace_root)
        token = str(uuid4())
        listen_port = _rpc_server_listen_port(sandbox)
        setattr(sandbox, "_dari_pi_rpc_token", token)
        envs = dict(runtime_environment)
        envs.update(
            {
                "DARI_SANDBOX_WORKSPACE_ROOT": sandbox.workspace_root,
                "DARI_STEPPABLE_CONFIG_JSON": json.dumps(
                    _build_steppable_config(
                        prepared,
                        workspace_root=sandbox.workspace_root,
                    ),
                    separators=(",", ":"),
                ),
                "DARI_PI_RPC_PORT": str(listen_port),
                "DARI_PI_RPC_TOKEN": token,
            }
        )
        result = await sandbox.run_command(
            command=(
                "bash",
                str(root / _STARTER),
                str(root / _RPC_DIR),
                str(root / _PID),
                str(root / _HTTP_SERVER),
                str(root / _SERVER),
                str(listen_port),
            ),
            envs=envs,
            timeout_seconds=45,
        )
        if result.exit_code != 0:
            raise PiSandboxRpcStartError(
                f"Failed to start Pi steppable RPC: {result.stderr or result.stdout}"
            )

    async def request(self, sandbox: Any, command: dict[str, Any]) -> dict[str, Any]:
        """Send one request to the sandbox-local RPC server and wait for a response."""
        request_id = str(uuid4())
        payload = {"id": request_id, **command}
        decoded = await asyncio.to_thread(
            _post_rpc_request,
            sandbox,
            payload,
            self._timeout_seconds,
        )
        if not isinstance(decoded, dict):
            raise RuntimeError("Pi steppable RPC response must be an object.")
        if decoded.get("success") is False:
            raise RuntimeError(str(decoded.get("error") or "Pi steppable RPC failed"))
        return decoded


def _post_rpc_request(
    sandbox: Any, payload: dict[str, Any], timeout_seconds: int
) -> dict[str, Any]:
    host = _rpc_server_host(sandbox)
    scheme = "http" if host.startswith(("localhost:", "127.0.0.1:")) else "https"
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers = {
        "content-type": "application/json",
        "accept": "application/json",
    }
    token = getattr(sandbox, "_dari_pi_rpc_token", None)
    if isinstance(token, str) and token:
        headers["authorization"] = f"Bearer {token}"
    req = urllib_request.Request(
        f"{scheme}://{host}/rpc",
        data=body,
        method="POST",
        headers=headers,
    )
    try:
        with urllib_request.urlopen(req, timeout=timeout_seconds) as response:
            decoded = json.loads(response.read().decode("utf-8") or "{}")
    except urllib_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Pi steppable RPC HTTP request failed with {exc.code}: {detail}"
        ) from exc
    except urllib_error.URLError as exc:
        raise RuntimeError(f"Pi steppable RPC HTTP request failed: {exc}") from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("Pi steppable RPC HTTP response must be an object.")
    return decoded


def _rpc_server_host(sandbox: Any) -> str:
    get_host = getattr(sandbox, "get_host", None)
    if not callable(get_host):
        raise RuntimeError("Sandbox does not expose HTTP port hosts for Pi RPC.")
    return str(get_host(_DEFAULT_HTTP_PORT))


def _rpc_server_listen_port(sandbox: Any) -> int:
    if getattr(sandbox, "backend_name", None) != "local":
        return _DEFAULT_HTTP_PORT
    host = _rpc_server_host(sandbox)
    _, separator, port_text = host.rpartition(":")
    if separator != ":":
        raise RuntimeError(f"Local Pi RPC host did not include a port: {host!r}.")
    try:
        return int(port_text)
    except ValueError as exc:
        raise RuntimeError(
            f"Local Pi RPC host port was not numeric: {host!r}."
        ) from exc


def _build_steppable_config(
    prepared: PreparedSessionExecution,
    *,
    workspace_root: str,
) -> dict[str, Any]:
    metadata = prepared.version_runtime_metadata_json or {}
    managed = (
        ((metadata.get("agent_host") or {}).get("managed_resources") or {})
        if isinstance(metadata, dict)
        else {}
    )
    tool_profile = managed.get("tool_profile") if isinstance(managed, dict) else None
    builtin_tools = (
        (tool_profile or {}).get("builtin_tools")
        if isinstance(tool_profile, dict)
        else None
    )
    return {
        "systemPrompt": managed.get("system_prompt")
        if isinstance(managed, dict)
        else None,
        "agentsMd": managed.get("agents_md") if isinstance(managed, dict) else None,
        "builtinTools": builtin_tools
        if builtin_tools is not None
        else ["read", "bash", "edit", "write"],
        "llmConfig": prepared.llm_config_json,
        "managedCustomTools": [asdict(tool) for tool in prepared.managed_custom_tools],
        "externalCustomTools": [
            asdict(tool) for tool in prepared.external_custom_tools
        ],
        "managedSkills": [asdict(skill) for skill in prepared.managed_skills],
        "extensionDirectory": build_managed_extensions_root(workspace_root),
    }


def _read_runtime_asset(filename: str) -> str:
    return (
        resources.files("agent_host.execution.pi")
        .joinpath(_RUNTIME_ASSET_DIR, filename)
        .read_text(encoding="utf-8")
    )

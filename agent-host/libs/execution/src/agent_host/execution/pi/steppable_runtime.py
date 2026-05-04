"""Sandbox-side runtime lifecycle for upstream PI steppable RPC."""

from __future__ import annotations

from dataclasses import asdict
from importlib import resources
import json
from pathlib import PurePosixPath
from typing import Any
from uuid import uuid4

from agent_host.contracts import PreparedSessionExecution

from ..source_bundle_paths import build_managed_extensions_root

_RPC_DIR = PurePosixPath(".dari") / "agent-resources" / "pi-steppable-rpc"
_SERVER = _RPC_DIR / "server.cjs"
_CLIENT = _RPC_DIR / "client.cjs"
_IN = _RPC_DIR / "rpc.in"
_OUT = _RPC_DIR / "rpc.out"
_ERR = _RPC_DIR / "rpc.err"
_PID = _RPC_DIR / "rpc.pid"
_STARTER = _RPC_DIR / "start.sh"
_RUNTIME_ASSET_DIR = "runtime_assets"
_SERVER_RESOURCE = "steppable_server.cjs"
_CLIENT_RESOURCE = "steppable_client.cjs"
_STARTER_RESOURCE = "steppable_start.sh"


class PiSandboxRpcRuntime:
    """Manage the sandbox-local PI steppable RPC process and client protocol."""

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
            str(root / _CLIENT),
            _read_runtime_asset(_CLIENT_RESOURCE),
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
            }
        )
        result = await sandbox.run_command(
            command=(
                "bash",
                str(root / _STARTER),
                str(root / _RPC_DIR),
                str(root / _IN),
                str(root / _OUT),
                str(root / _ERR),
                str(root / _PID),
                str(root / _SERVER),
            ),
            envs=envs,
            timeout_seconds=30,
        )
        if result.exit_code != 0:
            raise RuntimeError(
                f"Failed to start PI steppable RPC: {result.stderr or result.stdout}"
            )

    async def request(self, sandbox: Any, command: dict[str, Any]) -> dict[str, Any]:
        """Send one request to the sandbox-local RPC server and wait for a response."""
        root = PurePosixPath(sandbox.workspace_root)
        request_id = str(uuid4())
        payload = {"id": request_id, **command}
        result = await sandbox.run_command(
            command=(
                "node",
                str(root / _CLIENT),
                str(root / _IN),
                str(root / _OUT),
                request_id,
            ),
            envs={},
            timeout_seconds=self._timeout_seconds,
            stdin_text=json.dumps(payload, separators=(",", ":")),
        )
        if result.exit_code != 0:
            raise RuntimeError(
                f"PI steppable RPC request failed: {result.stderr or result.stdout}"
            )
        decoded = json.loads(result.stdout or "{}")
        if not isinstance(decoded, dict):
            raise RuntimeError("PI steppable RPC response must be an object.")
        if decoded.get("success") is False:
            raise RuntimeError(str(decoded.get("error") or "PI steppable RPC failed"))
        return decoded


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

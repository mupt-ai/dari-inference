"""Sandbox-side runtime lifecycle for upstream PI steppable RPC."""

from __future__ import annotations

from dataclasses import asdict
from importlib import resources
import json
from pathlib import Path, PurePosixPath
import tarfile
import tempfile
from typing import Any
from uuid import uuid4

from agent_host.contracts import PreparedSessionExecution

_RPC_DIR = PurePosixPath(".dari") / "agent-resources" / "pi-steppable-rpc"
_SERVER = _RPC_DIR / "server.cjs"
_CLIENT = _RPC_DIR / "client.cjs"
_IN = _RPC_DIR / "rpc.in"
_OUT = _RPC_DIR / "rpc.out"
_ERR = _RPC_DIR / "rpc.err"
_PID = _RPC_DIR / "rpc.pid"
_CJS_RESOURCE_DIR = "cjs"
_SERVER_RESOURCE = "steppable_server.cjs"
_CLIENT_RESOURCE = "steppable_client.cjs"


class PiSandboxRpcRuntime:
    """Manage the sandbox-local PI steppable RPC process and client protocol."""

    def __init__(
        self,
        *,
        timeout_seconds: int = 1800,
        pi_sdk_import: str | None = None,
    ) -> None:
        self._timeout_seconds = timeout_seconds
        self._pi_sdk_import = pi_sdk_import

    async def install(self, sandbox: Any) -> None:
        """Install the sandbox-local RPC server and client scripts."""
        root = PurePosixPath(sandbox.workspace_root)
        await sandbox.make_dir(str(root / _RPC_DIR))
        await sandbox.write_file(
            str(root / _SERVER),
            _read_cjs_resource(_SERVER_RESOURCE),
        )
        await sandbox.write_file(
            str(root / _CLIENT),
            _read_cjs_resource(_CLIENT_RESOURCE),
        )

    async def ensure_started(
        self,
        sandbox: Any,
        *,
        runtime_environment: dict[str, str],
        prepared: PreparedSessionExecution,
    ) -> None:
        """Start a fresh sandbox-local RPC server for the prepared turn."""
        pi_sdk_import = await self._install_pi_sdk_if_needed(sandbox)
        root = PurePosixPath(sandbox.workspace_root)
        envs = dict(runtime_environment)
        envs.update(
            {
                "DARI_SANDBOX_WORKSPACE_ROOT": sandbox.workspace_root,
                "DARI_STEPPABLE_CONFIG_JSON": json.dumps(
                    _build_steppable_config(prepared), separators=(",", ":")
                ),
            }
        )
        if pi_sdk_import:
            envs["DARI_PI_SDK_IMPORT"] = pi_sdk_import
        script = f"""
set -eu
mkdir -p {json.dumps(str(root / _RPC_DIR))}
if [ -f {json.dumps(str(root / _PID))} ]; then
  kill "$(cat {json.dumps(str(root / _PID))})" 2>/dev/null || true
fi
rm -f {json.dumps(str(root / _IN))} {json.dumps(str(root / _OUT))} {json.dumps(str(root / _ERR))} {json.dumps(str(root / _PID))}
mkfifo {json.dumps(str(root / _IN))}
: > {json.dumps(str(root / _OUT))}
: > {json.dumps(str(root / _ERR))}
nohup sh -c 'while true; do cat "$1"; done | node "$2" >> "$3" 2>> "$4"' sh {json.dumps(str(root / _IN))} {json.dumps(str(root / _SERVER))} {json.dumps(str(root / _OUT))} {json.dumps(str(root / _ERR))} >/dev/null 2>&1 &
echo $! > {json.dumps(str(root / _PID))}
sleep 0.2
kill -0 "$(cat {json.dumps(str(root / _PID))})" 2>/dev/null || (cat {json.dumps(str(root / _ERR))} >&2; exit 1)
"""
        result = await sandbox.run_command(
            command=("bash", "-lc", script),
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

    async def _install_pi_sdk_if_needed(self, sandbox: Any) -> str | None:
        if not self._pi_sdk_import:
            return None
        local_import = Path(self._pi_sdk_import)
        if not local_import.is_absolute() or not local_import.exists():
            return self._pi_sdk_import
        sdk_root = _find_sdk_root(local_import)
        if sdk_root is None:
            return self._pi_sdk_import

        root = PurePosixPath(sandbox.workspace_root)
        remote_root = root / ".dari" / "pi-sdk"
        remote_marker = remote_root / ".installed"
        remote_tar = root / ".dari" / "pi-sdk.tar.gz"
        remote_import = _remote_import_path(
            local_import=local_import,
            local_sdk_root=sdk_root,
            remote_sdk_root=remote_root,
        )

        check = await sandbox.run_command(
            command=("bash", "-lc", f"test -f {json.dumps(str(remote_marker))}"),
            envs={},
            timeout_seconds=10,
        )
        if check.exit_code == 0:
            return str(remote_import)

        with tempfile.NamedTemporaryFile(suffix=".tar.gz") as archive:
            with tarfile.open(fileobj=archive, mode="w:gz") as tar:
                for child in sdk_root.iterdir():
                    tar.add(child, arcname=child.name, recursive=True)
            archive.flush()
            archive.seek(0)
            await sandbox.write_file(str(remote_tar), archive.read())

        install = f"""
set -eu
rm -rf {json.dumps(str(remote_root))}
mkdir -p {json.dumps(str(remote_root))}
tar -xzf {json.dumps(str(remote_tar))} -C {json.dumps(str(remote_root))}
touch {json.dumps(str(remote_marker))}
"""
        result = await sandbox.run_command(
            command=("bash", "-lc", install),
            envs={},
            timeout_seconds=120,
        )
        if result.exit_code != 0:
            raise RuntimeError(
                f"Failed to install PI SDK in sandbox: {result.stderr or result.stdout}"
            )
        return str(remote_import)


def _build_steppable_config(prepared: PreparedSessionExecution) -> dict[str, Any]:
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
        "builtinTools": builtin_tools or ["read", "bash", "edit", "write"],
        "llmConfig": prepared.llm_config_json,
        "managedCustomTools": [asdict(tool) for tool in prepared.managed_custom_tools],
        "managedSkills": [asdict(skill) for skill in prepared.managed_skills],
    }


def _find_sdk_root(import_path: Path) -> Path | None:
    parts = import_path.parts
    if "node_modules" not in parts:
        return import_path if import_path.is_dir() else import_path.parent
    node_modules_index = parts.index("node_modules")
    if node_modules_index == 0:
        return None
    return Path(*parts[:node_modules_index])


def _remote_import_path(
    *,
    local_import: Path,
    local_sdk_root: Path,
    remote_sdk_root: PurePosixPath,
) -> PurePosixPath:
    relative = local_import.relative_to(local_sdk_root)
    remote = remote_sdk_root
    for part in relative.parts:
        remote /= part
    return remote


def _read_cjs_resource(filename: str) -> str:
    return (
        resources.files("agent_host.execution.pi")
        .joinpath(_CJS_RESOURCE_DIR, filename)
        .read_text(encoding="utf-8")
    )

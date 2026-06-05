"""Custom sandbox-local runtime server adapter."""

from __future__ import annotations

import asyncio
from dataclasses import replace
import json
from typing import Any, Protocol
from urllib import error as urllib_error
from urllib import request as urllib_request

from agent_host.contracts import (
    PreparedSessionExecution,
    RuntimeAdvanceRequest,
    RuntimeAdvanceResult,
    RuntimeCustomServerConfig,
)
from agent_host.contracts.custom_runtime import (
    build_custom_runtime_advance_payload,
    parse_custom_runtime_advance_response,
)

from ..sandboxes.backends import SessionSandboxAcquireResult

_CUSTOM_RUNTIME_SERVER_LOG_DIR = ".dari/custom-runtime-server"


class SessionSandboxManagerProtocol(Protocol):
    async def acquire_for_prepared_execution(
        self,
        prepared: PreparedSessionExecution,
        *,
        runtime_environment: dict[str, str],
    ) -> SessionSandboxAcquireResult: ...


class RuntimeEnvironmentResolverProtocol(Protocol):
    async def build_sandbox_environment(self, session_id: str) -> dict[str, str]: ...


class CustomRuntimeServerAdapter:
    """Advance a runtime by POSTing to a sandbox-local HTTP server."""

    def __init__(
        self,
        *,
        session_sandbox_manager: SessionSandboxManagerProtocol,
        runtime_environment_resolver: RuntimeEnvironmentResolverProtocol,
        timeout_seconds: int = 1800,
    ) -> None:
        self._session_sandbox_manager = session_sandbox_manager
        self._runtime_environment_resolver = runtime_environment_resolver
        self._timeout_seconds = timeout_seconds

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: RuntimeAdvanceRequest,
    ) -> RuntimeAdvanceResult:
        server = _require_custom_server(prepared)
        runtime_environment = (
            await self._runtime_environment_resolver.build_sandbox_environment(
                prepared.session_id
            )
        )
        acquisition = (
            await self._session_sandbox_manager.acquire_for_prepared_execution(
                prepared,
                runtime_environment=runtime_environment,
            )
        )
        sandbox = acquisition.sandbox
        host = _custom_runtime_server_host(sandbox, server)
        listen_port = _custom_runtime_server_listen_port(sandbox, server, host)
        base_url = _custom_runtime_server_base_url(sandbox, host)
        await self._ensure_server_started(
            sandbox=sandbox,
            server=server,
            runtime_environment=runtime_environment,
            base_url=base_url,
            listen_port=listen_port,
        )
        response = await asyncio.to_thread(
            _post_json,
            base_url,
            server.advance_path,
            build_custom_runtime_advance_payload(prepared, request),
            self._timeout_seconds,
        )
        parsed = parse_custom_runtime_advance_response(response)
        state_ref = (
            parsed.state_ref if parsed.state_returned else request.state.state_ref
        )
        return RuntimeAdvanceResult(
            state=replace(request.state, state_ref=state_ref),
            events=parsed.events,
            next_action_json=parsed.action_json,
        )

    async def _ensure_server_started(
        self,
        *,
        sandbox: Any,
        server: RuntimeCustomServerConfig,
        runtime_environment: dict[str, str],
        base_url: str,
        listen_port: int,
    ) -> None:
        if await self._healthcheck(base_url=base_url, server=server):
            return
        result = await sandbox.run_command(
            command=(
                "bash",
                "-lc",
                "mkdir -p "
                + _CUSTOM_RUNTIME_SERVER_LOG_DIR
                + " && (nohup "
                + server.command
                + " < /dev/null"
                + " > "
                + _CUSTOM_RUNTIME_SERVER_LOG_DIR
                + "/server.log 2>&1 & echo $! > "
                + _CUSTOM_RUNTIME_SERVER_LOG_DIR
                + "/server.pid)",
            ),
            envs=_custom_runtime_server_process_environment(
                runtime_environment,
                server=server,
                listen_port=listen_port,
            ),
            timeout_seconds=15,
        )
        if result.exit_code != 0:
            raise RuntimeError(
                "Failed to start custom runtime server: "
                + (result.stderr or result.stdout or result.error or "unknown error")
            )
        deadline = asyncio.get_running_loop().time() + 15
        while asyncio.get_running_loop().time() < deadline:
            if await self._healthcheck(base_url=base_url, server=server):
                return
            await asyncio.sleep(0.25)
        raise RuntimeError("Custom runtime server did not become healthy.")

    async def _healthcheck(
        self, *, base_url: str, server: RuntimeCustomServerConfig
    ) -> bool:
        try:
            return await asyncio.to_thread(
                _get_ok,
                base_url,
                server.health_path,
                5,
            )
        except RuntimeError:
            return False


def _require_custom_server(
    prepared: PreparedSessionExecution,
) -> RuntimeCustomServerConfig:
    if prepared.custom_server is None:
        raise RuntimeError(
            "customRuntimeServer harness requires harness.customRuntimeServer."
        )
    return prepared.custom_server


def _custom_runtime_server_host(sandbox: Any, server: RuntimeCustomServerConfig) -> str:
    get_host = getattr(sandbox, "get_host", None)
    if not callable(get_host):
        raise RuntimeError(
            "Sandbox does not expose HTTP port hosts for custom runtime servers."
        )
    return str(get_host(server.port))


def _custom_runtime_server_base_url(sandbox: Any, host: str) -> str:
    secure = getattr(sandbox, "backend_name", None) != "local"
    scheme = "https" if secure else "http"
    return f"{scheme}://{host}"


def _custom_runtime_server_listen_port(
    sandbox: Any, server: RuntimeCustomServerConfig, host: str
) -> int:
    if getattr(sandbox, "backend_name", None) != "local":
        return server.port
    _, separator, port_text = host.rpartition(":")
    if separator != ":":
        raise RuntimeError(
            f"Local custom runtime server host did not include a port: {host!r}."
        )
    try:
        return int(port_text)
    except ValueError as exc:
        raise RuntimeError(
            f"Local custom runtime server host port was not numeric: {host!r}."
        ) from exc


def _custom_runtime_server_process_environment(
    runtime_environment: dict[str, str],
    *,
    server: RuntimeCustomServerConfig,
    listen_port: int,
) -> dict[str, str]:
    envs = dict(runtime_environment)
    envs.setdefault("PORT", str(listen_port))
    envs.update(
        {
            "DARI_CUSTOM_RUNTIME_SERVER_PORT": str(listen_port),
            "DARI_CUSTOM_RUNTIME_SERVER_MANIFEST_PORT": str(server.port),
            "DARI_CUSTOM_RUNTIME_SERVER_HEALTH_PATH": server.health_path,
            "DARI_CUSTOM_RUNTIME_SERVER_ADVANCE_PATH": server.advance_path,
        }
    )
    return envs


def _get_ok(base_url: str, path: str, timeout_seconds: int) -> bool:
    url = _url(base_url, path)
    req = urllib_request.Request(
        url, method="GET", headers={"accept": "application/json"}
    )
    try:
        with urllib_request.urlopen(req, timeout=timeout_seconds) as response:
            return 200 <= response.status < 300
    except (urllib_error.HTTPError, urllib_error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"custom runtime server healthcheck failed: {exc}") from exc


def _post_json(
    base_url: str,
    path: str,
    payload: dict[str, object],
    timeout_seconds: int,
) -> dict[str, object]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib_request.Request(
        _url(base_url, path),
        data=body,
        method="POST",
        headers={
            "content-type": "application/json",
            "accept": "application/json",
        },
    )
    try:
        with urllib_request.urlopen(req, timeout=timeout_seconds) as response:
            decoded = json.loads(response.read().decode("utf-8") or "{}")
    except urllib_error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"custom runtime server request failed with HTTP {exc.code}: {detail}"
        ) from exc
    except (urllib_error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"custom runtime server request failed: {exc}") from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("custom runtime server response must be an object.")
    return decoded


def _url(base_url: str, path: str) -> str:
    return f"{base_url}{path}"

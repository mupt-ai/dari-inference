"""Modal-backed sandbox implementations."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from contextlib import suppress
from pathlib import PurePosixPath
from urllib.parse import urlparse

import modal
from modal.exception import (
    ExecTimeoutError,
    NotFoundError,
    SandboxFilesystemNotFoundError,
)

from ..runtime import BUNDLE_ROOT, WORKSPACE_ROOT, RuntimeSandbox, SandboxCommandResult
from .constants import DEFAULT_MODAL_MEMORY_MB, DEFAULT_MODAL_VCPU
from .credentials import parse_modal_token_credentials

_PI_RPC_PORT = 8765
_MODAL_APP_NAME = "dari-agent-host-sandboxes"
_MODAL_ENTRYPOINT = ("sleep", "infinity")


class ModalRuntimeSandbox:
    """Thin async wrapper over Modal's synchronous Sandbox SDK."""

    backend_name = "modal"
    bundle_root = BUNDLE_ROOT
    workspace_root = WORKSPACE_ROOT

    def __init__(
        self,
        sandbox,  # noqa: ANN001
        *,
        internet_access: bool = False,
        cpu_count: int | None = None,
        memory_mb: int | None = None,
    ) -> None:
        self._sandbox = sandbox
        self.sandbox_id = str(sandbox.object_id)
        self._internet_access = internet_access
        self._cpu_count = cpu_count
        self._memory_mb = memory_mb
        self._snapshot_image_id: str | None = None
        self._host_cache: dict[int, str] = {}

    async def run_command(
        self,
        *,
        command: Sequence[str],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None = None,
    ) -> SandboxCommandResult:
        return await asyncio.to_thread(
            self._run_command_sync,
            tuple(command),
            envs,
            timeout_seconds,
            stdin_text,
        )

    async def path_exists(self, path: str) -> bool:
        try:
            await asyncio.to_thread(self._sandbox.filesystem.stat, path)
        except SandboxFilesystemNotFoundError:
            return False
        return True

    async def make_dir(self, path: str) -> bool:
        existed = await self.path_exists(path)
        await asyncio.to_thread(
            self._sandbox.filesystem.make_directory,
            path,
            create_parents=True,
        )
        return not existed

    async def read_file(self, path: str) -> bytes:
        return await asyncio.to_thread(self._sandbox.filesystem.read_bytes, path)

    async def write_file(self, path: str, data: bytes | str) -> None:
        await asyncio.to_thread(self._write_file_sync, path, data)

    def get_host(self, port: int) -> str:
        cached = self._host_cache.get(port)
        if cached is not None:
            return cached
        tunnels = self._sandbox.tunnels()
        tunnel = tunnels.get(port)
        if tunnel is None:
            raise RuntimeError(f"Modal sandbox did not expose port {port}.")
        parsed = urlparse(str(tunnel.url))
        host = parsed.netloc or parsed.path
        if not host:
            raise RuntimeError(f"Modal tunnel for port {port} did not include a host.")
        self._host_cache[port] = host
        return host

    async def pause(self) -> None:
        image = await asyncio.to_thread(self._sandbox.snapshot_filesystem)
        image_id = getattr(image, "object_id", None)
        if not isinstance(image_id, str) or not image_id.strip():
            raise RuntimeError("Modal sandbox snapshot did not return an image id.")
        self._snapshot_image_id = image_id.strip()
        await asyncio.to_thread(self._sandbox.terminate, wait=True)

    async def close(self) -> None:
        with suppress(Exception):
            await asyncio.to_thread(self._sandbox.terminate, wait=True)

    @property
    def snapshot_image_id(self) -> str | None:
        return self._snapshot_image_id

    @property
    def internet_access(self) -> bool:
        return self._internet_access

    @property
    def cpu_count(self) -> int | None:
        return self._cpu_count

    @property
    def memory_mb(self) -> int | None:
        return self._memory_mb

    def _run_command_sync(
        self,
        command: tuple[str, ...],
        envs: dict[str, str],
        timeout_seconds: float,
        stdin_text: str | None,
    ) -> SandboxCommandResult:
        try:
            process = self._sandbox.exec(
                *command,
                env=envs,
                workdir=self.workspace_root,
                timeout=int(timeout_seconds),
                text=True,
            )
            if stdin_text is not None:
                process.stdin.write(stdin_text)
                process.stdin.write_eof()
                process.stdin.drain()
            exit_code = int(process.wait())
            stdout = str(process.stdout.read())
            stderr = str(process.stderr.read())
            error = None
            if exit_code == -1:
                error = f"Command timed out after {timeout_seconds} seconds."
            return SandboxCommandResult(
                exit_code=124 if exit_code == -1 else exit_code,
                stdout=stdout,
                stderr=stderr,
                error=error,
            )
        except ExecTimeoutError:
            return SandboxCommandResult(
                exit_code=124,
                stdout="",
                stderr="",
                error=f"Command timed out after {timeout_seconds} seconds.",
            )

    def _write_file_sync(self, path: str, data: bytes | str) -> None:
        parent = str(PurePosixPath(path).parent)
        if parent and parent != ".":
            self._sandbox.filesystem.make_directory(parent, create_parents=True)
        if isinstance(data, str):
            self._sandbox.filesystem.write_text(data, path)
            return
        self._sandbox.filesystem.write_bytes(data, path)


class ModalRuntimeSandboxProvider:
    """Create Modal-backed sandboxes."""

    def __init__(
        self,
        *,
        image_id: str | None = None,
        api_key: str,
        app_name: str = _MODAL_APP_NAME,
        cpu_count: int | None = None,
        memory_mb: int | None = None,
    ) -> None:
        self._image_id = image_id
        self._credentials = parse_modal_token_credentials(api_key)
        self._app_name = app_name
        self._cpu_count = cpu_count
        self._memory_mb = memory_mb

    async def create_sandbox(
        self,
        *,
        session_id: str,
        message_id: str,
        attempt: int,
        envs: dict[str, str],
        metadata: dict[str, str],
        timeout_seconds: int,
        internet_access: bool = False,
    ) -> RuntimeSandbox:
        return await asyncio.to_thread(
            self._create_sandbox_sync,
            envs,
            {
                **metadata,
                "session_id": session_id,
                "message_id": message_id,
                "attempt": str(attempt),
            },
            timeout_seconds,
            internet_access,
        )

    async def connect_sandbox(
        self,
        *,
        sandbox_id: str,
        timeout_seconds: int,
        internet_access: bool = False,
    ) -> RuntimeSandbox:
        del timeout_seconds
        return await asyncio.to_thread(
            self._connect_sandbox_sync,
            sandbox_id,
            internet_access,
        )

    async def create_sandbox_from_image(
        self,
        *,
        image_id: str,
        envs: dict[str, str],
        tags: dict[str, str],
        timeout_seconds: int,
        internet_access: bool = False,
    ) -> RuntimeSandbox:
        return await asyncio.to_thread(
            self._create_sandbox_sync,
            envs,
            tags,
            timeout_seconds,
            internet_access,
            image_id,
        )

    def _create_sandbox_sync(
        self,
        envs: dict[str, str],
        tags: dict[str, str],
        timeout_seconds: int,
        internet_access: bool = False,
        image_id: str | None = None,
    ) -> RuntimeSandbox:
        client = self._client()
        app = modal.App.lookup(self._app_name, create_if_missing=True, client=client)
        resolved_image_id = image_id or self._image_id
        resolved_cpu_count = self._cpu_count or DEFAULT_MODAL_VCPU
        resolved_memory_mb = self._memory_mb or DEFAULT_MODAL_MEMORY_MB
        if resolved_image_id is None:
            raise RuntimeError(
                "Modal session sandbox provisioning requires a prepared runtime image."
            )
        image = modal.Image.from_id(resolved_image_id, client=client)
        sandbox = modal.Sandbox.create(
            *_MODAL_ENTRYPOINT,
            app=app,
            image=image,
            env=envs,
            tags=tags,
            timeout=timeout_seconds,
            idle_timeout=timeout_seconds,
            workdir=WORKSPACE_ROOT,
            block_network=False,
            outbound_cidr_allowlist=_outbound_cidr_allowlist(internet_access),
            encrypted_ports=[_PI_RPC_PORT],
            cpu=(float(resolved_cpu_count), float(resolved_cpu_count)),
            memory=(resolved_memory_mb, resolved_memory_mb),
            client=client,
        )
        with suppress(Exception):
            sandbox.filesystem.make_directory(WORKSPACE_ROOT, create_parents=True)
        return ModalRuntimeSandbox(
            sandbox,
            internet_access=internet_access,
            cpu_count=self._cpu_count,
            memory_mb=self._memory_mb,
        )

    def _connect_sandbox_sync(
        self,
        sandbox_id: str,
        internet_access: bool = False,
    ) -> RuntimeSandbox:
        client = self._client()
        try:
            sandbox = modal.Sandbox.from_id(sandbox_id, client=client)
        except NotFoundError as exc:
            raise RuntimeError(f"Modal sandbox {sandbox_id!r} was not found.") from exc
        return ModalRuntimeSandbox(
            sandbox,
            internet_access=internet_access,
            cpu_count=self._cpu_count,
            memory_mb=self._memory_mb,
        )

    def _client(self):  # noqa: ANN202
        return modal.Client.from_credentials(
            self._credentials.token_id,
            self._credentials.token_secret,
        )


def _outbound_cidr_allowlist(internet_access: bool) -> list[str] | None:
    if internet_access:
        return None
    return []

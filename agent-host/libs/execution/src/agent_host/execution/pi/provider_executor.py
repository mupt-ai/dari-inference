"""Host-side PI provider execution through the Node pi-ai SDK."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
from typing import Any

from agent_host.contracts import PiProviderCallRequest, PiProviderCallResult
from ..runtime.environment import SessionRuntimeEnvironmentResolver


class PiAiProviderExecutor:
    """Execute provider calls with pi-ai from the Python session worker."""

    def __init__(
        self,
        *,
        runner_path: str,
        timeout_seconds: int,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver | None = None,
        object_store_bucket: str | None = None,
        object_store_filesystem_root: str | None = None,
        pi_ai_import: str | None = None,
    ) -> None:
        self._runner_path = runner_path
        self._timeout_seconds = timeout_seconds
        self._runtime_environment_resolver = runtime_environment_resolver
        self._object_store_bucket = object_store_bucket
        self._object_store_filesystem_root = object_store_filesystem_root
        self._pi_ai_import = pi_ai_import

    async def run_provider_call(
        self,
        request: PiProviderCallRequest,
        *,
        session_id: str,
    ) -> PiProviderCallResult:
        llm_credential = None
        if self._runtime_environment_resolver is not None:
            llm_credential = (
                await self._runtime_environment_resolver.resolve_llm_credential(
                    session_id
                )
            )
        payload = {
            "request": asdict(request),
            "settings": {
                "openrouter_api_key": (
                    None if llm_credential is None else llm_credential.value
                ),
                "openrouter_api_key_managed": (
                    llm_credential is None or llm_credential.managed
                ),
                "timeout_seconds": self._timeout_seconds,
                "object_store_bucket": self._object_store_bucket,
                "object_store_filesystem_root": self._object_store_filesystem_root,
            },
        }
        process = await asyncio.create_subprocess_exec(
            "node",
            self._runner_path,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={
                **dict(os.environ),
                **(
                    {"DARI_PI_AI_IMPORT": self._pi_ai_import}
                    if self._pi_ai_import
                    else {}
                ),
            },
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(json.dumps(payload).encode("utf-8")),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError:
            process.kill()
            stdout, stderr = await process.communicate()
            raise RuntimeError(
                f"pi-ai provider runner timed out after {self._timeout_seconds}s: "
                f"{stderr.decode('utf-8', errors='replace')}"
            )
        if process.returncode != 0:
            raise RuntimeError(
                "pi-ai provider runner failed: "
                + stderr.decode("utf-8", errors="replace")
            )
        try:
            decoded = json.loads(stdout.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"pi-ai provider runner returned invalid JSON: {stdout!r}"
            ) from exc
        if not isinstance(decoded, dict):
            raise RuntimeError("pi-ai provider runner response must be an object.")
        return PiProviderCallResult(
            kind=_require_string(decoded, "kind"),
            message_json=_optional_dict(decoded.get("message_json")),
            result_json=decoded.get("result_json"),
            cost_json=decoded.get("cost_json"),
        )


def default_provider_runner_path() -> str:
    return str(
        Path(__file__).parents[5]
        / "services"
        / "worker"
        / "app"
        / "pi_provider_runner.cjs"
    )


def _require_string(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"provider runner field {key!r} must be a string")
    return value


def _optional_dict(value: object) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise RuntimeError("provider runner message_json must be an object")
    return value

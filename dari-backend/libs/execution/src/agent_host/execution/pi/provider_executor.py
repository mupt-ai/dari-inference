"""Host-side PI provider execution through the Node pi-ai SDK."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import json
import os
from pathlib import Path
from typing import Literal, cast

from agent_host.contracts import (
    PiProviderCallRequest,
    PiProviderCallResult,
    PiProviderCost,
)
from agent_host.contracts.payload_helpers import (
    optional_bool,
    optional_dict,
    optional_string,
    require_int,
    require_string,
)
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
                "llm_api_key": (
                    None if llm_credential is None else llm_credential.value
                ),
                "llm_api_key_name": (
                    None if llm_credential is None else llm_credential.name
                ),
                "llm_api_key_managed": (
                    llm_credential is None or llm_credential.managed
                ),
                # Backward-compatible setting names for the runner while callers
                # migrate to the provider-neutral keys above.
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
            kind=require_string(decoded, "kind", label="provider runner field"),
            message_json=optional_dict(
                decoded.get("message_json"), label="provider runner message_json"
            ),
            result_json=decoded.get("result_json"),
            cost_json=parse_provider_cost(decoded.get("cost_json")),
        )


def parse_provider_cost(value: object) -> PiProviderCost | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise RuntimeError("Expected provider runner cost_json to be an object.")
    provider = require_string(value, "provider", label="provider cost field")
    if provider not in {"openrouter", "openai", "anthropic"}:
        raise RuntimeError(f"Unsupported provider cost provider {provider!r}.")
    return PiProviderCost(
        provider=cast(Literal["openrouter", "openai", "anthropic"], provider),
        model=require_string(value, "model", label="provider cost field"),
        input_tokens=require_int(value, "input_tokens", label="provider cost field"),
        cached_input_tokens=require_int(
            value, "cached_input_tokens", label="provider cost field"
        ),
        reasoning_tokens=require_int(
            value, "reasoning_tokens", label="provider cost field"
        ),
        output_tokens=require_int(value, "output_tokens", label="provider cost field"),
        total_cost_usd=require_string(
            value, "total_cost_usd", label="provider cost field"
        ),
        started_at=require_string(value, "started_at", label="provider cost field"),
        ended_at=require_string(value, "ended_at", label="provider cost field"),
        provider_request_id=optional_string(
            value, "provider_request_id", label="provider cost field"
        ),
        input_cost_usd=optional_string(
            value, "input_cost_usd", label="provider cost field"
        ),
        cached_input_cost_usd=optional_string(
            value, "cached_input_cost_usd", label="provider cost field"
        ),
        reasoning_cost_usd=optional_string(
            value, "reasoning_cost_usd", label="provider cost field"
        ),
        output_cost_usd=optional_string(
            value, "output_cost_usd", label="provider cost field"
        ),
        metadata_json=optional_dict(
            value.get("metadata_json"), label="provider cost metadata_json"
        ),
        managed=optional_bool(
            value, "managed", default=True, label="provider cost field"
        ),
    )


def default_provider_runner_path() -> str:
    return str(
        Path(__file__).parents[5]
        / "services"
        / "worker"
        / "app"
        / "runtime_assets"
        / "pi_provider_runner.cjs"
    )

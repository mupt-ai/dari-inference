"""Host-side LLM provider execution through the Node provider runner."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import asdict
import json
import os
from pathlib import Path
from typing import Literal, cast

from agent_host.contracts import (
    RuntimeLlmCallRequest,
    RuntimeLlmCallResult,
    RuntimeLlmCost,
)
from agent_host.contracts.helpers.payload_fields import (
    optional_bool,
    optional_dict,
    optional_string,
    require_int,
    require_string,
)
from .provider_request_refs import resolve_provider_call_request
from .provider_request_refs import ProviderRequestStore
from ..runtime.environment import SessionRuntimeEnvironmentResolver


class LlmProviderExecutor:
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
        snapshot_store: ProviderRequestStore | None = None,
        routing_base_url: str | None = None,
    ) -> None:
        self._runner_path = runner_path
        self._timeout_seconds = timeout_seconds
        self._runtime_environment_resolver = runtime_environment_resolver
        self._object_store_bucket = object_store_bucket
        self._object_store_filesystem_root = object_store_filesystem_root
        self._pi_ai_import = pi_ai_import
        self._snapshot_store = snapshot_store
        self._routing_base_url = _optional_string(routing_base_url)

    async def run_provider_call(
        self,
        request: RuntimeLlmCallRequest,
        *,
        session_id: str,
    ) -> RuntimeLlmCallResult:
        llm_credential = None
        if self._runtime_environment_resolver is not None:
            llm_credential = (
                await self._runtime_environment_resolver.resolve_llm_credential(
                    session_id
                )
            )
        resolved_request = await resolve_provider_call_request(
            snapshot_store=self._snapshot_store,
            request=request,
        )
        settings = {
            "llm_api_key": None if llm_credential is None else llm_credential.value,
            "llm_api_key_name": None if llm_credential is None else llm_credential.name,
            "llm_api_key_managed": llm_credential is None or llm_credential.managed,
            "timeout_seconds": self._timeout_seconds,
            "object_store_bucket": self._object_store_bucket,
            "object_store_filesystem_root": self._object_store_filesystem_root,
        }
        if self._routing_base_url is not None:
            settings["routing_base_url"] = self._routing_base_url
        if llm_credential is not None:
            routing_router_id = getattr(llm_credential, "routing_router_id", None)
            routing_organization_id = getattr(
                llm_credential, "routing_organization_id", None
            )
            if routing_router_id is not None:
                settings["routing_router_id"] = routing_router_id
            if routing_organization_id is not None:
                settings["routing_organization_id"] = routing_organization_id
        payload = {"request": asdict(resolved_request), "settings": settings}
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
            stdout, stderr = await _kill_provider_process(process)
            raise RuntimeError(
                f"pi-ai provider runner timed out after {self._timeout_seconds}s: "
                f"{stderr.decode('utf-8', errors='replace')}"
            )
        except asyncio.CancelledError:
            await _kill_provider_process(process)
            raise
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
        message_json = optional_dict(
            decoded.get("message_json"), label="provider runner message_json"
        )
        provider_failure = provider_failure_from_assistant_message(message_json)
        context_overflow = optional_bool(
            decoded, "context_overflow", default=False, label="provider runner field"
        )
        if provider_failure is not None and context_overflow is not True:
            raise RuntimeError(
                f"pi-ai provider runner returned unusable assistant message: {provider_failure}"
            )
        return RuntimeLlmCallResult(
            kind=require_string(decoded, "kind", label="provider runner field"),
            message_json=message_json,
            result_json=decoded.get("result_json"),
            cost_json=parse_provider_cost(decoded.get("cost_json")),
            context_overflow=context_overflow is True,
        )


async def _kill_provider_process(
    process: asyncio.subprocess.Process,
) -> tuple[bytes, bytes]:
    with suppress(ProcessLookupError):
        process.kill()
    return await process.communicate()


def provider_failure_from_assistant_message(message: dict | None) -> str | None:
    """Return failure text for assistant messages that should fail the activity.

    pi-ai provider streams encode API/stream failures as assistant messages with
    stopReason=error. Empty assistant messages are also unusable for Pi turns.
    Treat both as activity failures so Temporal's provider retry policy handles
    retries at the activity boundary.
    """
    if message is None:
        return "provider call returned no assistant message"
    if message.get("stopReason") == "error":
        error_message = message.get("errorMessage")
        if isinstance(error_message, str) and error_message.strip():
            return error_message
        return "assistant message had stopReason=error"
    if _is_empty_assistant_message(message):
        return "assistant message had empty content"
    return None


def _is_empty_assistant_message(message: dict) -> bool:
    content = message.get("content")
    if not isinstance(content, list):
        return True
    for item in content:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "toolCall":
            return False
        text = item.get("text")
        if item.get("type") == "text" and isinstance(text, str) and text.strip():
            return False
    return True


def parse_provider_cost(value: object) -> RuntimeLlmCost | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise RuntimeError("Expected provider runner cost_json to be an object.")
    provider = require_string(value, "provider", label="provider cost field")
    if provider not in {"openrouter", "openai", "anthropic"}:
        raise RuntimeError(f"Unsupported provider cost provider {provider!r}.")
    return RuntimeLlmCost(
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
        / "llm_provider_runner.cjs"
    )


def _optional_string(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip().rstrip("/")
    return stripped or None

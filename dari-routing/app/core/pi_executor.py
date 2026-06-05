"""Python wrapper around the Node pi-ai chat runner."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import dataclass
import json
import os
from pathlib import Path

from app.core.model_registry import ResolvedModel
from app.core.pi_payloads import build_pi_context, build_pi_options
from app.schemas.routing import NormalizedRoutingRequest


@dataclass(frozen=True, slots=True)
class PiExecutionRequest:
    """Concrete provider execution request for the pi-ai runner."""

    request: NormalizedRoutingRequest
    selected_model: ResolvedModel
    provider_api_key: str | None


@dataclass(frozen=True, slots=True)
class ProviderExecutionError(RuntimeError):
    """Provider-facing execution error returned by the Node runner."""

    message: str
    code: str = "provider_execution_failed"
    status_code: int = 502
    error_type: str = "server_error"
    metadata: dict[str, object] | None = None

    def __str__(self) -> str:
        return self.message


class PiChatExecutor:
    """Execute normalized chat requests through pi-ai."""

    def __init__(
        self,
        *,
        runner_path: str,
        pi_ai_import: str,
        timeout_seconds: int,
    ) -> None:
        self._runner_path = runner_path
        self._pi_ai_import = pi_ai_import
        self._timeout_seconds = timeout_seconds

    async def complete(self, request: PiExecutionRequest) -> dict[str, object]:
        """Return the final Pi assistant message for a non-streaming request."""
        process = await self._start_process()
        payload = self._runner_payload(request, mode="complete")
        try:
            stdout, _stderr = await asyncio.wait_for(
                process.communicate(json.dumps(payload).encode("utf-8")),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            await _kill_process(process)
            raise ProviderExecutionError(
                message="Provider request timed out.",
                code="provider_timeout",
                status_code=504,
            ) from exc
        except asyncio.CancelledError:
            await _kill_process(process)
            raise

        if process.returncode != 0:
            decoded = _decode_runner_json(stdout)
            error = decoded.get("error")
            if isinstance(error, dict):
                raise _provider_execution_error(error)
            raise ProviderExecutionError(message="Provider request failed.")
        decoded = _decode_runner_json(stdout)
        error = decoded.get("error")
        if isinstance(error, dict):
            raise _provider_execution_error(error)
        message = decoded.get("message")
        if not isinstance(message, dict):
            raise ProviderExecutionError(message="Provider request failed.")
        return message

    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        """Yield Pi assistant message events from the Node runner."""
        process = await self._start_process()
        payload = self._runner_payload(request, mode="stream")
        if process.stdin is None or process.stdout is None:
            raise ProviderExecutionError(message="Provider request failed.")

        try:
            process.stdin.write(json.dumps(payload).encode("utf-8"))
            await process.stdin.drain()
            process.stdin.write_eof()

            terminal_event_seen = False
            while True:
                line = await asyncio.wait_for(
                    process.stdout.readline(),
                    timeout=self._timeout_seconds,
                )
                if not line:
                    break
                decoded = _decode_runner_json_line(line)
                event = decoded.get("event")
                if not isinstance(event, dict):
                    raise ProviderExecutionError(message="Provider request failed.")
                if event.get("type") in {"done", "error"}:
                    terminal_event_seen = True
                yield event
        except asyncio.TimeoutError as exc:
            await _kill_process(process)
            raise ProviderExecutionError(
                message="Provider request timed out.",
                code="provider_timeout",
                status_code=504,
            ) from exc
        except asyncio.CancelledError:
            await _kill_process(process)
            raise
        except (BrokenPipeError, ConnectionResetError) as exc:
            await _kill_process(process)
            raise ProviderExecutionError(message="Provider request failed.") from exc

        _stderr = b""
        if process.stderr is not None:
            _stderr = await process.stderr.read()
        returncode = await process.wait()
        if returncode != 0:
            raise ProviderExecutionError(message="Provider request failed.")
        if not terminal_event_seen:
            raise ProviderExecutionError(
                message="Provider stream ended before a final event.",
                code="stream_interrupted",
            )

    async def _start_process(self) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            "node",
            self._runner_path,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={
                **dict(os.environ),
                "DARI_PI_AI_IMPORT": self._pi_ai_import,
            },
        )

    def _runner_payload(
        self,
        request: PiExecutionRequest,
        *,
        mode: str,
    ) -> dict[str, object]:
        return {
            "mode": mode,
            "model": _model_payload(request.selected_model),
            "context": build_pi_context(request.request),
            "options": build_pi_options(
                request.request,
                provider_api_key=request.provider_api_key,
            ),
            "settings": {
                "timeout_seconds": self._timeout_seconds,
            },
        }


def _model_payload(model: ResolvedModel) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": model.model_id,
        "idOverride": model.model_id,
        "name": model.name,
        "provider": model.provider,
        "api": model.api,
        "input": list(model.input),
        "reasoning": model.reasoning,
        "cost": {
            "input": model.pricing.input,
            "output": model.pricing.output,
            "cacheRead": model.pricing.cache_read,
            "cacheWrite": model.pricing.cache_write,
        },
        "contextWindow": model.context_window,
        "maxTokens": model.max_tokens,
    }
    if model.base_url is not None:
        payload["baseUrl"] = model.base_url
    return payload


def default_pi_chat_runner_path() -> str:
    """Return the packaged Node runner path."""
    return str(Path(__file__).parents[1] / "runtime_assets" / "pi_chat_runner.cjs")


async def _kill_process(process: asyncio.subprocess.Process) -> None:
    with suppress(ProcessLookupError):
        process.kill()
    await process.communicate()


def _decode_runner_json(stdout: bytes) -> dict[str, object]:
    try:
        decoded = json.loads(stdout.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ProviderExecutionError(message="Provider request failed.") from exc
    if not isinstance(decoded, dict):
        raise ProviderExecutionError(message="Provider request failed.")
    return decoded


def _decode_runner_json_line(line: bytes) -> dict[str, object]:
    try:
        decoded = json.loads(line.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise ProviderExecutionError(message="Provider request failed.") from exc
    if not isinstance(decoded, dict):
        raise ProviderExecutionError(message="Provider request failed.")
    return decoded


def _provider_execution_error(error: dict[str, object]) -> ProviderExecutionError:
    message = _string_field(error, "message") or "Provider request failed."
    code = _string_field(error, "code") or "provider_execution_failed"
    error_type = _string_field(error, "type") or "server_error"
    metadata = error.get("metadata")
    return ProviderExecutionError(
        message=message,
        code=code,
        status_code=_status_code(error.get("status")),
        error_type=error_type,
        metadata=metadata if isinstance(metadata, dict) else None,
    )


def _string_field(value: dict[str, object], key: str) -> str | None:
    item = value.get(key)
    return item if isinstance(item, str) and item else None


def _status_code(value: object) -> int:
    if isinstance(value, int) and 400 <= value <= 599:
        return value
    return 502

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
            stdout, stderr = await asyncio.wait_for(
                process.communicate(json.dumps(payload).encode("utf-8")),
                timeout=self._timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            await _kill_process(process)
            raise RuntimeError("pi-ai chat runner timed out") from exc
        except asyncio.CancelledError:
            await _kill_process(process)
            raise

        if process.returncode != 0:
            raise RuntimeError(
                "pi-ai chat runner failed: " + stderr.decode("utf-8", errors="replace")
            )
        decoded = _decode_runner_json(stdout)
        message = decoded.get("message")
        if not isinstance(message, dict):
            raise RuntimeError("pi-ai chat runner response missing message object.")
        return message

    async def stream_events(
        self,
        request: PiExecutionRequest,
    ) -> AsyncIterator[dict[str, object]]:
        """Yield Pi assistant message events from the Node runner."""
        process = await self._start_process()
        payload = self._runner_payload(request, mode="stream")
        if process.stdin is None or process.stdout is None:
            raise RuntimeError("pi-ai chat runner pipes were not created.")

        process.stdin.write(json.dumps(payload).encode("utf-8"))
        process.stdin.write_eof()

        try:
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
                    raise RuntimeError("pi-ai chat runner stream item missing event.")
                yield event
        except asyncio.TimeoutError as exc:
            await _kill_process(process)
            raise RuntimeError("pi-ai chat runner timed out") from exc
        except asyncio.CancelledError:
            await _kill_process(process)
            raise

        stderr = b""
        if process.stderr is not None:
            stderr = await process.stderr.read()
        returncode = await process.wait()
        if returncode != 0:
            raise RuntimeError(
                "pi-ai chat runner failed: " + stderr.decode("utf-8", errors="replace")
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
            "context": build_pi_context(request.request, request.selected_model),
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
        raise RuntimeError(
            f"pi-ai chat runner returned invalid JSON: {stdout!r}"
        ) from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("pi-ai chat runner response must be an object.")
    return decoded


def _decode_runner_json_line(line: bytes) -> dict[str, object]:
    try:
        decoded = json.loads(line.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"pi-ai chat runner returned invalid JSON line: {line!r}"
        ) from exc
    if not isinstance(decoded, dict):
        raise RuntimeError("pi-ai chat runner stream item must be an object.")
    return decoded

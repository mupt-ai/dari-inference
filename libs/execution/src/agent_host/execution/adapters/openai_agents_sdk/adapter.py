"""Sandbox-backed OpenAI Agents execution adapter."""

from __future__ import annotations

import json
import textwrap
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application.messages import (
    MessageEventSpec,
    MessageProcessingResult,
)
from agent_host.contracts import MessageResponse
from agent_host.db import Session, Version

from ...sandboxes import RuntimeSandboxProvider
from ...session_workspaces import SessionWorkspaceStore

DEFAULT_TIMEOUT_SECONDS = 1800
RESULT_MARKER = "__DARI_RESULT__"


class OpenAIAgentsAdapter:
    """Execute one message attempt inside one isolated sandbox."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        sandbox_provider: RuntimeSandboxProvider,
        workspace_store: SessionWorkspaceStore,
        default_timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._sandbox_provider = sandbox_provider
        self._workspace_store = workspace_store
        self._default_timeout_seconds = default_timeout_seconds

    async def __call__(self, message: MessageResponse) -> MessageProcessingResult:
        loaded = await self._load_session_context(message.session_id)
        if loaded is None:
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": "Session not found."}},
            )
        session_record, version = loaded

        manifest = version.manifest_json
        if manifest.get("sdk") != "openai-agents":
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": "Only openai-agents is supported."}},
            )
        try:
            requested_secret_names = _manifest_secret_names(manifest)
        except ValueError as exc:
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )
        if requested_secret_names:
            return MessageProcessingResult(
                status="failed",
                output={
                    "error": {
                        "message": (
                            "Runtime secret injection is not implemented yet for "
                            f"declared manifest secrets: {', '.join(requested_secret_names)}."
                        )
                    }
                },
            )

        try:
            sandbox_envs = self._build_runtime_env(
                manifest=manifest,
                version=version,
                message=message,
            )
        except ValueError as exc:
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )

        sandbox = None
        runtime_result: MessageProcessingResult | None = None
        persistence_error: Exception | None = None
        workspace_restored = False

        try:
            timeout_seconds = _manifest_timeout_seconds(
                manifest,
                default_timeout_seconds=self._default_timeout_seconds,
            )
            sandbox = await self._sandbox_provider.create_sandbox(
                session_id=session_record.id,
                message_id=message.id,
                attempt=message.attempt,
                envs=sandbox_envs,
                metadata={"version_id": version.id},
                timeout_seconds=timeout_seconds,
            )
            await self._workspace_store.restore_workspace(
                session_id=session_record.id,
                sandbox=sandbox,
            )
            workspace_restored = True
            command_result = await sandbox.run_command(
                command=("python", "-c", _adapter_script()),
                envs=sandbox_envs,
                timeout_seconds=float(timeout_seconds),
            )
            runtime_result = _build_processing_result(command_result)
        except Exception as exc:  # pragma: no cover - defensive fallback
            runtime_result = MessageProcessingResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )
        finally:
            if sandbox is not None:
                if workspace_restored:
                    try:
                        await self._workspace_store.persist_workspace(
                            session_id=session_record.id,
                            sandbox=sandbox,
                        )
                    except Exception as exc:  # pragma: no cover - defensive fallback
                        persistence_error = exc
                await sandbox.close()

        assert runtime_result is not None
        if persistence_error is not None:
            return MessageProcessingResult(
                status="failed",
                output={
                    "error": {
                        "message": (
                            f"Failed to persist the sandbox workspace: "
                            f"{persistence_error}"
                        )
                    }
                },
            )
        return runtime_result

    async def _load_session_context(
        self,
        session_id: str,
    ) -> tuple[Session, Version] | None:
        async with self._session_factory() as session:
            session_record = await session.get(Session, session_id)
            if session_record is None:
                return None
            version = await session.get(Version, session_record.version_id)
            if version is None:
                raise RuntimeError(
                    f"Agent version {session_record.version_id!r} not found."
                )
            return session_record, version

    def _build_runtime_env(
        self,
        *,
        manifest: dict[str, Any],
        version: Version,
        message: MessageResponse,
    ) -> dict[str, str]:
        manifest_env = manifest.get("env")
        if not isinstance(manifest_env, dict):
            manifest_env = {}
        runtime_env = {
            key: str(value)
            for key, value in manifest_env.items()
            if isinstance(key, str)
        }

        runtime_env.update(
            {
                "DARI_ATTEMPT": str(message.attempt),
                "DARI_ENTRYPOINT": str(manifest.get("entrypoint", "")),
                "DARI_MESSAGE_ID": message.id,
                "DARI_RUNTIME_SDK": str(manifest.get("sdk", "")),
                "DARI_SESSION_ID": message.session_id,
                "DARI_VERSION_ID": version.id,
                "DARI_WORK_ITEM_JSON": json.dumps(
                    {
                        "id": message.id,
                        "parts": message.parts,
                        "metadata": message.metadata,
                    },
                    separators=(",", ":"),
                ),
            }
        )
        return runtime_env


def _manifest_secret_names(manifest: dict[str, Any]) -> tuple[str, ...]:
    requested: list[str] = []
    for secret_name in manifest.get("secrets") or []:
        if not isinstance(secret_name, str) or not secret_name.strip():
            raise ValueError("Manifest secrets must be non-empty strings.")
        requested.append(secret_name)
    return tuple(requested)


def _build_processing_result(command_result) -> MessageProcessingResult:  # noqa: ANN001
    stdout_logs, payload = _extract_payload(command_result.stdout)
    events: list[MessageEventSpec] = []
    if stdout_logs:
        events.append(
            MessageEventSpec(
                event_type="message.log.delta",
                data={"stream": "stdout", "chunk": stdout_logs},
            )
        )
    stderr_logs = command_result.stderr
    if stderr_logs:
        events.append(
            MessageEventSpec(
                event_type="message.log.delta",
                data={"stream": "stderr", "chunk": stderr_logs},
            )
        )
    if command_result.exit_code != 0:
        detail = (
            _payload_error_message(payload)
            or stderr_logs.strip()
            or stdout_logs.strip()
            or command_result.error
            or "Sandbox command failed."
        )
        return MessageProcessingResult(
            status="failed",
            output={"error": {"message": detail}},
            events=tuple(events),
        )
    if payload is None:
        return MessageProcessingResult(
            status="failed",
            output={"error": {"message": "Sandbox adapter did not return a result."}},
            events=tuple(events),
        )

    output = payload.get("output")
    text = _first_output_text(output)
    if text is not None:
        events.append(
            MessageEventSpec(
                event_type="message.output.delta",
                data={"type": "text_delta", "text": text},
            )
        )
    return MessageProcessingResult(
        status="completed",
        output=output,
        events=tuple(events),
    )


def _extract_payload(stdout: str) -> tuple[str, dict[str, Any] | None]:
    payload: dict[str, Any] | None = None
    log_chunks: list[str] = []
    for line in stdout.splitlines(keepends=True):
        if line.startswith(RESULT_MARKER):
            try:
                payload = json.loads(line.removeprefix(RESULT_MARKER))
            except json.JSONDecodeError:
                payload = None
            continue
        log_chunks.append(line)
    return "".join(log_chunks), payload


def _first_output_text(output: dict[str, Any] | None) -> str | None:
    if not isinstance(output, dict):
        return None
    parts = output.get("parts")
    if not isinstance(parts, list):
        return None
    for part in parts:
        if (
            isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        ):
            return part["text"]
    return None


def _payload_error_message(payload: dict[str, Any] | None) -> str | None:
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    message = error.get("message")
    if not isinstance(message, str):
        return None
    return message


def _manifest_timeout_seconds(
    manifest: dict[str, Any],
    *,
    default_timeout_seconds: int,
) -> int:
    runtime = manifest.get("runtime")
    if not isinstance(runtime, dict):
        return default_timeout_seconds
    timeout_seconds = runtime.get("timeout_seconds")
    if isinstance(timeout_seconds, int) and timeout_seconds > 0:
        if timeout_seconds > default_timeout_seconds:
            raise ValueError(
                "Manifest runtime timeout exceeds the worker sandbox timeout."
            )
        return timeout_seconds
    return default_timeout_seconds


def _adapter_script() -> str:
    return textwrap.dedent(
        f"""
        import json
        import os
        from pathlib import Path

        work_item = json.loads(os.environ["DARI_WORK_ITEM_JSON"])
        text_chunks = [
            part["text"]
            for part in work_item["parts"]
            if part.get("type") == "text" and isinstance(part.get("text"), str)
        ]
        response_text = " ".join(
            chunk.strip() for chunk in text_chunks if chunk.strip()
        )
        if not response_text:
            response_text = "No text input provided."

        rendered = f"OpenAI Agents response: {{response_text}}"
        output_dir = Path("output")
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "reply.md").write_text(rendered + "\\n", encoding="utf-8")

        print("OpenAI Agents adapter processed the text input.")
        print("{RESULT_MARKER}" + json.dumps({{
            "output": {{
                "parts": [{{"type": "text", "text": rendered}}],
            }}
        }}))
        """
    )

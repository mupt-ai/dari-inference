"""Sandbox-backed OpenAI Agents execution adapter."""

from __future__ import annotations

from dataclasses import dataclass
import json
import textwrap
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application.messages import (
    MessageEventSpec,
    MessageProcessingResult,
)
from agent_host.contracts import AgentManifest
from agent_host.db import Session, Version
from agent_host.execution.runtime_environment import ExecutionContext

from ...sandboxes import RuntimeSandboxProvider

DEFAULT_TIMEOUT_SECONDS = 1800
RESULT_MARKER = "__DARI_RESULT__"


class OpenAIAgentsAdapter:
    """Execute one message attempt inside one isolated sandbox."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        sandbox_provider: RuntimeSandboxProvider,
        default_timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._sandbox_provider = sandbox_provider
        self._default_timeout_seconds = default_timeout_seconds

    async def __call__(
        self,
        context: ExecutionContext,
    ) -> MessageProcessingResult:
        message = context.message
        loaded = await self._load_session_context(message.session_id)
        if loaded is None:
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": "Session not found."}},
            )
        session_record, version = loaded

        try:
            manifest = AgentManifest.from_stored_object(version.manifest_json)
        except ValueError as exc:
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )
        if manifest.sdk != "openai-agents":
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": "Only openai-agents is supported."}},
            )
        sandbox_envs = self._build_runtime_env(
            manifest=manifest,
            version=version,
            context=context,
        )

        sandbox = None
        runtime_result: MessageProcessingResult | None = None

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
                await sandbox.close()

        assert runtime_result is not None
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
        manifest: AgentManifest,
        version: Version,
        context: ExecutionContext,
    ) -> dict[str, str]:
        runtime_env = dict(manifest.env)
        runtime_env.update(
            {key: str(value) for key, value in context.environment.items()}
        )
        has_runtime_environment = bool(runtime_env)
        message = context.message

        runtime_env.update(
            {
                "DARI_ATTEMPT": str(message.attempt),
                "DARI_ENTRYPOINT": manifest.entrypoint or "",
                "DARI_MESSAGE_ID": message.id,
                "DARI_RUNTIME_SDK": manifest.sdk or "",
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
        if has_runtime_environment:
            runtime_env["DARI_HAS_RUNTIME_ENV"] = "1"
        return runtime_env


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
            payload.error.message
            if payload is not None and payload.error is not None
            else None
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

    output = payload.output.to_dict() if payload.output is not None else None
    text = payload.output.first_text() if payload.output is not None else None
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


def _extract_payload(stdout: str) -> tuple[str, _AdapterPayload | None]:
    payload: _AdapterPayload | None = None
    log_chunks: list[str] = []
    for line in stdout.splitlines(keepends=True):
        if line.startswith(RESULT_MARKER):
            payload = _AdapterPayload.from_json(line.removeprefix(RESULT_MARKER))
            continue
        log_chunks.append(line)
    return "".join(log_chunks), payload


def _manifest_timeout_seconds(
    manifest: AgentManifest,
    *,
    default_timeout_seconds: int,
) -> int:
    timeout_seconds = (
        manifest.runtime.timeout_seconds if manifest.runtime is not None else None
    )
    if timeout_seconds is not None:
        if timeout_seconds > default_timeout_seconds:
            raise ValueError(
                "Manifest runtime timeout exceeds the worker sandbox timeout."
            )
        return timeout_seconds
    return default_timeout_seconds


@dataclass(frozen=True, slots=True)
class _TextOutputPart:
    text: str
    type: Literal["text"] = "text"

    def to_dict(self) -> dict[str, str]:
        return {"type": self.type, "text": self.text}


@dataclass(frozen=True, slots=True)
class _FileOutputPart:
    file_id: str
    type: Literal["file"] = "file"

    def to_dict(self) -> dict[str, str]:
        return {"type": self.type, "file_id": self.file_id}


@dataclass(frozen=True, slots=True)
class _ImageOutputPart:
    file_id: str
    type: Literal["image"] = "image"

    def to_dict(self) -> dict[str, str]:
        return {"type": self.type, "file_id": self.file_id}


_AdapterOutputPart = _TextOutputPart | _FileOutputPart | _ImageOutputPart


@dataclass(frozen=True, slots=True)
class _AdapterOutput:
    parts: tuple[_AdapterOutputPart, ...]

    @classmethod
    def from_object(cls, value: object) -> _AdapterOutput | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Adapter output payload must be an object.")
        raw_parts = value.get("parts")
        if not isinstance(raw_parts, list):
            raise ValueError("Adapter output payload must contain a parts list.")
        return cls(parts=tuple(_parse_output_part(part) for part in raw_parts))

    def to_dict(self) -> dict[str, Any]:
        return {"parts": [part.to_dict() for part in self.parts]}

    def first_text(self) -> str | None:
        for part in self.parts:
            if isinstance(part, _TextOutputPart):
                return part.text
        return None


@dataclass(frozen=True, slots=True)
class _AdapterError:
    message: str

    @classmethod
    def from_object(cls, value: object) -> _AdapterError | None:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Adapter error payload must be an object.")
        message = value.get("message")
        if not isinstance(message, str):
            raise ValueError("Adapter error payload must contain a string message.")
        return cls(message=message)


@dataclass(frozen=True, slots=True)
class _AdapterPayload:
    output: _AdapterOutput | None = None
    error: _AdapterError | None = None

    @classmethod
    def from_json(cls, payload_json: str) -> _AdapterPayload | None:
        try:
            raw_payload = json.loads(payload_json)
        except json.JSONDecodeError:
            return None
        try:
            return cls.from_object(raw_payload)
        except ValueError:
            return None

    @classmethod
    def from_object(cls, value: object) -> _AdapterPayload:
        if not isinstance(value, dict):
            raise ValueError("Adapter payload must be an object.")
        return cls(
            output=_AdapterOutput.from_object(value.get("output")),
            error=_AdapterError.from_object(value.get("error")),
        )


def _parse_output_part(value: object) -> _AdapterOutputPart:
    if not isinstance(value, dict):
        raise ValueError("Adapter output parts must be objects.")
    part_type = value.get("type")
    if part_type == "text":
        text = value.get("text")
        if not isinstance(text, str):
            raise ValueError("Text output parts must contain a string text field.")
        return _TextOutputPart(text=text)
    if part_type in {"file", "image"}:
        file_id = value.get("file_id")
        if not isinstance(file_id, str):
            raise ValueError(
                f"{part_type.capitalize()} output parts must contain a string file_id."
            )
        if part_type == "file":
            return _FileOutputPart(file_id=file_id)
        return _ImageOutputPart(file_id=file_id)
    raise ValueError("Adapter output parts must declare a supported type.")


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

        if os.environ.get("DARI_HAS_RUNTIME_ENV") == "1":
            print("OpenAI Agents adapter processed the text input with runtime environment.")
        else:
            print("OpenAI Agents adapter processed the text input.")
        print("{RESULT_MARKER}" + json.dumps({{
            "output": {{
                "parts": [{{"type": "text", "text": rendered}}],
            }}
        }}))
        """
    )

"""Shared fakes and builders for session-execution service tests."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from agent_host.application.messages import MessageEventSpec
from agent_host.contracts import AgentManifest
from agent_host.db import File


def manifest_with_custom_tools() -> AgentManifest:
    return AgentManifest.from_mapping(
        {
            "name": "support-agent",
            "harness": "flue",
            "instructions": {"system": "prompts/system.md"},
            "llm": {"model": "openai/gpt-5.5"},
            "built_in_tools": [],
            "custom_tools": [
                {
                    "name": "main_tool",
                    "source_name": "main_tool",
                    "source_path": "tools/main_tool",
                    "description": "Run in the sandbox.",
                    "input_schema_json": {"type": "object"},
                    "runtime": "typescript",
                    "handler": "tools/main_tool/tool.ts:handler",
                    "execution_mode": "main",
                },
                {
                    "name": "external_tool",
                    "source_name": "external_tool",
                    "source_path": "tools/external_tool",
                    "description": "Run outside the sandbox.",
                    "input_schema_json": {"type": "object"},
                    "execution_mode": "external",
                },
            ],
            "skills": [
                {
                    "name": "review",
                    "source_path": "skills/review",
                    "skill_file": "skills/review/SKILL.md",
                    "description": "Review code changes.",
                }
            ],
        }
    )


class FakeSessionContext:
    def __init__(self, session: object) -> None:
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeSessionFactory:
    def __init__(self, session: object) -> None:
        self.session = session

    def __call__(self) -> FakeSessionContext:
        return FakeSessionContext(self.session)


class FakeMessageService:
    def __init__(self) -> None:
        self.next_message = None
        self.append_calls: list[dict[str, object]] = []
        self.complete_calls: list[dict[str, object]] = []
        self.complete_response = SimpleNamespace(id="msg_123")

    async def start_next_queued_message(self, session, *, session_id: str):
        del session, session_id
        return self.next_message

    async def append_processing_events(
        self,
        session,
        *,
        session_id: str,
        message_id: str,
        events: tuple[MessageEventSpec, ...],
        commit: bool,
    ) -> None:
        del session
        self.append_calls.append(
            {
                "session_id": session_id,
                "message_id": message_id,
                "events": events,
                "commit": commit,
            }
        )

    async def complete_processed_message(
        self,
        session,
        *,
        session_id: str,
        message_id: str,
        result,
    ):
        del session
        self.complete_calls.append(
            {
                "session_id": session_id,
                "message_id": message_id,
                "result": result,
            }
        )
        return self.complete_response


class ScalarResult:
    def __init__(self, value: object) -> None:
        self.value = value

    def scalar_one_or_none(self) -> object:
        return self.value


class FakeDbSession:
    def __init__(self, records: dict[tuple[object, str], object | None]) -> None:
        self.records = records
        self.added: list[object] = []
        self.commits = 0
        self.flushes = 0
        self.execute_result: object | None = None

    async def get(self, model, key: str, **kwargs):
        del kwargs
        return self.records.get((model, key))

    async def execute(self, statement):
        del statement
        return ScalarResult(self.execute_result)

    def add(self, record: object) -> None:
        self.added.append(record)

    async def flush(self) -> None:
        self.flushes += 1

    async def commit(self) -> None:
        self.commits += 1


def file_record(
    *,
    file_id: str = "file_123",
    filename: str = "Screen Shot 2026.png",
    content_type: str | None = "image/png",
    bucket: str | None = "uploads",
    storage_key: str = "files/file_123",
) -> File:
    return File(
        id=file_id,
        filename=filename,
        size_bytes=123,
        content_type=content_type,
        bucket=bucket,
        storage_key=storage_key,
        created_by_principal_id="org_123",
        created_at=datetime.now(tz=UTC),
    )


def plain_manifest_json() -> dict[str, object]:
    return {
        "name": "support-agent",
        "harness": "flue",
        "instructions": {"system": "prompts/system.md"},
        "llm": {"model": "openai/gpt-5.5"},
        "built_in_tools": [],
        "custom_tools": [],
    }

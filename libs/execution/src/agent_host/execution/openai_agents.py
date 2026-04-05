"""Minimal OpenAI Agents execution adapter for the first text-only slice."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application.message_queue import (
    MessageProcessingResult,
    QueuedMessageWorkItem,
)
from agent_host.db import Session, Version


class OpenAIAgentsAdapter:
    """Execute queued messages for sessions pinned to OpenAI Agents versions."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def __call__(
        self,
        work_item: QueuedMessageWorkItem,
    ) -> MessageProcessingResult:
        async with self._session_factory() as session:
            session_record = await session.get(Session, work_item.session_id)
            if session_record is None:
                return MessageProcessingResult(
                    status="failed",
                    output={"error": {"message": "Session not found."}},
                )
            version = await session.get(Version, session_record.version_id)
            if version is None:
                return MessageProcessingResult(
                    status="failed",
                    output={"error": {"message": "Agent version not found."}},
                )

        manifest = version.manifest_json
        if manifest.get("sdk") != "openai-agents":
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": "Only openai-agents is supported."}},
            )

        text_chunks = [
            part["text"]
            for part in work_item.parts
            if part.get("type") == "text" and isinstance(part.get("text"), str)
        ]
        response_text = " ".join(
            chunk.strip() for chunk in text_chunks if chunk.strip()
        )
        if not response_text:
            response_text = "No text input provided."

        return MessageProcessingResult(
            status="completed",
            output={
                "parts": [
                    {
                        "type": "text",
                        "text": f"OpenAI Agents response: {response_text}",
                    }
                ]
            },
        )

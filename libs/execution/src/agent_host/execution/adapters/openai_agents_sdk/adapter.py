"""Minimal OpenAI Agents SDK adapter for the first text-only slice."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application.messages import MessageEventSpec, MessageProcessingResult
from agent_host.execution.runtime_environment import ExecutionContext


class OpenAIAgentsAdapter:
    """Execute queued messages for sessions pinned to OpenAI Agents versions."""

    def __init__(self, _session_factory: async_sessionmaker[AsyncSession]) -> None:
        pass

    async def __call__(
        self,
        context: ExecutionContext,
    ) -> MessageProcessingResult:
        text_chunks = [
            part["text"]
            for part in context.message.parts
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
            events=(
                MessageEventSpec(
                    event_type="message.log.delta",
                    data={
                        "stream": "stdout",
                        "chunk": (
                            "OpenAI Agents adapter processed the text input.\n"
                            if not context.environment
                            else (
                                "OpenAI Agents adapter processed the text input "
                                "with runtime environment.\n"
                            )
                        ),
                    },
                ),
                MessageEventSpec(
                    event_type="message.output.delta",
                    data={
                        "type": "text_delta",
                        "text": f"OpenAI Agents response: {response_text}",
                    },
                ),
            ),
        )

"""Message processor selection for version-pinned session execution."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.application.messages import MessageProcessingResult
from agent_host.contracts import MessageResponse
from agent_host.db import Session, Version

from .adapters.openai_agents_sdk import OpenAIAgentsAdapter
from .runtime_environment import ExecutionContext, SessionRuntimeEnvironmentResolver

MessageProcessor = Callable[[ExecutionContext], Awaitable[MessageProcessingResult]]
MessageProcessorFactory = Callable[[async_sessionmaker[AsyncSession]], MessageProcessor]


class VersionedMessageProcessor:
    """Resolve the correct runtime adapter from the session's pinned version."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        adapter_factories: Mapping[str, MessageProcessorFactory] | None = None,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._adapter_factories = dict(
            adapter_factories or {"openai-agents": OpenAIAgentsAdapter}
        )
        self._processors: dict[str, MessageProcessor] = {}
        self._runtime_environment_resolver = runtime_environment_resolver

    async def __call__(self, message: MessageResponse) -> MessageProcessingResult:
        sdk = await self._resolve_sdk(message.session_id)
        if sdk is None:
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": "Agent version sdk is missing."}},
            )

        try:
            environment = await self._build_runtime_environment(message.session_id)
        except Exception as exc:
            return MessageProcessingResult(
                status="failed",
                output={"error": {"message": str(exc)}},
            )

        processor = self._processor_for_sdk(sdk)
        if processor is None:
            return MessageProcessingResult(
                status="failed",
                output={
                    "error": {
                        "message": f"No sync processor is configured for sdk {sdk!r}."
                    }
                },
            )

        return await processor(
            ExecutionContext(message=message, environment=environment)
        )

    async def _resolve_sdk(self, session_id: str) -> str | None:
        async with self._session_factory() as session:
            session_record = await session.get(Session, session_id)
            if session_record is None:
                return None
            version = await session.get(Version, session_record.version_id)
            if version is None:
                return None

        sdk = version.manifest_json.get("sdk")
        if not isinstance(sdk, str) or not sdk.strip():
            return None
        return sdk

    def _processor_for_sdk(self, sdk: str) -> MessageProcessor | None:
        processor = self._processors.get(sdk)
        if processor is not None:
            return processor

        factory = self._adapter_factories.get(sdk)
        if factory is None:
            return None

        processor = factory(self._session_factory)
        self._processors[sdk] = processor
        return processor

    async def _build_runtime_environment(self, session_id: str) -> dict[str, str]:
        if self._runtime_environment_resolver is None:
            return {}
        return await self._runtime_environment_resolver.build_for_session(session_id)

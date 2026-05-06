"""Application services for session resources."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    AgentResponseBody,
    AgentSessionDetailResponseBody,
    AgentSessionSummaryResponseBody,
    AgentSessionsResponseBody,
    SessionEventResponseBody,
    SessionResponseBody,
    SessionTranscriptTurnBody,
)
from agent_host.db import (
    Agent,
    Message,
    Session,
    SessionEvent,
    StorageBinding,
    Version,
    lookup_agent_for_principal,
    lookup_session_for_principal,
    lookup_storage_binding_for_principal,
)
from agent_host.domain import (
    MessageStatus,
    SessionStatus,
    StorageBindingProvider,
    generate_prefixed_id,
)

from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    SessionAccessError,
    SessionNotFoundError,
    StorageBindingAccessError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
)
from .storage_bindings import validate_storage_binding_service_account_key_credential


class _OrganizationCredentialResolver(Protocol):
    async def resolve_one(
        self,
        organization_id: str,
        name: str,
        *,
        touch_last_used: bool = True,
    ): ...


class SessionService:
    """Create and fetch durable session records."""

    def __init__(
        self,
        *,
        credential_resolver: _OrganizationCredentialResolver,
    ) -> None:
        self._credential_resolver = credential_resolver

    async def create_session(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
        user_id: str | None = None,
        storage_binding_id: str | None = None,
    ) -> SessionResponseBody:
        """Create a session pinned to the agent version active right now."""
        agent = await self.require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        if agent.active_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")

        storage_binding = await self._require_accessible_storage_binding(
            session,
            storage_binding_id=storage_binding_id,
            principal_id=principal_id,
        )

        created_at = datetime.now(tz=UTC)
        created = Session(
            id=generate_prefixed_id("sess"),
            organization_id=principal_id,
            agent_id=agent.id,
            version_id=agent.active_version_id,
            storage_binding_id=(
                None if storage_binding is None else storage_binding.id
            ),
            created_by_user_id=user_id,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
            created_at=created_at,
        )
        session.add(created)
        await session.commit()

        return self._build_response(created)

    async def list_agent_sessions(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
    ) -> AgentSessionsResponseBody:
        """Return session summaries for one accessible agent."""
        agent = await self.require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        message_counts = (
            select(
                Message.session_id,
                func.count(Message.id).label("message_count"),
            )
            .group_by(Message.session_id)
            .subquery()
        )
        result = await session.execute(
            select(
                Session,
                func.coalesce(message_counts.c.message_count, 0).label("message_count"),
            )
            .outerjoin(message_counts, message_counts.c.session_id == Session.id)
            .where(
                Session.organization_id == principal_id,
                Session.agent_id == agent.id,
            )
            .order_by(Session.created_at.desc(), Session.id.desc())
        )

        return AgentSessionsResponseBody(
            agent=self._build_agent_response(agent),
            sessions=[
                AgentSessionSummaryResponseBody(
                    id=record.id,
                    message_count=int(message_count),
                )
                for record, message_count in result.all()
            ],
        )

    async def get_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
    ) -> SessionResponseBody:
        """Return the canonical session record visible to the caller."""
        record = await self.require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
        )
        return self._build_response(record)

    async def get_agent_session_detail(
        self,
        session: AsyncSession,
        agent_id: str,
        session_id: str,
        *,
        principal_id: str,
    ) -> AgentSessionDetailResponseBody:
        """Return a dashboard-friendly full conversation view for one session."""
        agent = await self.require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        record = await self.require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
        )
        if record.agent_id != agent.id:
            raise SessionNotFoundError(
                f"Unknown session {session_id!r} for agent {agent_id!r}."
            )

        version = await session.get(Version, record.version_id)
        system_prompt = None
        if version is not None and isinstance(version.runtime_metadata_json, dict):
            agent_host = version.runtime_metadata_json.get("agent_host")
            if isinstance(agent_host, dict):
                managed_resources = agent_host.get("managed_resources")
                if isinstance(managed_resources, dict) and isinstance(
                    managed_resources.get("system_prompt"), str
                ):
                    system_prompt = managed_resources["system_prompt"]

        result = await session.execute(
            select(SessionEvent)
            .where(SessionEvent.session_id == record.id)
            .order_by(SessionEvent.sequence_number.asc())
        )
        events = list(result.scalars())
        event_bodies = [_build_session_event_response(event) for event in events]

        return AgentSessionDetailResponseBody(
            agent=self._build_agent_response(agent),
            session=self._build_response(record),
            system_prompt=system_prompt,
            transcript=_build_session_transcript(event_bodies),
            events=event_bodies,
        )

    @staticmethod
    async def require_accessible_agent(
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
    ) -> Agent:
        lookup = await lookup_agent_for_principal(
            session,
            agent_id=agent_id,
            principal_id=principal_id,
        )
        if lookup.record is not None:
            return lookup.record
        if not lookup.exists:
            raise AgentNotFoundError(f"Unknown agent {agent_id!r}.")
        raise AgentAccessError(
            f"Organization {principal_id!r} cannot access agent {agent_id!r}."
        )

    async def _require_accessible_storage_binding(
        self,
        session: AsyncSession,
        *,
        storage_binding_id: str | None,
        principal_id: str,
    ) -> StorageBinding | None:
        if storage_binding_id is None:
            return None

        lookup = await lookup_storage_binding_for_principal(
            session,
            storage_binding_id=storage_binding_id,
            principal_id=principal_id,
        )
        if lookup.record is not None:
            binding = lookup.record
            if binding.deleted_at is not None:
                raise StorageBindingNotFoundError(
                    f"Unknown storage binding {storage_binding_id!r}."
                )
            if binding.provider != StorageBindingProvider.GCS:
                raise StorageBindingValidationError(
                    f"Storage binding provider {binding.provider.value!r} is not supported yet."
                )
            await validate_storage_binding_service_account_key_credential(
                credential_resolver=self._credential_resolver,
                organization_id=binding.organization_id,
                credential_name=binding.service_account_key_credential_name,
            )
            return binding
        if not lookup.exists:
            raise StorageBindingNotFoundError(
                f"Unknown storage binding {storage_binding_id!r}."
            )
        raise StorageBindingAccessError(
            f"Organization {principal_id!r} cannot access storage binding {storage_binding_id!r}."
        )

    async def require_accessible_session(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
    ) -> Session:
        lookup = await lookup_session_for_principal(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
        if lookup.record is not None:
            return lookup.record
        if not lookup.exists:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        raise SessionAccessError(
            f"Organization {principal_id!r} cannot access session {session_id!r}."
        )

    @staticmethod
    def _build_response(record: Session) -> SessionResponseBody:
        created_at = record.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)

        last_message_status = None
        if record.last_message_status is not None:
            last_message_status = MessageStatus(record.last_message_status)

        return SessionResponseBody(
            id=record.id,
            agent_id=record.agent_id,
            version_id=record.version_id,
            storage_binding_id=record.storage_binding_id,
            status=SessionStatus(record.status),
            last_message_id=record.last_message_id,
            last_message_status=last_message_status,
            created_at=created_at,
        )

    @staticmethod
    def _build_agent_response(record: Agent) -> AgentResponseBody:
        created_at = record.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)

        deleted_at = record.deleted_at
        if deleted_at is not None and deleted_at.tzinfo is None:
            deleted_at = deleted_at.replace(tzinfo=UTC)

        return AgentResponseBody(
            id=record.id,
            name=record.name,
            active_version_id=record.active_version_id,
            created_at=created_at,
            deleted_at=deleted_at,
        )


def _build_session_event_response(event: SessionEvent) -> SessionEventResponseBody:
    created_at = event.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)
    return SessionEventResponseBody(
        id=f"{event.session_id}:{event.sequence_number}",
        session_id=event.session_id,
        message_id=event.message_id,
        type=event.event_type,
        data=event.data,
        created_at=created_at,
    )


def _build_session_transcript(
    events: list[SessionEventResponseBody],
) -> list[SessionTranscriptTurnBody]:
    transcript: list[SessionTranscriptTurnBody] = []
    turns_by_message_id: dict[str, SessionTranscriptTurnBody] = {}
    pending_tool_results: dict[str, dict[str, Any]] = {}

    for event in events:
        if event.type == "user.message":
            content = event.data.get("content")
            turn = SessionTranscriptTurnBody(
                id=event.id,
                message_id=event.message_id or event.id,
                user_created_at=event.created_at,
                user_content=content if isinstance(content, list) else [],
            )
            transcript.append(turn)
            turns_by_message_id[turn.message_id] = turn
            continue

        if event.message_id is None:
            continue

        turn = _turn_for_event(transcript, turns_by_message_id, event)

        if event.type == "message.status":
            status = _string_value(event.data.get("status"))
            if status in {
                "queued",
                "running",
                "waiting_for_tool",
                "completed",
                "failed",
            }:
                turn.assistant_status = status
            continue

        if event.type == "message.completed":
            if turn.assistant_content or turn.error_message is not None:
                turn.assistant_status = "completed"
                turn.assistant_created_at = event.created_at
            continue

        if event.type == "pi.message_end":
            message = _record(event.data.get("message"))
            content = message.get("content") if message else None
            error_message = (
                _string_value(message.get("errorMessage")) if message else None
            )
            role = _string_value(message.get("role")) if message else None
            if role == "assistant" and isinstance(content, list):
                _append_assistant_content(
                    turn,
                    content,
                    pending_tool_results=pending_tool_results,
                )
            elif role == "toolResult" and message is not None:
                result_part = _pi_tool_result_message_part(message)
                tool_call_id = _string_value(result_part.get("tool_call_id"))
                if not _attach_tool_result(turn, result_part):
                    if tool_call_id is None:
                        turn.assistant_content.append(result_part)
                    else:
                        pending_tool_results[tool_call_id] = result_part
            if error_message:
                turn.error_message = error_message
                turn.assistant_status = "failed"
            elif role == "assistant":
                turn.assistant_status = "completed"
            turn.assistant_created_at = event.created_at
            continue

        if event.type == "pi.agent_end":
            # ``pi.agent_end`` carries the full final message list. Real Pi runs
            # also emit incremental ``pi.message_end`` / ``pi.tool_execution_end``
            # events earlier in the same turn; those are what drive the transcript
            # and tool-result UI. Treat agent_end as a fallback for minimal/fake
            # steppable runtimes that only emit the final aggregate event.
            if not turn.assistant_content and turn.error_message is None:
                messages = event.data.get("messages")
                if isinstance(messages, list):
                    for message in messages:
                        if not isinstance(message, dict):
                            continue
                        role = _string_value(message.get("role"))
                        content = message.get("content")
                        if role == "assistant" and isinstance(content, list):
                            _append_assistant_content(
                                turn,
                                content,
                                pending_tool_results=pending_tool_results,
                            )
                        elif role == "toolResult":
                            result_part = _pi_tool_result_message_part(message)
                            tool_call_id = _string_value(
                                result_part.get("tool_call_id")
                            )
                            if not _attach_tool_result(turn, result_part):
                                if tool_call_id is None:
                                    turn.assistant_content.append(result_part)
                                else:
                                    pending_tool_results[tool_call_id] = result_part
            if turn.error_message is None and turn.assistant_status != "failed":
                turn.assistant_status = "completed"
                turn.assistant_created_at = event.created_at
            continue

        if event.type == "pi.tool_execution_end":
            result_part = _pi_tool_result_event_part(event)
            tool_call_id = _string_value(result_part.get("tool_call_id"))
            if not _attach_tool_result(turn, result_part):
                if tool_call_id is None:
                    turn.assistant_content.append(result_part)
                else:
                    pending_tool_results[tool_call_id] = result_part
            turn.assistant_created_at = event.created_at
            if bool(event.data.get("is_error")):
                turn.assistant_status = "failed"
            continue

        if event.type == "message.failed":
            turn.assistant_status = "failed"
            turn.assistant_created_at = event.created_at
            error = _record(event.data.get("error"))
            turn.error_message = (
                _string_value(error.get("message")) if error else None
            ) or _string_value(event.data.get("message"))

    return transcript


def _turn_for_event(
    transcript: list[SessionTranscriptTurnBody],
    turns_by_message_id: dict[str, SessionTranscriptTurnBody],
    event: SessionEventResponseBody,
) -> SessionTranscriptTurnBody:
    # Match by message_id so a queued follow-up user.message can't capture
    # the previous turn's tail events. Synthesize a turn only if we see
    # assistant events for a message_id with no preceding user.message.
    message_id = event.message_id
    if message_id is not None:
        existing = turns_by_message_id.get(message_id)
        if existing is not None:
            return existing
    created = SessionTranscriptTurnBody(
        id=event.id,
        message_id=message_id or event.id,
        user_created_at=event.created_at,
        user_content=[],
    )
    transcript.append(created)
    if message_id is not None:
        turns_by_message_id[message_id] = created
    return created


def _append_assistant_content(
    turn: SessionTranscriptTurnBody,
    content: list[Any],
    *,
    pending_tool_results: dict[str, dict[str, Any]],
) -> None:
    for part in content:
        record = _record(part)
        if record is not None and record.get("type") in {"toolCall", "tool_call"}:
            tool_call_id = _tool_call_part_id(record)
            if tool_call_id is not None:
                pending = pending_tool_results.pop(tool_call_id, None)
                if pending is not None:
                    _merge_tool_result_into_call(record, pending)
        turn.assistant_content.append(part)


def _attach_tool_result(
    turn: SessionTranscriptTurnBody,
    result_part: dict[str, Any],
) -> bool:
    tool_call_id = _string_value(result_part.get("tool_call_id"))
    if tool_call_id is None:
        return False
    for part in reversed(turn.assistant_content):
        record = _record(part)
        if record is None or record.get("type") not in {"toolCall", "tool_call"}:
            continue
        if _tool_call_part_id(record) != tool_call_id:
            continue
        _merge_tool_result_into_call(record, result_part)
        return True
    return False


def _merge_tool_result_into_call(
    tool_call: dict[str, Any],
    result_part: dict[str, Any],
) -> None:
    tool_call["result"] = result_part.get("content", [])
    tool_call["result_details"] = result_part.get("details")
    tool_call["is_error"] = result_part.get("is_error", False)
    tool_call["status"] = "failed" if result_part.get("is_error") else "completed"


def _tool_call_part_id(part: dict[str, Any]) -> str | None:
    return _string_value(part.get("id")) or _string_value(part.get("tool_call_id"))


def _pi_tool_result_event_part(event: SessionEventResponseBody) -> dict[str, Any]:
    result = event.data.get("result")
    result_record = _record(result)
    return _build_tool_result_part(
        tool_name=_string_value(event.data.get("toolName")) or "tool",
        tool_call_id=_string_value(event.data.get("toolCallId")),
        result=result,
        is_error=bool(event.data.get("isError")),
        details=result_record.get("details") if result_record else None,
    )


def _pi_tool_result_message_part(message: dict[str, Any]) -> dict[str, Any]:
    return _build_tool_result_part(
        tool_name=_string_value(message.get("toolName")) or "tool",
        tool_call_id=_string_value(message.get("toolCallId")),
        result=message,
        is_error=bool(message.get("isError")),
        details=message.get("details"),
    )


def _build_tool_result_part(
    *,
    tool_name: str,
    tool_call_id: str | None,
    result: Any,
    is_error: bool,
    details: Any,
) -> dict[str, Any]:
    result_record = _record(result)
    return {
        "type": "toolResult",
        "tool_name": tool_name,
        "tool_call_id": tool_call_id,
        "content": (
            result_record.get("content")
            if result_record and isinstance(result_record.get("content"), list)
            else [result]
            if result is not None
            else []
        ),
        "is_error": is_error,
        "details": details,
    }


def _record(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _string_value(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None

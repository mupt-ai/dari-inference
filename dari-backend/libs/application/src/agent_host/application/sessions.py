"""Application services for session resources."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import (
    AgentManifest,
    AgentResponseBody,
    AgentSessionDetailResponseBody,
    SessionCostSummaryBody,
    AgentSessionSummaryResponseBody,
    AgentSessionsResponseBody,
    SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
    SessionResponseBody,
    SessionTimelineBody,
    SessionTranscriptResponseBody,
    read_model_backend,
    TimelineAssistantMessageItemBody,
    TimelineToolCallItemBody,
    TimelineUserMessageItemBody,
)
from agent_host.contracts.session_metadata import validate_session_metadata
from agent_host.db import (
    Agent,
    Message,
    Session,
    SessionEvent,
    SessionSecret,
    StorageBinding,
    Version,
    lookup_agent_for_principal,
    lookup_session_for_principal,
    lookup_storage_binding_by_name_for_principal,
    lookup_storage_binding_for_principal,
)
from agent_host.domain import (
    MessageStatus,
    SessionStatus,
    StorageBindingProvider,
    generate_prefixed_id,
    normalize_storage_binding_name,
)
from agent_host.observability import capture_async as capture_event

from agent_host.contracts.helpers.datetimes import normalize_utc
from .cost_events import CostEventService
from .credentials import CredentialCipher, normalize_environment_variable_name
from .errors import (
    AgentAccessError,
    AgentNotFoundError,
    SessionAccessError,
    SessionNotFoundError,
    StorageBindingAccessError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
    UserInputError,
    VersionNotFoundError,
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
        credential_cipher: CredentialCipher,
    ) -> None:
        self._credential_resolver = credential_resolver
        self._credential_cipher = credential_cipher
        self._cost_event_service = CostEventService()

    async def create_session(
        self,
        session: AsyncSession,
        agent_id: str,
        *,
        principal_id: str,
        user_id: str | None = None,
        name: str | None = None,
        storage_binding_id: str | None = None,
        version_id: str | None = None,
        runtime_secrets: Mapping[str, str] | None = None,
        llm_id: str | None = None,
        llm_api_key: str | None = None,
        internet_access: bool | None = None,
        metadata: Mapping[str, str] | None = None,
    ) -> SessionResponseBody:
        """Create a session pinned to the requested or active agent version."""
        agent = await self.require_accessible_agent(
            session,
            agent_id,
            principal_id=principal_id,
        )
        selected_version_id = (
            version_id if version_id is not None else agent.active_version_id
        )
        if selected_version_id is None:
            raise RuntimeError(f"Agent {agent.id!r} does not have an active version.")
        selected_version = await session.get(Version, selected_version_id)
        if selected_version is None or selected_version.agent_id != agent.id:
            if version_id is not None:
                raise VersionNotFoundError(f"Unknown version {version_id!r}.")
            raise RuntimeError(
                f"Agent {agent.id!r} active version {agent.active_version_id!r} was not found."
            )
        effective_llm_id = _resolve_session_llm_id(
            selected_version.manifest_json,
            llm_id,
            llm_api_key=llm_api_key,
            runtime_metadata=selected_version.runtime_metadata_json,
        )
        effective_internet_access = (
            internet_access
            if internet_access is not None
            else _manifest_internet_access(selected_version.manifest_json)
        )

        storage_binding = await self._resolve_session_storage_binding(
            session,
            agent=agent,
            explicit_storage_binding_id=storage_binding_id,
            principal_id=principal_id,
        )
        try:
            metadata_json = validate_session_metadata(
                None if metadata is None else dict(metadata)
            )
        except ValueError as exc:
            raise UserInputError(str(exc)) from exc

        created_at = datetime.now(tz=UTC)
        created = Session(
            id=generate_prefixed_id("sess"),
            organization_id=principal_id,
            name=name,
            agent_id=agent.id,
            version_id=selected_version.id,
            storage_binding_id=(
                None if storage_binding is None else storage_binding.id
            ),
            llm_id=effective_llm_id,
            metadata_json=metadata_json,
            internet_access=effective_internet_access,
            created_by_user_id=user_id,
            status=SessionStatus.IDLE.value,
            last_message_id=None,
            last_message_status=None,
            created_at=created_at,
        )
        session.add(created)
        for name, value in await self._encrypt_runtime_secrets(
            runtime_secrets,
            llm_api_key=llm_api_key,
        ):
            session.add(
                SessionSecret(
                    id=generate_prefixed_id("ssec"),
                    session_id=created.id,
                    name=name,
                    ciphertext=value,
                    kms_key_name=self._credential_cipher.key_name,
                    created_at=created_at,
                )
            )
        await session.commit()
        await capture_event(
            "session.created",
            distinct_id=user_id or principal_id,
            organization_id=principal_id,
            properties={
                "session_id": created.id,
                "agent_id": created.agent_id,
                "version_id": created.version_id,
                "storage_binding_id": created.storage_binding_id,
                "llm_id": created.llm_id,
                "internet_access": created.internet_access,
                "metadata_keys": sorted(metadata_json),
            },
        )

        return self._build_response(created)

    async def _encrypt_runtime_secrets(
        self,
        runtime_secrets: Mapping[str, str] | None,
        *,
        llm_api_key: str | None = None,
    ) -> list[tuple[str, str]]:
        """Validate and encrypt per-session runtime secrets."""
        if not runtime_secrets and llm_api_key is None:
            return []

        encrypted: list[tuple[str, str]] = []
        seen: set[str] = set()
        for raw_name, value in (runtime_secrets or {}).items():
            try:
                name = normalize_environment_variable_name(raw_name)
            except ValueError as exc:
                raise UserInputError(str(exc)) from exc
            if name == SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME:
                raise UserInputError(f"Session secret name {name!r} is reserved.")
            if name in seen:
                raise UserInputError(f"Duplicate session secret name {name!r}.")
            if not isinstance(value, str) or value == "":
                raise UserInputError("Session secret values must be non-empty strings.")
            encrypted.append((name, await self._credential_cipher.encrypt(value)))
            seen.add(name)
        if llm_api_key is not None:
            if not isinstance(llm_api_key, str) or llm_api_key == "":
                raise UserInputError("Session LLM API key must be a non-empty string.")
            encrypted.append(
                (
                    SESSION_LLM_API_KEY_OVERRIDE_SECRET_NAME,
                    await self._credential_cipher.encrypt(llm_api_key),
                )
            )
        return encrypted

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
        message_stats = (
            select(
                Message.session_id,
                func.count(Message.id).label("message_count"),
                func.max(Message.created_at).label("last_message_created_at"),
            )
            .group_by(Message.session_id)
            .subquery()
        )
        result = await session.execute(
            select(
                Session,
                func.coalesce(message_stats.c.message_count, 0).label("message_count"),
                message_stats.c.last_message_created_at,
            )
            .outerjoin(message_stats, message_stats.c.session_id == Session.id)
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
                    name=record.name,
                    message_count=int(message_count),
                    created_at=_require_utc(record.created_at),
                    last_message_created_at=normalize_utc(last_message_created_at),
                )
                for record, message_count, last_message_created_at in result.all()
            ],
        )

    async def list_sessions(
        self,
        session: AsyncSession,
        *,
        principal_id: str,
        metadata_filters: Mapping[str, str] | None = None,
    ) -> list[SessionResponseBody]:
        """Return sessions visible to the caller, optionally filtered by metadata."""
        filters = validate_session_metadata(
            None if metadata_filters is None else dict(metadata_filters)
        )
        statement = select(Session).where(Session.organization_id == principal_id)
        for key, value in filters.items():
            statement = statement.where(Session.metadata_json[key].as_string() == value)
        result = await session.execute(
            statement.order_by(Session.created_at.desc(), Session.id.desc())
        )
        return [self._build_response(record) for record in result.scalars()]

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

    async def get_session_transcript(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        principal_id: str,
    ) -> SessionTranscriptResponseBody:
        """Return a public API-friendly transcript for one session."""
        record = await self.require_accessible_session(
            session,
            session_id,
            principal_id=principal_id,
        )
        agent = await session.get(Agent, record.agent_id)
        if agent is None:
            raise AgentNotFoundError(f"Unknown agent {record.agent_id!r}.")
        return SessionTranscriptResponseBody(
            agent=self._build_agent_response(agent),
            session=self._build_response(record),
            timeline=await self._load_session_timeline(session, session_id=record.id),
        )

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

        return await self._build_session_detail(session, agent=agent, record=record)

    async def _build_session_detail(
        self,
        session: AsyncSession,
        *,
        agent: Agent,
        record: Session,
    ) -> AgentSessionDetailResponseBody:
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

        return AgentSessionDetailResponseBody(
            agent=self._build_agent_response(agent),
            session=self._build_response(record),
            cost_summary=await self._build_session_cost_summary(
                session,
                session_id=record.id,
                principal_id=record.organization_id,
            ),
            system_prompt=system_prompt,
            timeline=await self._load_session_timeline(session, session_id=record.id),
        )

    @staticmethod
    async def _load_session_timeline(
        session: AsyncSession,
        *,
        session_id: str,
    ) -> SessionTimelineBody:
        result = await session.execute(
            select(SessionEvent)
            .where(SessionEvent.session_id == session_id)
            .order_by(SessionEvent.sequence_number.asc())
        )
        return _build_session_timeline(list(result.scalars()))

    async def _build_session_cost_summary(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        principal_id: str,
    ) -> SessionCostSummaryBody:
        summary = await self._cost_event_service.get_session_cost_summary(
            session,
            session_id=session_id,
            principal_id=principal_id,
        )
        return SessionCostSummaryBody(
            token_cost_usd=summary.llm.total_cost_usd,
            sandbox_cost_usd=summary.sandbox.total_cost_usd,
            total_cost_usd=summary.total_cost_usd,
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

    async def _resolve_session_storage_binding(
        self,
        session: AsyncSession,
        *,
        agent: Agent,
        explicit_storage_binding_id: str | None,
        principal_id: str,
    ) -> StorageBinding | None:
        if explicit_storage_binding_id is not None:
            return await self._require_accessible_storage_binding(
                session,
                storage_binding_id=explicit_storage_binding_id,
                principal_id=principal_id,
            )
        version = await session.get(Version, agent.active_version_id)
        if version is None:
            raise RuntimeError(
                f"Agent {agent.id!r} active version {agent.active_version_id!r} is missing."
            )
        manifest = AgentManifest.from_stored_object(version.manifest_json)
        if manifest.sandbox is None or manifest.sandbox.storage_binding is None:
            return None
        return await self._require_accessible_storage_binding_by_name(
            session,
            storage_binding_name=manifest.sandbox.storage_binding,
            principal_id=principal_id,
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

    async def _require_accessible_storage_binding_by_name(
        self,
        session: AsyncSession,
        *,
        storage_binding_name: str,
        principal_id: str,
    ) -> StorageBinding:
        normalized_name = normalize_storage_binding_name(
            storage_binding_name,
            label="sandbox.storage_binding",
        )
        lookup = await lookup_storage_binding_by_name_for_principal(
            session,
            organization_id=principal_id,
            name=normalized_name,
            principal_id=principal_id,
        )
        if lookup.record is not None:
            binding = lookup.record
            if binding.deleted_at is not None:
                raise StorageBindingNotFoundError(
                    f"Unknown storage binding named {normalized_name!r}."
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
                f"Unknown storage binding named {normalized_name!r}."
            )
        raise StorageBindingAccessError(
            f"Organization {principal_id!r} cannot access storage binding named {normalized_name!r}."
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
        created_at = normalize_utc(record.created_at)
        if created_at is None:
            raise RuntimeError(f"Session {record.id!r} is missing created_at.")

        last_message_status = None
        if record.last_message_status is not None:
            last_message_status = MessageStatus(record.last_message_status)

        return SessionResponseBody(
            id=record.id,
            name=record.name,
            agent_id=record.agent_id,
            version_id=record.version_id,
            storage_binding_id=record.storage_binding_id,
            llm_id=record.llm_id,
            internet_access=record.internet_access,
            status=SessionStatus(record.status),
            last_message_id=record.last_message_id,
            last_message_status=last_message_status,
            created_at=created_at,
            metadata=dict(record.metadata_json or {}),
        )

    @staticmethod
    def _build_agent_response(record: Agent) -> AgentResponseBody:
        created_at = normalize_utc(record.created_at)
        if created_at is None:
            raise RuntimeError(f"Agent {record.id!r} is missing created_at.")
        deleted_at = normalize_utc(record.deleted_at)

        return AgentResponseBody(
            id=record.id,
            name=record.name,
            active_version_id=record.active_version_id,
            created_at=created_at,
            deleted_at=deleted_at,
            publish_status=record.publish_status,
            publish_failure_reason=record.publish_failure_reason,
        )


def _resolve_session_llm_id(
    manifest_json: Any,
    llm_id: str | None,
    *,
    llm_api_key: str | None,
    runtime_metadata: dict[str, Any] | None = None,
) -> str | None:
    manifest = AgentManifest.from_stored_object(manifest_json)
    if manifest.llm is None:
        return None
    try:
        llm_option = manifest.llm.resolve_option(llm_id)
    except ValueError as exc:
        raise UserInputError(str(exc)) from exc
    try:
        model_backend = read_model_backend(runtime_metadata)
    except ValueError as exc:
        raise UserInputError(str(exc)) from exc
    if (
        llm_option.base_url is not None
        and llm_option.api_key_secret is None
        and llm_api_key is None
        and model_backend.kind != "router"
    ):
        raise UserInputError(
            f"LLM option {llm_option.id!r} uses a custom base_url and requires llm_api_key."
        )
    return llm_option.id


def _manifest_internet_access(manifest_json: Any) -> bool:
    manifest = AgentManifest.from_stored_object(manifest_json)
    if manifest.sandbox is None:
        return False
    return manifest.sandbox.internet_access


def _build_session_timeline(events: list[SessionEvent]) -> SessionTimelineBody:
    items: list[
        TimelineUserMessageItemBody
        | TimelineAssistantMessageItemBody
        | TimelineToolCallItemBody
    ] = []
    tool_items_by_id: dict[str, TimelineToolCallItemBody] = {}
    assistant_items_by_message: dict[str, TimelineAssistantMessageItemBody] = {}
    latest_status_by_message: dict[str, tuple[str, SessionEvent]] = {}

    for event in events:
        created_at = normalize_utc(event.created_at)
        if created_at is None:
            raise RuntimeError(f"Session event {event.id!r} is missing created_at.")

        if event.event_type == "user.message":
            content = event.data.get("content")
            message_id = (
                event.message_id
                or _string_value(event.data.get("message_id"))
                or event.id
            )
            items.append(
                TimelineUserMessageItemBody(
                    id=event.id,
                    message_id=message_id,
                    content=content if isinstance(content, list) else [],
                    created_at=created_at,
                )
            )
            continue

        if (
            event.message_id is not None
            and event.event_type == "message.status_changed"
        ):
            status = _string_value(event.data.get("to"))
            if status is not None:
                latest_status_by_message[event.message_id] = (status, event)
            continue

        if (
            event.message_id is not None
            and event.event_type == "assistant.message_completed"
        ):
            content_parts = _timeline_assistant_content(event.data.get("content"))
            item = assistant_items_by_message.get(event.message_id)
            if item is None:
                if content_parts:
                    item = TimelineAssistantMessageItemBody(
                        id=event.id,
                        message_id=event.message_id,
                        status="completed",
                        content=content_parts,
                        created_at=created_at,
                    )
                    assistant_items_by_message[event.message_id] = item
                    items.append(item)
            elif content_parts:
                item.id = event.id
                item.status = "completed"
                item.content = content_parts
                item.error_message = None
            continue

        if event.message_id is not None and event.event_type in {
            "tool.call_requested",
            "tool.call_started",
            "tool.call_completed",
            "tool.call_failed",
            "tool.result_submitted",
        }:
            tool_call_id = _string_value(
                event.data.get("tool_call_id")
            ) or _string_value(event.data.get("toolCallId"))
            if tool_call_id is None:
                continue
            item = tool_items_by_id.get(tool_call_id)
            if item is None:
                tool_name = (
                    _string_value(event.data.get("tool_name"))
                    or _string_value(event.data.get("toolName"))
                    or "tool"
                )
                item = TimelineToolCallItemBody(
                    id=event.id,
                    message_id=event.message_id,
                    tool_call_id=tool_call_id,
                    tool_name=tool_name,
                    arguments=event.data.get("arguments", event.data.get("input", {})),
                    created_at=created_at,
                )
                tool_items_by_id[tool_call_id] = item
                items.append(item)

            if event.event_type == "tool.call_started":
                item.status = "running"
            elif event.event_type in {"tool.call_completed", "tool.result_submitted"}:
                item.status = "completed"
                item.completed_at = created_at
                item.result = event.data.get("result")
                item.is_error = bool(event.data.get("is_error", False))
            elif event.event_type == "tool.call_failed":
                item.status = "failed"
                item.completed_at = created_at
                item.result = event.data.get("result", event.data.get("error"))
                item.is_error = True

    for message_id, (status, status_event) in latest_status_by_message.items():
        if status in {"queued", "running", "waiting_for_tool", "failed"}:
            existing_assistant = assistant_items_by_message.get(message_id)
            if existing_assistant is not None:
                existing_assistant.status = status  # type: ignore[assignment]
                existing_assistant.error_message = (
                    _timeline_error_message(status_event.data)
                    if status == "failed"
                    else None
                )
                continue

            anchor = next(
                (
                    item
                    for item in items
                    if isinstance(item, TimelineUserMessageItemBody)
                    and item.message_id == message_id
                ),
                None,
            )
            created_at = (
                anchor.created_at if anchor is not None else status_event.created_at
            )
            created_at = normalize_utc(created_at)
            if created_at is None:
                raise RuntimeError(
                    f"Session event {status_event.id!r} is missing created_at."
                )
            placeholder = TimelineAssistantMessageItemBody(
                id=f"{message_id}:assistant-status",
                message_id=message_id,
                status=status,  # type: ignore[arg-type]
                content=[],
                created_at=created_at,
                error_message=_timeline_error_message(status_event.data),
            )
            assistant_items_by_message[message_id] = placeholder
            if anchor is None:
                items.append(placeholder)
            else:
                items.insert(items.index(anchor) + 1, placeholder)

    return SessionTimelineBody(items=_order_session_timeline_items(items))


def _timeline_assistant_content(content: Any) -> list[Any]:
    if not isinstance(content, list):
        return []
    return [
        block
        for block in content
        if not _is_tool_result_content_block(block)
        and not _is_empty_assistant_content_block(block)
    ]


def _is_empty_assistant_content_block(block: Any) -> bool:
    if not isinstance(block, dict):
        return False
    if block.get("type") == "thinking":
        thinking = block.get("thinking")
        return not isinstance(thinking, str) or thinking.strip() == ""
    if block.get("type") == "text":
        text = block.get("text")
        return not isinstance(text, str) or text.strip() == ""
    return False


def _is_tool_result_content_block(block: Any) -> bool:
    if not isinstance(block, dict):
        return False
    return (
        block.get("type") in {"tool_result", "toolResult"}
        or block.get("role") == "toolResult"
    )


def _order_session_timeline_items(
    items: list[
        TimelineUserMessageItemBody
        | TimelineAssistantMessageItemBody
        | TimelineToolCallItemBody
    ],
) -> list[
    TimelineUserMessageItemBody
    | TimelineAssistantMessageItemBody
    | TimelineToolCallItemBody
]:
    ordered: list[
        TimelineUserMessageItemBody
        | TimelineAssistantMessageItemBody
        | TimelineToolCallItemBody
    ] = []
    index = 0
    while index < len(items):
        item = items[index]
        if isinstance(item, TimelineUserMessageItemBody):
            ordered.append(item)
            index += 1
            continue

        message_id = item.message_id
        group: list[
            TimelineUserMessageItemBody
            | TimelineAssistantMessageItemBody
            | TimelineToolCallItemBody
        ] = []
        while (
            index < len(items)
            and not isinstance(items[index], TimelineUserMessageItemBody)
            and items[index].message_id == message_id
        ):
            group.append(items[index])
            index += 1
        ordered.extend(_order_timeline_response_group(group))
    return ordered


def _order_timeline_response_group(
    group: list[
        TimelineUserMessageItemBody
        | TimelineAssistantMessageItemBody
        | TimelineToolCallItemBody
    ],
) -> list[
    TimelineUserMessageItemBody
    | TimelineAssistantMessageItemBody
    | TimelineToolCallItemBody
]:
    if not any(isinstance(item, TimelineToolCallItemBody) for item in group):
        return group

    final_assistant_items = [
        item
        for item in group
        if isinstance(item, TimelineAssistantMessageItemBody)
        and item.status == "completed"
    ]
    if not final_assistant_items:
        return group

    final_assistant_ids = {id(item) for item in final_assistant_items}
    return [
        *(item for item in group if id(item) not in final_assistant_ids),
        *final_assistant_items,
    ]


def _require_utc(value: datetime | None) -> datetime:
    normalized = normalize_utc(value)
    if normalized is None:
        raise RuntimeError("Expected a non-null UTC datetime.")
    return normalized


def _timeline_error_message(data: dict[str, Any]) -> str | None:
    error = data.get("error")
    if isinstance(error, str):
        return error
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str):
            return message
    return None


def _string_value(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None

"""Agent webhook configuration and delivery services."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, Sequence, cast, get_args
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    AGENT_WEBHOOK_DEFAULT_EVENT_TYPES,
    AgentWebhookEventType,
    SessionEventRecord,
)
from agent_host.domain import MessageStatus, SessionBatchStatus
from agent_host.db import (
    Agent,
    AgentWebhook,
    Session,
    SessionBatch,
    SessionBatchItem,
    SessionEvent,
    lookup_agent_for_principal,
)

from .credentials import CredentialCipher
from .ledger import (
    SessionLedgerEventSpec,
    append_session_ledger_event,
    build_session_event_record,
)
from .errors import AgentAccessError, AgentNotFoundError, SessionNotFoundError

logger = logging.getLogger("dari.application.webhooks")

DEFAULT_WEBHOOK_EVENT_TYPES = AGENT_WEBHOOK_DEFAULT_EVENT_TYPES
SUPPORTED_WEBHOOK_EVENT_TYPES: frozenset[str] = frozenset(
    get_args(AgentWebhookEventType)
)


@dataclass(frozen=True, slots=True)
class AgentWebhookConfig:
    """Agent webhook config returned by API handlers."""

    webhook_url: str | None
    signing_enabled: bool
    event_types: tuple[AgentWebhookEventType, ...]
    signing_secret: str | None = None


@dataclass(frozen=True, slots=True)
class ToolCallWebhookPayload:
    """Flattened webhook payload for one caller-executed tool request."""

    id: str
    type: str
    session_id: str
    message_id: str
    tool_call_id: str
    tool_name: str
    arguments: object
    input_schema: object | None
    output_schema: object | None
    expires_at: object | None
    submit_url: str | None

    def to_json_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "id": self.id,
            "type": self.type,
            "session_id": self.session_id,
            "message_id": self.message_id,
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
        }
        if self.input_schema is not None:
            payload["input_schema"] = self.input_schema
        if self.output_schema is not None:
            payload["output_schema"] = self.output_schema
        if self.expires_at is not None:
            payload["expires_at"] = self.expires_at
        if self.submit_url is not None:
            payload["submit_url"] = self.submit_url
        return payload


class WebhookHttpDispatcher(Protocol):
    """HTTP transport for signed webhook payloads."""

    async def validate_url(self, webhook_url: str) -> None:
        """Validate that the dispatcher would accept the webhook URL."""
        ...

    async def post_json(
        self,
        *,
        webhook_url: str,
        payload: dict[str, object],
        signing_secret: str,
    ) -> None: ...


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


@dataclass(slots=True)
class UrlLibWebhookHttpDispatcher:
    """Signed JSON webhook dispatcher using Python's standard library."""

    timeout_seconds: float = 10.0
    allow_private_networks: bool = False
    require_https: bool = True

    async def validate_url(self, webhook_url: str) -> None:
        await asyncio.to_thread(self._validate_url, webhook_url)

    async def post_json(
        self,
        *,
        webhook_url: str,
        payload: dict[str, object],
        signing_secret: str,
    ) -> None:
        await asyncio.to_thread(
            self._post_json_sync,
            webhook_url=webhook_url,
            payload=payload,
            signing_secret=signing_secret,
        )

    def _post_json_sync(
        self,
        *,
        webhook_url: str,
        payload: dict[str, object],
        signing_secret: str,
    ) -> None:
        self._validate_url(webhook_url)
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        timestamp = str(int(time.time()))
        signature = hmac.new(
            signing_secret.encode("utf-8"),
            timestamp.encode("utf-8") + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        request = Request(
            webhook_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Dari-Webhook/1.0",
                "Dari-Webhook-Id": str(payload["id"]),
                "Dari-Webhook-Timestamp": timestamp,
                "Dari-Webhook-Signature": f"v1={signature}",
            },
            method="POST",
        )
        opener = build_opener(_NoRedirectHandler)
        try:
            with opener.open(request, timeout=self.timeout_seconds) as response:
                status = getattr(response, "status", None)
                if status is not None and int(status) >= 300:
                    raise URLError(f"webhook returned HTTP {status}")
        except HTTPError as exc:
            raise URLError(f"webhook returned HTTP {exc.code}") from exc

    def _validate_url(self, webhook_url: str) -> None:
        parsed = urlsplit(webhook_url)
        allowed_schemes = {"https"} if self.require_https else {"http", "https"}
        if parsed.scheme not in allowed_schemes or not parsed.hostname:
            raise ValueError("webhook_url must be an absolute http(s) URL")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("webhook_url must not contain userinfo")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("webhook_url contains an invalid port") from exc
        if self.allow_private_networks:
            return
        try:
            address_infos = socket.getaddrinfo(
                parsed.hostname,
                port or (443 if parsed.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            raise ValueError("webhook_url host could not be resolved") from exc
        addresses = {info[4][0] for info in address_infos}
        if not addresses:
            raise ValueError("webhook_url host could not be resolved")
        for address in addresses:
            ip = ipaddress.ip_address(address)
            if not ip.is_global:
                raise ValueError("webhook_url must resolve only to public IP addresses")


class AgentWebhookService:
    """Manage agent webhook config and deliver external tool requests."""

    def __init__(
        self,
        *,
        credential_cipher: CredentialCipher,
        dispatcher: WebhookHttpDispatcher,
        session_factory: async_sessionmaker[AsyncSession],
        public_api_base_url: str | None = None,
    ) -> None:
        self._credential_cipher = credential_cipher
        self._dispatcher = dispatcher
        self._session_factory = session_factory
        self._public_api_base_url = (
            public_api_base_url.rstrip("/") if public_api_base_url else None
        )

    async def get_config(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
    ) -> AgentWebhookConfig:
        agent = await self._require_agent_for_principal(
            session, agent_id=agent_id, principal_id=principal_id
        )
        webhook = await session.get(AgentWebhook, agent.id)
        if webhook is None:
            return AgentWebhookConfig(
                webhook_url=None,
                signing_enabled=False,
                event_types=(),
            )
        return AgentWebhookConfig(
            webhook_url=webhook.webhook_url,
            signing_enabled=True,
            event_types=_normalize_event_types(webhook.event_types),
        )

    async def upsert_config(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
        webhook_url: str,
        event_types: Sequence[str] | None = None,
    ) -> AgentWebhookConfig:
        agent = await self._require_agent_for_principal(
            session, agent_id=agent_id, principal_id=principal_id
        )
        agent_record_id = agent.id
        await session.rollback()
        await self._dispatcher.validate_url(webhook_url)

        webhook = await session.get(AgentWebhook, agent_record_id, with_for_update=True)
        now = datetime.now(tz=UTC)
        signing_secret: str | None = None
        normalized_event_types = _normalize_event_types(event_types)
        if webhook is None:
            signing_secret = _generate_signing_secret()
            webhook = AgentWebhook(
                agent_id=agent_record_id,
                webhook_url=webhook_url,
                event_types=list(normalized_event_types),
                signing_secret_ciphertext=await self._credential_cipher.encrypt(
                    signing_secret
                ),
                signing_secret_key_name=self._credential_cipher.key_name,
                created_at=now,
                updated_at=now,
            )
            session.add(webhook)
        else:
            webhook.webhook_url = webhook_url
            if event_types is not None:
                webhook.event_types = list(normalized_event_types)
            webhook.updated_at = now
        await session.commit()
        return AgentWebhookConfig(
            webhook_url=webhook.webhook_url,
            signing_enabled=True,
            event_types=_normalize_event_types(webhook.event_types),
            signing_secret=signing_secret,
        )

    async def delete_config(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
    ) -> AgentWebhookConfig:
        agent = await self._require_agent_for_principal(
            session, agent_id=agent_id, principal_id=principal_id
        )
        webhook = await session.get(AgentWebhook, agent.id, with_for_update=True)
        if webhook is not None:
            await session.delete(webhook)
            await session.commit()
        return AgentWebhookConfig(
            webhook_url=None,
            signing_enabled=False,
            event_types=(),
        )

    async def rotate_secret(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
    ) -> AgentWebhookConfig:
        agent = await self._require_agent_for_principal(
            session, agent_id=agent_id, principal_id=principal_id
        )
        webhook = await session.get(AgentWebhook, agent.id, with_for_update=True)
        if webhook is None:
            raise AgentNotFoundError(
                f"Webhook is not configured for agent {agent_id!r}."
            )
        signing_secret = _generate_signing_secret()
        webhook.signing_secret_ciphertext = await self._credential_cipher.encrypt(
            signing_secret
        )
        webhook.signing_secret_key_name = self._credential_cipher.key_name
        webhook.updated_at = datetime.now(tz=UTC)
        await session.commit()
        return AgentWebhookConfig(
            webhook_url=webhook.webhook_url,
            signing_enabled=True,
            event_types=_normalize_event_types(webhook.event_types),
            signing_secret=signing_secret,
        )

    async def deliver_batch_lifecycle_event(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
    ) -> None:
        """Deliver a batch lifecycle webhook when all batch items are terminal."""
        async with self._session_factory() as delivery_session:
            await self._deliver_batch_lifecycle_event_with_session(
                delivery_session,
                batch_id=batch_id,
            )

    async def _deliver_batch_lifecycle_event_with_session(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
    ) -> None:
        delivery_errors = await self._deliver_batch_lifecycle_if_terminal(
            session,
            batch_id=batch_id,
        )
        if delivery_errors:
            raise delivery_errors[0]

    async def deliver_lifecycle_event(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str | None,
        terminal_status: str,
    ) -> None:
        """Deliver session and batch lifecycle webhooks for a terminal message."""
        async with self._session_factory() as delivery_session:
            await self._deliver_lifecycle_event_with_session(
                delivery_session,
                session_id=session_id,
                message_id=message_id,
                terminal_status=terminal_status,
            )

    async def _deliver_lifecycle_event_with_session(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str | None,
        terminal_status: str,
    ) -> None:
        session_record = await session.get(Session, session_id)
        if session_record is None:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        batch_id = await self._batch_id_for_session(session, session_id=session_id)
        event_type = (
            "session.completed" if terminal_status == "completed" else "session.failed"
        )
        delivery_errors: list[Exception] = []
        try:
            await self._deliver_to_session_agent(
                session,
                session_record=session_record,
                event_type=event_type,
                event_id=_lifecycle_event_id(event_type, session_id, message_id),
                batch_id=batch_id,
            )
        except Exception as exc:
            delivery_errors.append(exc)
            logger.exception(
                "webhook.session_lifecycle_delivery_failed",
                extra={
                    "session_id": session_id,
                    "message_id": message_id,
                    "event_type": event_type,
                    "batch_id": batch_id,
                },
            )
        if batch_id is not None:
            delivery_errors.extend(
                await self._deliver_batch_lifecycle_if_terminal(
                    session,
                    batch_id=batch_id,
                )
            )
        if delivery_errors:
            raise delivery_errors[0]

    async def deliver_tool_call_requested(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
    ) -> ToolCallWebhookPayload | None:
        request_event = await self._load_tool_call_requested_event(
            session,
            session_id=session_id,
            message_id=message_id,
            tool_call_id=tool_call_id,
        )
        session_record = await session.get(Session, session_id)
        if session_record is None:
            raise SessionNotFoundError(f"Unknown session {session_id!r}.")
        agent = await session.get(Agent, session_record.agent_id)
        if agent is None or agent.deleted_at is not None:
            return None
        webhook = await session.get(AgentWebhook, agent.id)
        if webhook is None or not _webhook_subscribes(webhook, "tool.call_requested"):
            return None
        webhook_url = webhook.webhook_url
        signing_secret = await self._credential_cipher.decrypt(
            webhook.signing_secret_ciphertext,
            key_name=webhook.signing_secret_key_name,
        )
        payload = self._build_payload(request_event)
        # The activity's session is read-only here. End SQLAlchemy's implicit
        # transaction before user-controlled network I/O can block a DB connection.
        await session.rollback()
        await self._post_json_with_retries(
            webhook_url=webhook_url,
            payload=payload.to_json_dict(),
            signing_secret=signing_secret,
        )
        logger.info(
            "webhook.delivery_succeeded",
            extra={
                "session_id": session_id,
                "message_id": message_id,
                "tool_call_id": tool_call_id,
            },
        )
        return payload

    async def record_delivery_failed(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
        error: str,
    ) -> SessionEventRecord:
        request_event = await self._load_tool_call_requested_event(
            session,
            session_id=session_id,
            message_id=message_id,
            tool_call_id=tool_call_id,
        )
        now = datetime.now(tz=UTC)
        event, _created = await append_session_ledger_event(
            session,
            SessionLedgerEventSpec(
                session_id=session_id,
                message_id=message_id,
                event_type="webhook.delivery_failed",
                source="webhook",
                actor_type="webhook",
                dedup_key=f"webhook.delivery_failed:{message_id}:{tool_call_id}",
                data={
                    "delivery_id": _delivery_id(session_id, message_id, tool_call_id),
                    "tool_call_id": tool_call_id,
                    "tool_name": request_event.data.get("tool_name"),
                    "error": error[:1000],
                },
                created_at=now,
            ),
        )
        await session.commit()
        return build_session_event_record(event)

    async def _require_agent_for_principal(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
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

    async def _load_tool_call_requested_event(
        self,
        session: AsyncSession,
        *,
        session_id: str,
        message_id: str,
        tool_call_id: str,
    ) -> SessionEvent:
        result = await session.execute(
            select(SessionEvent)
            .where(
                SessionEvent.session_id == session_id,
                SessionEvent.message_id == message_id,
                SessionEvent.event_type == "tool.call_requested",
            )
            .order_by(SessionEvent.sequence_number.desc())
        )
        for event in result.scalars():
            if event.data.get("tool_call_id") == tool_call_id:
                return event
        raise RuntimeError(
            f"No tool.call_requested event found for tool call {tool_call_id!r}."
        )

    async def _deliver_to_session_agent(
        self,
        session: AsyncSession,
        *,
        session_record: Session,
        event_type: str,
        event_id: str,
        batch_id: str | None,
    ) -> None:
        agent = await session.get(Agent, session_record.agent_id)
        if agent is None or agent.deleted_at is not None:
            return
        webhook = await session.get(AgentWebhook, agent.id)
        if webhook is None or not _webhook_subscribes(webhook, event_type):
            return
        signing_secret = await self._credential_cipher.decrypt(
            webhook.signing_secret_ciphertext,
            key_name=webhook.signing_secret_key_name,
        )
        payload = _lifecycle_payload(
            event_id=event_id,
            event_type=event_type,
            session_record=session_record,
            batch_id=batch_id,
        )
        webhook_url = webhook.webhook_url
        await session.rollback()
        await self._post_json_with_retries(
            webhook_url=webhook_url,
            payload=payload,
            signing_secret=signing_secret,
        )

    async def _deliver_batch_lifecycle_if_terminal(
        self,
        session: AsyncSession,
        *,
        batch_id: str,
    ) -> list[Exception]:
        rows = (
            await session.execute(
                select(SessionBatchItem, Session)
                .outerjoin(Session, Session.id == SessionBatchItem.session_id)
                .where(SessionBatchItem.batch_id == batch_id)
                .order_by(SessionBatchItem.item_index.asc())
            )
        ).all()
        if not rows:
            return []
        item_statuses: list[str] = []
        for item, record in rows:
            status = _batch_item_terminal_status(item, record)
            if status is None:
                return []
            item_statuses.append(status)
        completed = item_statuses.count(SessionBatchStatus.COMPLETED.value)
        failed = item_statuses.count(SessionBatchStatus.FAILED.value)
        if completed == len(item_statuses):
            event_type = "batch.completed"
            batch_status = SessionBatchStatus.COMPLETED.value
        elif failed == len(item_statuses):
            event_type = "batch.failed"
            batch_status = SessionBatchStatus.FAILED.value
        else:
            event_type = "batch.partial_failed"
            batch_status = SessionBatchStatus.PARTIAL_FAILED.value
        batch = await session.get(SessionBatch, batch_id)
        if batch is not None:
            batch.status = batch_status
            await session.commit()

        payload_sessions = [
            {
                "index": item.item_index,
                "session_id": item.session_id,
                "agent_id": item.agent_id,
                "version_id": record.version_id
                if record is not None
                else item.version_id,
                "llm_id": record.llm_id if record is not None else item.llm_id,
                "status": status,
                "last_message_status": (
                    None if record is None else record.last_message_status
                ),
                "metadata": _batch_item_metadata(item, record),
            }
            for (item, record), status in zip(rows, item_statuses, strict=True)
        ]
        delivery_errors: list[Exception] = []
        agent_ids = sorted({item.agent_id for item, _record in rows})
        for agent_id in agent_ids:
            agent = await session.get(Agent, agent_id)
            if agent is None or agent.deleted_at is not None:
                continue
            webhook = await session.get(AgentWebhook, agent.id)
            if webhook is None or not _webhook_subscribes(webhook, event_type):
                continue
            try:
                signing_secret = await self._credential_cipher.decrypt(
                    webhook.signing_secret_ciphertext,
                    key_name=webhook.signing_secret_key_name,
                )
                payload = {
                    "id": _lifecycle_event_id(event_type, batch_id, None),
                    "type": event_type,
                    "created_at": _iso_now(),
                    "data": {
                        "batch_id": batch_id,
                        "status": batch_status,
                        "counts": {
                            "queued": 0,
                            "running": 0,
                            "completed": completed,
                            "failed": failed,
                        },
                        "sessions": payload_sessions,
                    },
                }
                webhook_url = webhook.webhook_url
                await session.rollback()
                await self._post_json_with_retries(
                    webhook_url=webhook_url,
                    payload=payload,
                    signing_secret=signing_secret,
                )
            except Exception as exc:
                delivery_errors.append(exc)
                await session.rollback()
                logger.exception(
                    "webhook.batch_lifecycle_agent_delivery_failed",
                    extra={
                        "batch_id": batch_id,
                        "agent_id": agent_id,
                        "event_type": event_type,
                    },
                )
        return delivery_errors

    async def _batch_id_for_session(
        self,
        session: AsyncSession,
        *,
        session_id: str,
    ) -> str | None:
        return await session.scalar(
            select(SessionBatchItem.batch_id).where(
                SessionBatchItem.session_id == session_id
            )
        )

    async def _post_json_with_retries(
        self,
        *,
        webhook_url: str,
        payload: dict[str, object],
        signing_secret: str,
    ) -> None:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                await self._dispatcher.post_json(
                    webhook_url=webhook_url,
                    payload=payload,
                    signing_secret=signing_secret,
                )
                return
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    await asyncio.sleep(0.5 * (2**attempt))
        if last_error is None:
            raise RuntimeError("Webhook retry loop exited without attempting delivery.")
        raise last_error

    def _build_payload(self, event: SessionEvent) -> ToolCallWebhookPayload:
        tool_call_id = _require_str(event.data.get("tool_call_id"), "tool_call_id")
        message_id = _require_str(event.message_id, "message_id")
        return ToolCallWebhookPayload(
            id=_delivery_id(event.session_id, message_id, tool_call_id),
            type="tool.call_requested",
            session_id=event.session_id,
            message_id=message_id,
            tool_call_id=tool_call_id,
            tool_name=_require_str(event.data.get("tool_name"), "tool_name"),
            arguments=event.data.get("arguments", {}),
            input_schema=event.data.get("input_schema"),
            output_schema=event.data.get("output_schema"),
            expires_at=event.data.get("expires_at"),
            submit_url=(
                None
                if self._public_api_base_url is None
                else f"{self._public_api_base_url}/v1/sessions/{event.session_id}/events"
            ),
        )


def _normalize_event_types(
    event_types: Sequence[str] | None,
) -> tuple[AgentWebhookEventType, ...]:
    if event_types is None:
        return DEFAULT_WEBHOOK_EVENT_TYPES
    normalized: list[AgentWebhookEventType] = []
    for event_type in event_types:
        if event_type not in SUPPORTED_WEBHOOK_EVENT_TYPES:
            raise ValueError(f"Unsupported webhook event type {event_type!r}.")
        if event_type not in normalized:
            normalized.append(cast(AgentWebhookEventType, event_type))
    if not normalized:
        raise ValueError("Webhook event_types must include at least one event type.")
    return tuple(normalized)


def _webhook_subscribes(webhook: AgentWebhook, event_type: str) -> bool:
    subscribed = webhook.event_types
    if subscribed is None:
        subscribed = DEFAULT_WEBHOOK_EVENT_TYPES
    return event_type in subscribed


def _generate_signing_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def _delivery_id(session_id: str, message_id: str, tool_call_id: str) -> str:
    return f"{session_id}:{message_id}:{tool_call_id}"


def _lifecycle_event_id(
    event_type: str,
    resource_id: str,
    message_id: str | None,
) -> str:
    suffix = "" if message_id is None else f":{message_id}"
    digest = hashlib.sha256(f"{event_type}:{resource_id}{suffix}".encode()).hexdigest()
    return "evt_" + digest[:32]


def _lifecycle_payload(
    *,
    event_id: str,
    event_type: str,
    session_record: Session,
    batch_id: str | None,
) -> dict[str, object]:
    return {
        "id": event_id,
        "type": event_type,
        "created_at": _iso_now(),
        "data": {
            "session_id": session_record.id,
            "batch_id": batch_id,
            "agent_id": session_record.agent_id,
            "version_id": session_record.version_id,
            "llm_id": session_record.llm_id,
            "status": ("completed" if event_type == "session.completed" else "failed"),
            "last_message_status": session_record.last_message_status,
            "metadata": dict(session_record.metadata_json or {}),
        },
    }


def _batch_item_metadata(
    item: SessionBatchItem,
    record: Session | None,
) -> dict[str, object]:
    if record is not None and record.metadata_json is not None:
        return dict(record.metadata_json)
    return dict(item.metadata_json or {})


def _batch_item_terminal_status(
    item: SessionBatchItem,
    record: Session | None,
) -> str | None:
    if item.status == SessionBatchStatus.FAILED.value and record is None:
        return SessionBatchStatus.FAILED.value
    if record is None:
        return None
    if record.last_message_status == MessageStatus.COMPLETED.value:
        return SessionBatchStatus.COMPLETED.value
    if record.last_message_status == MessageStatus.FAILED.value:
        return SessionBatchStatus.FAILED.value
    return None


def _iso_now() -> str:
    return datetime.now(tz=UTC).isoformat().replace("+00:00", "Z")


def _require_str(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"tool.call_requested missing {field}.")
    return value

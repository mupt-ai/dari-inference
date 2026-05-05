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
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agent_host.contracts import SessionEventRecord
from agent_host.db import (
    Agent,
    AgentWebhook,
    Session,
    SessionEvent,
    get_next_session_event_sequence_number,
    lookup_agent_for_principal,
)

from ._utils import _normalize_utc
from .credentials import CredentialCipher
from .errors import AgentAccessError, AgentNotFoundError, SessionNotFoundError

logger = logging.getLogger("dari.application.webhooks")


@dataclass(frozen=True, slots=True)
class AgentWebhookConfig:
    """Agent webhook config returned by API handlers."""

    webhook_url: str | None
    signing_enabled: bool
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
        public_api_base_url: str | None = None,
    ) -> None:
        self._credential_cipher = credential_cipher
        self._dispatcher = dispatcher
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
            return AgentWebhookConfig(webhook_url=None, signing_enabled=False)
        return AgentWebhookConfig(webhook_url=webhook.webhook_url, signing_enabled=True)

    async def upsert_config(
        self,
        session: AsyncSession,
        *,
        agent_id: str,
        principal_id: str,
        webhook_url: str,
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
        if webhook is None:
            signing_secret = _generate_signing_secret()
            webhook = AgentWebhook(
                agent_id=agent_record_id,
                webhook_url=webhook_url,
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
            webhook.updated_at = now
        await session.commit()
        return AgentWebhookConfig(
            webhook_url=webhook.webhook_url,
            signing_enabled=True,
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
        return AgentWebhookConfig(webhook_url=None, signing_enabled=False)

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
            signing_secret=signing_secret,
        )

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
        if webhook is None:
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
        await self._dispatcher.post_json(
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
        event = SessionEvent(
            session_id=session_id,
            sequence_number=await get_next_session_event_sequence_number(
                session,
                session_id=session_id,
            ),
            message_id=message_id,
            event_type="webhook.delivery_failed",
            data={
                "delivery_id": _delivery_id(session_id, message_id, tool_call_id),
                "tool_call_id": tool_call_id,
                "tool_name": request_event.data.get("tool_name"),
                "error": error[:1000],
            },
            created_at=now,
        )
        session.add(event)
        await session.commit()
        return _build_session_event_record(event)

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


def _generate_signing_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def _delivery_id(session_id: str, message_id: str, tool_call_id: str) -> str:
    return f"{session_id}:{message_id}:{tool_call_id}"


def _require_str(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise RuntimeError(f"tool.call_requested missing {field}.")
    return value


def _build_session_event_record(event: SessionEvent) -> SessionEventRecord:
    return SessionEventRecord(
        event_id=f"{event.session_id}:{event.sequence_number}",
        session_id=event.session_id,
        message_id=event.message_id,
        sequence_number=event.sequence_number,
        event_type=event.event_type,
        data=dict(event.data),
        created_at=_normalize_utc(event.created_at),
    )

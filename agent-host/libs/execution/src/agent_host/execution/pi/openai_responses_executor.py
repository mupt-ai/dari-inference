"""Host-side execution of PI prepared OpenAI Responses requests."""

from __future__ import annotations

import logging
from base64 import b64encode
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from inspect import isawaitable
from typing import Any, Protocol

from openai import APIStatusError, AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_host.contracts import (
    PiCompactionResult,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
)
from agent_host.db import Session, Version

from .openai_responses_mapper import (
    build_error_events,
    build_normalized_events,
    build_openai_responses_request,
)
from ..cost_tracking import CostAttribution, CostTracker
from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..storage import ObjectStore


logger = logging.getLogger(__name__)


OPENROUTER_URL_MARKER = "openrouter.ai"


class _ResponsesClient(Protocol):
    async def create(self, **kwargs: object) -> object: ...


class _OpenAIClient(Protocol):
    responses: _ResponsesClient

    async def close(self) -> None: ...


class PiOpenAIResponsesExecutor:
    """Execute prepared OpenAI Responses requests outside the PI runtime."""

    def __init__(
        self,
        *,
        object_store: ObjectStore,
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        client_factory: Callable[..., _OpenAIClient] | None = None,
        timeout_seconds: float = 1800,
        cost_tracker: CostTracker | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
    ) -> None:
        self._object_store = object_store
        self._runtime_environment_resolver = runtime_environment_resolver
        self._client_factory = client_factory
        self._timeout_seconds = timeout_seconds
        self._cost_tracker = cost_tracker
        self._session_factory = session_factory
        # Attribution is immutable for a session's lifetime, so we cache the
        # session_id → (org, agent, version) lookup to avoid two extra DB
        # round-trips on every LLM completion. Concurrent misses are safe —
        # both populate the same value.
        self._attribution_cache: dict[str, CostAttribution] = {}

    async def execute_prepared_provider_request(
        self,
        *,
        session_id: str,
        provider_request: PiPreparedProviderRequest,
        message_id: str | None = None,
    ) -> tuple[PiNormalizedAssistantEvent, ...]:
        """Run one prepared provider request and return normalized assistant events."""
        try:
            credential = (
                await self._runtime_environment_resolver.resolve_llm_credential(
                    session_id
                )
            )
            started_at = datetime.now(tz=UTC)
            response_json = await self._execute_raw_response_request(
                provider_request,
                api_key=credential.value,
            )
            ended_at = datetime.now(tz=UTC)
            await self._record_llm_cost(
                session_id=session_id,
                message_id=message_id,
                provider_request=provider_request,
                response_json=response_json,
                managed=credential.managed,
                started_at=started_at,
                ended_at=ended_at,
            )
            return build_normalized_events(response_json)
        except Exception as exc:
            return build_error_events(_format_openai_error(exc))

    async def execute_prepared_compaction_request(
        self,
        *,
        session_id: str,
        compaction_request: PiPreparedCompactionRequest,
        message_id: str | None = None,
    ) -> PiCompactionResult:
        """Run one prepared compaction request and return the opaque result."""
        credential = await self._runtime_environment_resolver.resolve_llm_credential(
            session_id
        )
        started_at = datetime.now(tz=UTC)
        response_json = await self._execute_raw_response_request(
            compaction_request,
            api_key=credential.value,
        )
        ended_at = datetime.now(tz=UTC)
        await self._record_llm_cost(
            session_id=session_id,
            message_id=message_id,
            provider_request=compaction_request,
            response_json=response_json,
            managed=credential.managed,
            started_at=started_at,
            ended_at=ended_at,
        )
        return PiCompactionResult(result_json=response_json)

    async def _execute_raw_response_request(
        self,
        provider_request: PiPreparedProviderRequest | PiPreparedCompactionRequest,
        *,
        api_key: str,
    ) -> dict[str, object]:
        model_json = provider_request.model_json
        api = model_json.get("api")
        if api != "openai-responses":
            raise RuntimeError(
                "Host-side PI provider execution currently supports only "
                f"api 'openai-responses', got {api!r}."
            )

        if not api_key:
            raise RuntimeError(
                "LLM API key is required for host-side PI provider execution."
            )

        request = build_openai_responses_request(
            await self._hydrate_image_inputs(provider_request)
        )
        create_params = dict(request.create_params)
        extra_body = _openrouter_extra_body(request.base_url)
        if extra_body is not None:
            create_params["extra_body"] = extra_body
        client = self._build_client(api_key=api_key, base_url=request.base_url)
        try:
            response = await client.responses.create(
                **create_params,
                extra_headers=request.extra_headers or None,
                timeout=self._timeout_seconds,
            )
        finally:
            await _close_client(client)

        return _coerce_response_json(response)

    def _build_client(
        self,
        *,
        api_key: str,
        base_url: str | None,
    ) -> _OpenAIClient:
        if self._client_factory is not None:
            return self._client_factory(
                api_key=api_key,
                base_url=base_url,
                timeout_seconds=self._timeout_seconds,
            )

        return AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=self._timeout_seconds,
            max_retries=0,
        )

    async def _hydrate_image_inputs(
        self,
        request: PiPreparedProviderRequest | PiPreparedCompactionRequest,
    ) -> PiPreparedProviderRequest | PiPreparedCompactionRequest:
        messages = request.context_json.get("messages")
        if not isinstance(messages, list):
            return request

        hydrated_context_json: dict | None = None
        cached_payloads: dict[tuple[str, str], str] = {}

        for message_index, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if not isinstance(content, list):
                continue

            for item_index, item in enumerate(content):
                if not isinstance(item, dict):
                    continue
                if _string_or_none(item.get("type")) != "image":
                    continue
                if _string_or_none(item.get("data")) is not None:
                    continue

                mime_type = _string_or_none(item.get("mimeType"))
                bucket = _string_or_none(item.get("bucket"))
                storage_key = _string_or_none(item.get("storageKey")) or (
                    _string_or_none(item.get("storage_key"))
                )
                if mime_type is None or bucket is None or storage_key is None:
                    continue

                if hydrated_context_json is None:
                    hydrated_context_json = deepcopy(request.context_json)
                hydrated_messages = hydrated_context_json.get("messages")
                if not isinstance(hydrated_messages, list):
                    raise RuntimeError(
                        "Hydrated PI provider request is missing message content."
                    )
                hydrated_message = hydrated_messages[message_index]
                if not isinstance(hydrated_message, dict):
                    continue
                hydrated_content = hydrated_message.get("content")
                if not isinstance(hydrated_content, list):
                    continue
                hydrated_item = hydrated_content[item_index]
                if not isinstance(hydrated_item, dict):
                    continue

                cache_key = (bucket, storage_key)
                data = cached_payloads.get(cache_key)
                if data is None:
                    data = b64encode(
                        await self._read_object_bytes(
                            bucket=bucket,
                            object_key=storage_key,
                        )
                    ).decode("ascii")
                    cached_payloads[cache_key] = data
                hydrated_item["data"] = data
                hydrated_item["mimeType"] = mime_type

        if hydrated_context_json is None:
            return request

        if isinstance(request, PiPreparedProviderRequest):
            return PiPreparedProviderRequest(
                model_json=request.model_json,
                context_json=hydrated_context_json,
                options_json=request.options_json,
            )
        return PiPreparedCompactionRequest(
            model_json=request.model_json,
            context_json=hydrated_context_json,
            options_json=request.options_json,
        )

    async def _read_object_bytes(self, *, bucket: str, object_key: str) -> bytes:
        chunks: list[bytes] = []
        async for chunk in self._object_store.read_object_chunks(
            bucket=bucket,
            object_key=object_key,
        ):
            chunks.append(chunk)
        return b"".join(chunks)

    async def _record_llm_cost(
        self,
        *,
        session_id: str,
        message_id: str | None,
        provider_request: PiPreparedProviderRequest | PiPreparedCompactionRequest,
        response_json: dict[str, object],
        managed: bool,
        started_at: datetime,
        ended_at: datetime,
    ) -> None:
        if self._cost_tracker is None or self._session_factory is None:
            return
        attribution = await self._resolve_attribution(
            session_id=session_id,
            message_id=message_id,
        )
        if attribution is None:
            logger.warning(
                "cost_tracking.attribution_missing",
                extra={"session_id": session_id, "message_id": message_id},
            )
            return
        model_id = _string_or_none(provider_request.model_json.get("id"))
        await self._cost_tracker.record_openrouter_llm_call(
            attribution=attribution,
            response_json=response_json,
            model_id=model_id,
            managed=managed,
            started_at=started_at,
            ended_at=ended_at,
        )

    async def _resolve_attribution(
        self,
        *,
        session_id: str,
        message_id: str | None,
    ) -> CostAttribution | None:
        cached = self._attribution_cache.get(session_id)
        if cached is None:
            cached = await self._load_attribution_from_db(session_id)
            if cached is None:
                return None
            self._attribution_cache[session_id] = cached
        if message_id == cached.message_id:
            return cached
        return CostAttribution(
            organization_id=cached.organization_id,
            agent_id=cached.agent_id,
            version_id=cached.version_id,
            session_id=cached.session_id,
            message_id=message_id,
        )

    async def _load_attribution_from_db(
        self,
        session_id: str,
    ) -> CostAttribution | None:
        if self._session_factory is None:
            return None
        async with self._session_factory() as db_session:
            session_record = await db_session.get(Session, session_id)
            if session_record is None:
                return None
            version_record = await db_session.get(Version, session_record.version_id)
            return CostAttribution(
                organization_id=session_record.organization_id,
                agent_id=session_record.agent_id,
                version_id=(version_record.id if version_record is not None else None),
                session_id=session_id,
            )


async def _close_client(client: object) -> None:
    close = getattr(client, "close", None)
    if not callable(close):
        return
    result = close()
    if isawaitable(result):
        await result


def _coerce_response_json(response: object) -> dict[str, object]:
    if isinstance(response, dict):
        return response

    model_dump = getattr(response, "model_dump", None)
    if callable(model_dump):
        decoded = model_dump(mode="json")
        if isinstance(decoded, dict):
            return decoded

    raise RuntimeError("OpenAI Responses API returned a non-object payload.")


def _format_openai_error(exc: Exception) -> str:
    if isinstance(exc, APIStatusError):
        prefix = f"OpenAI Responses request failed with {exc.status_code}"
        message = _extract_error_message(exc.body)
        return prefix if message is None else f"{prefix}: {message}"

    message = str(exc)
    return message or exc.__class__.__name__


def _extract_error_message(body: object) -> str | None:
    if not isinstance(body, dict):
        return None

    error = body.get("error")
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str) and message:
            return message

    message = body.get("message")
    if isinstance(message, str) and message:
        return message
    return None


def _string_or_none(value: object) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _openrouter_extra_body(base_url: str | None) -> dict[str, Any] | None:
    """Return the OpenRouter-specific request body tweak, or None.

    OpenRouter only returns authoritative cost data in ``usage.cost`` when
    the caller sets ``usage.include = true`` in the request body.
    """
    if base_url is None:
        return None
    if OPENROUTER_URL_MARKER not in base_url:
        return None
    return {"usage": {"include": True}}

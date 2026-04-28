"""Host-side execution of PI prepared OpenAI Responses requests."""

from __future__ import annotations

import asyncio
import logging
from base64 import b64encode
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass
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
from agent_host.db import Session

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
        """Inline base64 image data for any image content blocks that store it
        externally. Returns the original request if nothing needed hydrating."""
        targets = list(_iter_image_hydration_targets(request.context_json))
        if not targets:
            return request

        # Fetch each unique (bucket, key) once, even if referenced multiple
        # times across messages, in parallel.
        unique_keys = list({(t.bucket, t.storage_key) for t in targets})
        fetched_bytes = await asyncio.gather(
            *(
                self._read_object_bytes(bucket=bucket, object_key=storage_key)
                for bucket, storage_key in unique_keys
            )
        )
        fetched_payloads = {
            cache_key: b64encode(payload).decode("ascii")
            for cache_key, payload in zip(unique_keys, fetched_bytes, strict=True)
        }

        hydrated_context_json = deepcopy(request.context_json)
        for target in targets:
            data = fetched_payloads[(target.bucket, target.storage_key)]
            target.apply(hydrated_context_json, data=data)

        return _replace_context_json(request, hydrated_context_json)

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
        model_id = _non_empty_string(provider_request.model_json.get("id"))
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
            # `Session.version_id` is non-null with FK ondelete=RESTRICT, so we
            # can attribute directly without a second round-trip.
            return CostAttribution(
                organization_id=session_record.organization_id,
                agent_id=session_record.agent_id,
                version_id=session_record.version_id,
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


@dataclass(frozen=True, slots=True)
class _ImageHydrationTarget:
    """One image content block whose base64 ``data`` field still needs filling."""

    message_index: int
    item_index: int
    bucket: str
    storage_key: str
    mime_type: str

    def apply(self, hydrated_context_json: dict, *, data: str) -> None:
        """Mutate the deep-copied context to inline this target's image data."""
        messages = hydrated_context_json.get("messages")
        if not isinstance(messages, list):
            raise RuntimeError(
                "Hydrated PI provider request is missing message content."
            )
        item = messages[self.message_index]["content"][self.item_index]
        item["data"] = data
        item["mimeType"] = self.mime_type


def _iter_image_hydration_targets(
    context_json: dict,
) -> Iterator[_ImageHydrationTarget]:
    """Yield every image content block in ``context_json`` that needs hydrating.

    A block needs hydrating when its ``type`` is ``image``, its ``data``
    field is empty, and it carries a ``(bucket, storageKey)`` reference to
    fetch from. Other content blocks (text, missing fields, malformed
    shapes) are silently skipped — the LLM call will simply not see them
    hydrated.
    """
    messages = context_json.get("messages")
    if not isinstance(messages, list):
        return
    for message_index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for item_index, item in enumerate(content):
            target = _build_image_hydration_target(message_index, item_index, item)
            if target is not None:
                yield target


def _build_image_hydration_target(
    message_index: int,
    item_index: int,
    item: object,
) -> _ImageHydrationTarget | None:
    """Return a hydration target for ``item``, or None if it doesn't need one."""
    if not isinstance(item, dict):
        return None
    if _non_empty_string(item.get("type")) != "image":
        return None
    if _non_empty_string(item.get("data")) is not None:
        return None
    mime_type = _non_empty_string(item.get("mimeType"))
    bucket = _non_empty_string(item.get("bucket"))
    storage_key = _non_empty_string(item.get("storageKey")) or _non_empty_string(
        item.get("storage_key")
    )
    if mime_type is None or bucket is None or storage_key is None:
        return None
    return _ImageHydrationTarget(
        message_index=message_index,
        item_index=item_index,
        bucket=bucket,
        storage_key=storage_key,
        mime_type=mime_type,
    )


def _non_empty_string(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _replace_context_json(
    request: PiPreparedProviderRequest | PiPreparedCompactionRequest,
    context_json: dict,
) -> PiPreparedProviderRequest | PiPreparedCompactionRequest:
    """Return a copy of ``request`` with its ``context_json`` swapped."""
    if isinstance(request, PiPreparedProviderRequest):
        return PiPreparedProviderRequest(
            model_json=request.model_json,
            context_json=context_json,
            options_json=request.options_json,
        )
    return PiPreparedCompactionRequest(
        model_json=request.model_json,
        context_json=context_json,
        options_json=request.options_json,
    )

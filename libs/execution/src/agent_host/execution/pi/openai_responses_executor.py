"""Host-side execution of PI prepared OpenAI Responses requests."""

from __future__ import annotations

from base64 import b64encode
from collections.abc import Callable
from copy import deepcopy
from inspect import isawaitable
from typing import Protocol

from openai import APIStatusError, AsyncOpenAI

from agent_host.contracts import (
    PiCompactionResult,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
)

from .openai_responses_mapper import (
    build_error_events,
    build_normalized_events,
    build_openai_responses_request,
)
from ..runtime.environment import SessionRuntimeEnvironmentResolver
from ..storage import ObjectStore

_OPENAI_API_KEY_NAME = "OPENAI_API_KEY"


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
    ) -> None:
        self._object_store = object_store
        self._runtime_environment_resolver = runtime_environment_resolver
        self._client_factory = client_factory
        self._timeout_seconds = timeout_seconds

    async def execute_prepared_provider_request(
        self,
        *,
        session_id: str,
        provider_request: PiPreparedProviderRequest,
    ) -> tuple[PiNormalizedAssistantEvent, ...]:
        """Run one prepared provider request and return normalized assistant events."""
        try:
            runtime_environment = (
                await self._runtime_environment_resolver.build_for_session(session_id)
            )
            return await self._execute_request(
                provider_request,
                runtime_environment=runtime_environment,
            )
        except Exception as exc:
            return build_error_events(_format_openai_error(exc))

    async def execute_prepared_compaction_request(
        self,
        *,
        session_id: str,
        compaction_request: PiPreparedCompactionRequest,
    ) -> PiCompactionResult:
        """Run one prepared compaction request and return the opaque result."""
        runtime_environment = (
            await self._runtime_environment_resolver.build_for_session(session_id)
        )
        response_json = await self._execute_raw_response_request(
            compaction_request,
            runtime_environment=runtime_environment,
        )
        return PiCompactionResult(result_json=response_json)

    async def _execute_request(
        self,
        provider_request: PiPreparedProviderRequest,
        *,
        runtime_environment: dict[str, str],
    ) -> tuple[PiNormalizedAssistantEvent, ...]:
        response_json = await self._execute_raw_response_request(
            provider_request,
            runtime_environment=runtime_environment,
        )
        return build_normalized_events(response_json)

    async def _execute_raw_response_request(
        self,
        provider_request: PiPreparedProviderRequest | PiPreparedCompactionRequest,
        *,
        runtime_environment: dict[str, str],
    ) -> dict[str, object]:
        model_json = provider_request.model_json
        api = model_json.get("api")
        if api != "openai-responses":
            raise RuntimeError(
                "Host-side PI provider execution currently supports only "
                f"api 'openai-responses', got {api!r}."
            )

        api_key = runtime_environment.get(_OPENAI_API_KEY_NAME)
        if api_key is None or not api_key:
            raise RuntimeError(
                f"{_OPENAI_API_KEY_NAME} is required for host-side PI provider execution."
            )

        request = build_openai_responses_request(
            await self._hydrate_image_inputs(provider_request)
        )
        client = self._build_client(api_key=api_key, base_url=request.base_url)
        try:
            response = await client.responses.create(
                **request.create_params,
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

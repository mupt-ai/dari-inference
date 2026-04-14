"""Host-side execution of PI prepared OpenAI Responses requests."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from inspect import isawaitable
from typing import Protocol

from openai import APIStatusError, AsyncOpenAI

from agent_host.contracts import (
    PiCompactionResult,
    PiNormalizedAssistantEvent,
    PiPreparedCompactionRequest,
    PiPreparedProviderRequest,
    PiSessionExecutionState,
)

from .pi_openai_responses_mapper import (
    build_error_events,
    build_normalized_events,
    build_openai_responses_request,
)
from .runtime_environment import SessionRuntimeEnvironmentResolver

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
        runtime_environment_resolver: SessionRuntimeEnvironmentResolver,
        client_factory: Callable[..., _OpenAIClient] | None = None,
        timeout_seconds: float = 1800,
    ) -> None:
        self._runtime_environment_resolver = runtime_environment_resolver
        self._client_factory = client_factory
        self._timeout_seconds = timeout_seconds

    async def complete_provider_response(
        self,
        state: PiSessionExecutionState,
    ) -> PiSessionExecutionState:
        """Backward-compatible wrapper for the legacy Python step runner."""
        provider_request = state.pi_turn_state.pending_provider_request
        if provider_request is None:
            raise RuntimeError(
                "No pending PI provider request is available to execute."
            )

        events = await self.execute_prepared_provider_request(
            session_id=state.session_id,
            provider_request=provider_request,
        )
        return replace(
            state,
            pi_turn_state=replace(
                state.pi_turn_state,
                pi_next_command_json={"type": "complete_provider_response"},
                pending_provider_request=None,
                pending_provider_response_events=events,
            ),
        )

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

        request = build_openai_responses_request(provider_request)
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

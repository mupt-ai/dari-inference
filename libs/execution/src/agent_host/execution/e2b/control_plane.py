"""E2B-specific execution backend control-plane validation."""

from __future__ import annotations

import asyncio

from e2b import Sandbox, exceptions as e2b_exceptions

from agent_host.application import (
    ExecutionBackendControlPlane,
    ExecutionBackendPlatformError,
    ExecutionBackendValidationError,
    OrganizationCredentialNotFoundError,
)
from agent_host.contracts import (
    CreateExecutionBackendRequest,
    E2BExecutionBackendConfig,
)
from agent_host.domain import ExecutionBackendProvider

from ..organization_credentials import OrganizationCredentialResolver


class DefaultExecutionBackendControlPlane(ExecutionBackendControlPlane):
    """Validate supported execution backends for the current environment."""

    def __init__(
        self,
        *,
        credential_resolver: OrganizationCredentialResolver,
        e2b_template: str | None,
    ) -> None:
        self._credential_resolver = credential_resolver
        self._e2b_template = e2b_template

    async def validate_create_request(
        self,
        organization_id: str,
        request: CreateExecutionBackendRequest,
    ) -> None:
        if request.provider is not ExecutionBackendProvider.E2B:
            raise ExecutionBackendValidationError(
                f"Execution backend provider {request.provider.value!r} is not supported yet."
            )
        if not isinstance(request.config, E2BExecutionBackendConfig):
            raise ExecutionBackendValidationError(
                "Execution backend config must match the selected provider."
            )

        try:
            credential = await self._credential_resolver.resolve_one(
                organization_id,
                request.config.api_key_credential_name,
                touch_last_used=False,
            )
        except (OrganizationCredentialNotFoundError, ValueError) as exc:
            raise ExecutionBackendValidationError(str(exc)) from exc
        except Exception as exc:
            raise ExecutionBackendPlatformError(
                "Failed to resolve the referenced organization credential."
            ) from exc

        try:
            await asyncio.to_thread(_validate_e2b_api_key, credential.value)
        except Exception as exc:
            raise _classify_e2b_validation_exception(exc) from exc

    def validate_publish_selection(
        self,
        *,
        provider: ExecutionBackendProvider,
    ) -> None:
        if provider is not ExecutionBackendProvider.E2B:
            raise ExecutionBackendValidationError(
                f"Execution backend provider {provider.value!r} is not supported yet."
            )


def _classify_e2b_validation_exception(exc: Exception) -> Exception:
    status_code = _extract_status_code(exc)
    if isinstance(exc, e2b_exceptions.AuthenticationException) or status_code in {
        401,
        403,
    }:
        return ExecutionBackendValidationError(
            "E2B rejected the referenced credential."
        )
    if (
        isinstance(
            exc,
            (
                e2b_exceptions.RateLimitException,
                e2b_exceptions.TimeoutException,
            ),
        )
        or status_code == 429
        or (status_code is not None and status_code >= 500)
    ):
        return ExecutionBackendPlatformError(
            "E2B is unavailable while validating this credential."
        )
    return ExecutionBackendPlatformError(
        "Failed to validate the referenced E2B credential."
    )


def _validate_e2b_api_key(api_key: str) -> None:
    Sandbox.list(limit=1, api_key=api_key).next_items()


def _extract_status_code(exc: Exception) -> int | None:
    status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int):
        return status_code

    response = getattr(exc, "response", None)
    if response is None:
        return None

    response_status_code = getattr(response, "status_code", None)
    if isinstance(response_status_code, int):
        return response_status_code
    return None

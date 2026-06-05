"""Routing core error types."""

from __future__ import annotations


class UnsupportedRequestFieldError(ValueError):
    """Raised when a public request uses a field outside the current policy."""

    def __init__(
        self,
        field: str,
        message: str,
        *,
        code: str = "unsupported_field",
    ) -> None:
        super().__init__(message)
        self.field = field
        self.message = message
        self.code = code


class RequestLimitError(ValueError):
    """Raised when a public request exceeds configured size limits."""

    def __init__(
        self,
        field: str | None,
        message: str,
        *,
        code: str = "request_too_large",
    ) -> None:
        super().__init__(message)
        self.field = field
        self.message = message
        self.code = code


class RouteSelectionError(ValueError):
    """Raised when a request cannot produce a valid route decision."""

    def __init__(
        self,
        message: str,
        *,
        param: str = "routing.candidate_models",
        code: str = "invalid_routing_request",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.param = param
        self.code = code

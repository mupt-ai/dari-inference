"""Execution backend domain types."""

from __future__ import annotations

from enum import StrEnum


class ExecutionBackendProvider(StrEnum):
    """Supported execution backend providers."""

    E2B = "e2b"
    DAYTONA = "daytona"
    MODAL = "modal"

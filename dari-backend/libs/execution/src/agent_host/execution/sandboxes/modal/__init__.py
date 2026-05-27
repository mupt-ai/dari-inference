"""Modal-specific execution backend implementation."""

from __future__ import annotations

from typing import Any

from .constants import DEFAULT_MODAL_PRICING, ModalPricing
from .costs import ModalSandboxCostBreakdown, compute_modal_sandbox_cost

__all__ = [
    "DEFAULT_MODAL_PRICING",
    "MODAL_TOKEN_CREDENTIAL_NAME",
    "ModalPricing",
    "ModalPreparedRuntimeBuilder",
    "ModalRuntimeSandbox",
    "ModalRuntimeSandboxProvider",
    "ModalSandboxCostBreakdown",
    "ModalSessionSandboxBackend",
    "ModalTokenCredentials",
    "compute_modal_sandbox_cost",
    "parse_modal_token_credentials",
]


def __getattr__(name: str) -> Any:
    if name == "ModalPreparedRuntimeBuilder":
        from .prepared_runtime import ModalPreparedRuntimeBuilder

        return ModalPreparedRuntimeBuilder
    if name in {"ModalRuntimeSandbox", "ModalRuntimeSandboxProvider"}:
        from .sandbox import ModalRuntimeSandbox, ModalRuntimeSandboxProvider

        return {
            "ModalRuntimeSandbox": ModalRuntimeSandbox,
            "ModalRuntimeSandboxProvider": ModalRuntimeSandboxProvider,
        }[name]
    if name == "ModalSessionSandboxBackend":
        from .session_backend import ModalSessionSandboxBackend

        return ModalSessionSandboxBackend
    if name in {
        "MODAL_TOKEN_CREDENTIAL_NAME",
        "ModalTokenCredentials",
        "parse_modal_token_credentials",
    }:
        from .credentials import (
            MODAL_TOKEN_CREDENTIAL_NAME,
            ModalTokenCredentials,
            parse_modal_token_credentials,
        )

        return {
            "MODAL_TOKEN_CREDENTIAL_NAME": MODAL_TOKEN_CREDENTIAL_NAME,
            "ModalTokenCredentials": ModalTokenCredentials,
            "parse_modal_token_credentials": parse_modal_token_credentials,
        }[name]
    raise AttributeError(name)

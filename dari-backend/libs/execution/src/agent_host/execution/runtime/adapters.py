"""Runtime adapter interfaces."""

from __future__ import annotations

from typing import Protocol

from agent_host.contracts import (
    PreparedSessionExecution,
    RuntimeAdvanceRequest,
    RuntimeAdvanceResult,
)


class RuntimeAdapter(Protocol):
    """Advance one prepared session through a concrete sandbox runtime."""

    async def advance(
        self,
        *,
        prepared: PreparedSessionExecution,
        request: RuntimeAdvanceRequest,
    ) -> RuntimeAdvanceResult:
        """Advance the runtime to the next generic boundary action."""
        ...


class RuntimeAdapterRegistry:
    """Resolve runtime adapters by manifest harness kind."""

    def __init__(self, adapters: dict[str, RuntimeAdapter]) -> None:
        self._adapters = dict(adapters)

    def get(self, harness_kind: str) -> RuntimeAdapter:
        adapter = self._adapters.get(harness_kind)
        if adapter is None:
            raise RuntimeError(f"Runtime harness {harness_kind!r} is not configured.")
        return adapter

"""A CostTracker that records nothing. Used in tests and local setups."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .events import CostAttribution


class NoopCostTracker:
    """Cost tracker that swallows every record call."""

    async def record_openrouter_llm_call(
        self,
        *,
        attribution: CostAttribution,
        response_json: dict[str, Any] | None,
        model_id: str | None,
        managed: bool,
        started_at: datetime | None = None,
        ended_at: datetime | None = None,
    ) -> str | None:
        del attribution, response_json, model_id, managed, started_at, ended_at
        return None

    async def record_e2b_sandbox_runtime(
        self,
        *,
        attribution: CostAttribution,
        sandbox_id: str | None,
        cpu_count: int | None,
        memory_mb: int | None,
        started_at: datetime,
        ended_at: datetime,
        managed: bool,
        metadata_json: dict[str, Any] | None = None,
    ) -> str | None:
        del (
            attribution,
            sandbox_id,
            cpu_count,
            memory_mb,
            started_at,
            ended_at,
            managed,
            metadata_json,
        )
        return None

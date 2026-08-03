"""Value objects describing one recorded unit of cost."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from agent_host.db import (
    COST_EVENT_KIND_E2B_SANDBOX_RUNTIME,
    COST_EVENT_KIND_LLM_CALL,
    COST_EVENT_KIND_MODAL_SANDBOX_RUNTIME,
)


class CostEventProvider(StrEnum):
    """Built-in provider slugs used by first-party cost producers."""

    FIREWORKS = "fireworks"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    E2B = "e2b"
    MODAL = "modal"
    DARI = "dari"


class CostEventKind(StrEnum):
    """The fine-grained unit of cost being recorded.

    Values are stored verbatim in ``cost_events.event_kind``; renaming one
    requires a data migration for existing rows.
    """

    LLM_CALL = COST_EVENT_KIND_LLM_CALL
    E2B_SANDBOX_RUNTIME = COST_EVENT_KIND_E2B_SANDBOX_RUNTIME
    MODAL_SANDBOX_RUNTIME = COST_EVENT_KIND_MODAL_SANDBOX_RUNTIME


@dataclass(frozen=True, slots=True)
class CostAttribution:
    """Durable references needed to bill a cost event back to an org/session."""

    organization_id: str
    agent_id: str | None = None
    version_id: str | None = None
    session_id: str | None = None
    message_id: str | None = None


@dataclass(frozen=True, slots=True)
class CostEvent:
    """One granular cost row. Mirrors the `cost_events` table."""

    attribution: CostAttribution
    kind: CostEventKind
    provider: str
    total_cost_usd: Decimal
    managed: bool = True
    provider_request_id: str | None = None
    model: str | None = None
    input_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    output_tokens: int | None = None
    input_cost_usd: Decimal | None = None
    cached_input_cost_usd: Decimal | None = None
    reasoning_cost_usd: Decimal | None = None
    output_cost_usd: Decimal | None = None
    cpu_count: int | None = None
    memory_mb: int | None = None
    duration_ms: int | None = None
    vcpu_cost_usd: Decimal | None = None
    memory_cost_usd: Decimal | None = None
    started_at: datetime | None = None
    ended_at: datetime | None = None
    metadata_json: dict[str, Any] = field(default_factory=dict)

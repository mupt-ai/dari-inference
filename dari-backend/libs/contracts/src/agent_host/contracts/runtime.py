"""Runtime cost metadata shared with cost tracking."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RuntimeLlmCost:
    """Safe provider cost metadata returned by external provider execution."""

    provider: str
    model: str
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    total_cost_usd: str
    started_at: str
    ended_at: str
    provider_request_id: str | None = None
    input_cost_usd: str | None = None
    cached_input_cost_usd: str | None = None
    reasoning_cost_usd: str | None = None
    output_cost_usd: str | None = None
    metadata_json: dict | None = None
    managed: bool = True


__all__ = ["RuntimeLlmCost"]

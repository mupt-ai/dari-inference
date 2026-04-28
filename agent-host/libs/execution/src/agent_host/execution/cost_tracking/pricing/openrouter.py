"""Extract precise usage and cost from an OpenRouter response payload.

OpenRouter piggy-backs on the OpenAI Responses API shape but adds
``usage.cost`` (and ``usage.cost_details``) when the request sent
``usage: {"include": true}``. This module pulls those fields out in a shape
independent of the upstream SDK so the tracker layer never imports
provider SDKs directly.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .._coercion import as_decimal, dict_or_empty, int_or_zero, non_empty_string


@dataclass(frozen=True, slots=True)
class OpenRouterCostBreakdown:
    """One OpenRouter response parsed into billable units."""

    provider_request_id: str | None
    model: str | None
    total_cost_usd: Decimal
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int
    input_cost_usd: Decimal | None
    cached_input_cost_usd: Decimal | None
    reasoning_cost_usd: Decimal | None
    output_cost_usd: Decimal | None


def extract_openrouter_cost(
    response_json: dict[str, Any] | None,
    *,
    model_id: str | None = None,
) -> OpenRouterCostBreakdown | None:
    """Return the parsed cost for one OpenRouter response, or ``None``.

    Returns ``None`` when the payload is missing (error path) or when
    ``usage.cost`` is absent — the latter happens on non-OpenRouter providers
    and when the caller forgot to set ``usage.include``. The tracker treats
    both as "nothing to record" so cost tracking never blocks a successful
    model turn.
    """
    if not isinstance(response_json, dict):
        return None
    usage = dict_or_empty(response_json.get("usage"))
    total_cost = as_decimal(usage.get("cost"))
    if total_cost is None:
        return None

    tokens = _extract_token_counts(usage)
    component_costs = _extract_component_costs(dict_or_empty(usage.get("cost_details")))

    return OpenRouterCostBreakdown(
        provider_request_id=non_empty_string(response_json.get("id")),
        model=non_empty_string(response_json.get("model")) or model_id,
        total_cost_usd=total_cost,
        input_tokens=tokens.input_tokens,
        cached_input_tokens=tokens.cached_input_tokens,
        reasoning_tokens=tokens.reasoning_tokens,
        output_tokens=tokens.output_tokens,
        input_cost_usd=component_costs.input_cost_usd,
        cached_input_cost_usd=component_costs.cached_input_cost_usd,
        reasoning_cost_usd=component_costs.reasoning_cost_usd,
        output_cost_usd=component_costs.output_cost_usd,
    )


@dataclass(frozen=True, slots=True)
class _TokenCounts:
    input_tokens: int
    cached_input_tokens: int
    reasoning_tokens: int
    output_tokens: int


def _extract_token_counts(usage: dict[str, Any]) -> _TokenCounts:
    """Pull token counts from either the Responses or Completions shape.

    OpenAI Responses uses ``input_tokens`` / ``input_tokens_details``; the
    OpenRouter completions mirror uses ``prompt_tokens`` /
    ``prompt_tokens_details``. We accept either.
    """
    input_tokens = int_or_zero(usage.get("input_tokens")) or int_or_zero(
        usage.get("prompt_tokens")
    )
    output_tokens = int_or_zero(usage.get("output_tokens")) or int_or_zero(
        usage.get("completion_tokens")
    )
    input_details = dict_or_empty(
        usage.get("input_tokens_details") or usage.get("prompt_tokens_details")
    )
    output_details = dict_or_empty(
        usage.get("output_tokens_details") or usage.get("completion_tokens_details")
    )
    return _TokenCounts(
        input_tokens=input_tokens,
        cached_input_tokens=int_or_zero(input_details.get("cached_tokens")),
        reasoning_tokens=int_or_zero(output_details.get("reasoning_tokens")),
        output_tokens=output_tokens,
    )


@dataclass(frozen=True, slots=True)
class _ComponentCosts:
    input_cost_usd: Decimal | None
    cached_input_cost_usd: Decimal | None
    reasoning_cost_usd: Decimal | None
    output_cost_usd: Decimal | None


def _extract_component_costs(cost_details: dict[str, Any]) -> _ComponentCosts:
    """Resolve per-component USD costs across OpenRouter's three shapes.

    OpenRouter exposes prompt/completion cost in three places depending on
    the upstream provider: ``cost_details.{prompt,completion}_cost`` (direct),
    ``cost_details.upstream_inference_{prompt,completions}_cost.usd``
    (per-provider passthrough), and ``cost_details.upstream_inference_cost``
    (legacy aggregate). We prefer the most specific.
    """
    upstream_inference = dict_or_empty(cost_details.get("upstream_inference_cost"))
    upstream_prompt = dict_or_empty(cost_details.get("upstream_inference_prompt_cost"))
    upstream_completion = dict_or_empty(
        cost_details.get("upstream_inference_completions_cost")
    )

    return _ComponentCosts(
        input_cost_usd=(
            as_decimal(cost_details.get("prompt_cost"))
            or as_decimal(upstream_prompt.get("usd"))
            or as_decimal(upstream_inference.get("prompt_usd"))
        ),
        output_cost_usd=(
            as_decimal(cost_details.get("completion_cost"))
            or as_decimal(upstream_completion.get("usd"))
            or as_decimal(upstream_inference.get("completion_usd"))
        ),
        cached_input_cost_usd=as_decimal(cost_details.get("cached_prompt_cost")),
        reasoning_cost_usd=as_decimal(cost_details.get("reasoning_cost")),
    )

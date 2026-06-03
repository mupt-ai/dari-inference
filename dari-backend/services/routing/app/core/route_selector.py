"""Select direct execution or routing-model execution for a request."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.core.errors import RouteSelectionError
from app.schemas.routing import NormalizedRoutingRequest

RouteKind = Literal["direct", "routing_model"]


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """Initial route decision before provider execution."""

    kind: RouteKind
    requested_model: str
    selected_model: str | None
    candidate_models: tuple[str, ...] = ()


def select_route(request: NormalizedRoutingRequest) -> RouteDecision:
    """Select direct execution unless the request explicitly asks for routing."""
    if request.requested_model == "dari/router" or request.routing.router_model:
        if not request.routing.candidate_models:
            raise RouteSelectionError(
                "Routing-model requests require `routing.candidate_models`."
            )
        return RouteDecision(
            kind="routing_model",
            requested_model=request.requested_model,
            selected_model=None,
            candidate_models=request.routing.candidate_models,
        )

    return RouteDecision(
        kind="direct",
        requested_model=request.requested_model,
        selected_model=request.requested_model,
    )

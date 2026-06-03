"""Select direct execution or routing-model execution for a request."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.core.errors import RouteSelectionError
from app.core.model_registry import ResolvedModel, resolve_public_model
from app.schemas.routing import NormalizedRoutingRequest

RouteKind = Literal["direct", "routing_model"]


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """Initial route decision before provider execution."""

    kind: RouteKind
    requested_model: str
    selected_model: str | None
    resolved_model: ResolvedModel | None = None
    candidate_models: tuple[str, ...] = ()


def select_route(request: NormalizedRoutingRequest) -> RouteDecision:
    """Select direct execution unless the request explicitly asks for routing."""
    if request.requested_model == "dari/router" or request.routing.router_model:
        if not request.routing.candidate_models:
            raise RouteSelectionError(
                "Routing-model requests require `routing.candidate_models`."
            )
        for index, model_id in enumerate(request.routing.candidate_models):
            resolve_public_model(model_id, param=f"routing.candidate_models[{index}]")
        return RouteDecision(
            kind="routing_model",
            requested_model=request.requested_model,
            selected_model=None,
            candidate_models=request.routing.candidate_models,
        )

    resolved_model = resolve_public_model(request.requested_model)
    return RouteDecision(
        kind="direct",
        requested_model=request.requested_model,
        selected_model=resolved_model.public_id,
        resolved_model=resolved_model,
    )

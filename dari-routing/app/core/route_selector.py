"""Select direct execution or routing-model execution for a request."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.core.errors import RouteSelectionError
from app.core.model_registry import ResolvedModel, resolve_public_model
from app.core.routing_models import VirtualRoutingModel, resolve_virtual_routing_model
from app.schemas.routing import NormalizedRoutingRequest

RouteKind = Literal["direct", "routing_model"]


@dataclass(frozen=True, slots=True)
class RouteDecision:
    """Initial route decision before provider execution."""

    kind: RouteKind
    requested_model: str
    selected_model: str | None
    resolved_model: ResolvedModel | None = None
    virtual_routing_model: VirtualRoutingModel | None = None
    candidate_models: tuple[ResolvedModel, ...] = ()


def select_route(request: NormalizedRoutingRequest) -> RouteDecision:
    """Select direct execution unless the request explicitly asks for routing."""
    virtual_routing_model = resolve_virtual_routing_model(request.requested_model)
    if virtual_routing_model is not None:
        if not request.routing.candidate_models:
            raise RouteSelectionError(
                "Routing-model requests require `routing.candidate_models`."
            )
        candidate_models = tuple(
            resolve_public_model(
                model_id,
                param=f"routing.candidate_models[{index}]",
            )
            for index, model_id in enumerate(request.routing.candidate_models)
        )
        return RouteDecision(
            kind="routing_model",
            requested_model=request.requested_model,
            selected_model=None,
            virtual_routing_model=virtual_routing_model,
            candidate_models=candidate_models,
        )

    if request.routing.present:
        raise RouteSelectionError(
            "`routing` is valid only when `model` is a Dari virtual routing model.",
            param="routing",
        )

    resolved_model = resolve_public_model(request.requested_model)
    return RouteDecision(
        kind="direct",
        requested_model=request.requested_model,
        selected_model=resolved_model.public_id,
        resolved_model=resolved_model,
    )

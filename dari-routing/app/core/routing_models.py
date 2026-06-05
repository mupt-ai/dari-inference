"""Dari-owned virtual routing model registry."""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.openai_models import ModelInfo, ModelPricing


@dataclass(frozen=True, slots=True)
class VirtualRoutingModel:
    """A public Dari routing slug backed by an internal selector model."""

    public_id: str
    name: str
    selector_model: str
    description: str


_VIRTUAL_ROUTING_MODELS: tuple[VirtualRoutingModel, ...] = (
    VirtualRoutingModel(
        public_id="dari/routing",
        name="Dari Routing",
        selector_model="openai/gpt-4.1-mini",
        description="Default Dari model-routing selector.",
    ),
)

_VIRTUAL_ROUTING_MODELS_BY_ID = {
    model.public_id: model for model in _VIRTUAL_ROUTING_MODELS
}


def list_virtual_routing_model_infos() -> list[ModelInfo]:
    """Return public model-list entries for Dari-owned virtual routers."""
    return [
        ModelInfo(
            id=model.public_id,
            object="model",
            owned_by="dari",
            name=model.name,
            provider="dari",
            model_id=model.public_id.removeprefix("dari/"),
            api="dari-routing",
            input=["text"],
            reasoning=False,
            reasoning_levels=["off"],
            context_window=0,
            max_tokens=0,
            pricing=ModelPricing(
                input=0,
                output=0,
                cache_read=0,
                cache_write=0,
            ),
        )
        for model in _VIRTUAL_ROUTING_MODELS
    ]


def resolve_virtual_routing_model(model_id: str) -> VirtualRoutingModel | None:
    """Resolve a public Dari virtual routing slug, if one exists."""
    return _VIRTUAL_ROUTING_MODELS_BY_ID.get(model_id)

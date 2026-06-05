"""OpenAI-compatible model listing routes."""

from __future__ import annotations

from fastapi import APIRouter

from app.core.model_registry import list_public_models
from app.core.routing_models import list_virtual_routing_model_infos
from app.schemas.openai_models import ModelListResponse

router = APIRouter(tags=["models"])


@router.get("/models", response_model=ModelListResponse)
async def get_models() -> ModelListResponse:
    """Return public Pi-style model slugs supported by the routing MVP."""
    return ModelListResponse(
        data=[
            *list_virtual_routing_model_infos(),
            *list_public_models(),
        ]
    )

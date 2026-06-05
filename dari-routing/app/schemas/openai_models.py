"""OpenAI-compatible model listing schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

ReasoningLevel = Literal["off", "minimal", "low", "medium", "high", "xhigh"]


class ModelPricing(BaseModel):
    """Per-million-token model pricing metadata."""

    input: float
    output: float
    cache_read: float
    cache_write: float


class ModelInfo(BaseModel):
    """One model entry in an OpenAI-compatible model list."""

    id: str
    object: Literal["model"]
    owned_by: str
    name: str
    provider: str
    model_id: str
    api: str
    input: list[Literal["text", "image"]]
    reasoning: bool
    reasoning_levels: list[ReasoningLevel]
    context_window: int
    max_tokens: int
    pricing: ModelPricing


class ModelListResponse(BaseModel):
    """OpenAI-compatible model list response."""

    object: Literal["list"] = "list"
    data: list[ModelInfo]

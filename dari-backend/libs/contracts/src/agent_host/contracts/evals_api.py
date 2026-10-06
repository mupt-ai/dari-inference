"""Eval scorecard API contracts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .reasoning_api import ReasoningEffort

EVAL_NAME_MAX_CHARS = 120
EVAL_DESCRIPTION_MAX_CHARS = 2_000
EVAL_DEFAULT_MIN_SCORE = 0.0
EVAL_DEFAULT_MAX_SCORE = 100.0
EVAL_SCORE_MODEL_ID_MAX_CHARS = 200
EVAL_SCORE_NOTES_MAX_CHARS = 2_000
EVAL_SCORE_ROWS_MAX_COUNT = 5_000


class EvalScorePayload(BaseModel):
    """One model score in an eval scorecard mutation."""

    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=EVAL_SCORE_MODEL_ID_MAX_CHARS)
    score: float = Field(allow_inf_nan=False)
    notes: str | None = Field(default=None, max_length=EVAL_SCORE_NOTES_MAX_CHARS)
    thinking_level: ReasoningEffort | None = None
    metadata_json: dict[str, object] = Field(default_factory=dict)

    @field_validator("score", mode="before")
    @classmethod
    def validate_score_type(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Eval score must be a number, not a boolean.")
        return value


class _EvalScoreRangePayload(BaseModel):
    min_score: float = Field(default=EVAL_DEFAULT_MIN_SCORE, allow_inf_nan=False)
    max_score: float = Field(default=EVAL_DEFAULT_MAX_SCORE, allow_inf_nan=False)

    @field_validator("min_score", "max_score", mode="before")
    @classmethod
    def validate_score_range_type(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Eval score range values must be numbers, not booleans.")
        return value

    @model_validator(mode="after")
    def validate_score_range(self) -> Self:
        if self.min_score >= self.max_score:
            raise ValueError("Eval min_score must be less than max_score.")
        return self


class CreateEvalPayload(_EvalScoreRangePayload):
    """Create an organization-owned eval scorecard."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=EVAL_NAME_MAX_CHARS)
    description: str | None = Field(default=None, max_length=EVAL_DESCRIPTION_MAX_CHARS)
    scores: list[EvalScorePayload] = Field(
        default_factory=list,
        max_length=EVAL_SCORE_ROWS_MAX_COUNT,
    )

    @field_validator("scores")
    @classmethod
    def validate_unique_model_ids(
        cls, value: list[EvalScorePayload]
    ) -> list[EvalScorePayload]:
        _require_unique_score_model_ids(value)
        return value


class UpdateEvalPayload(_EvalScoreRangePayload):
    """Update eval scorecard metadata."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=EVAL_NAME_MAX_CHARS)
    description: str | None = Field(default=None, max_length=EVAL_DESCRIPTION_MAX_CHARS)
    min_score: float = Field(allow_inf_nan=False)
    max_score: float = Field(allow_inf_nan=False)


class SetEvalScoresPayload(BaseModel):
    """Replace or append score rows for one eval."""

    model_config = ConfigDict(extra="forbid")

    scores: list[EvalScorePayload] = Field(max_length=EVAL_SCORE_ROWS_MAX_COUNT)

    @field_validator("scores")
    @classmethod
    def validate_unique_model_ids(
        cls, value: list[EvalScorePayload]
    ) -> list[EvalScorePayload]:
        _require_unique_score_model_ids(value)
        return value


class EvalScoreResponseBody(BaseModel):
    """One model score in an eval scorecard response."""

    id: str
    row_index: int
    model_id: str
    score: float
    notes: str | None
    thinking_level: ReasoningEffort | None = None
    metadata_json: dict[str, object]
    created_at: datetime


class EvalModelSummaryResponseBody(BaseModel):
    """One scored model and the thinking levels it was scored at."""

    model_id: str
    thinking_levels: list[ReasoningEffort]


class EvalPickResponseBody(BaseModel):
    """A standout score: the best score, the lowest cost per task, or both."""

    model_id: str
    thinking_level: ReasoningEffort | None = None
    score: float
    cost_per_task_usd: float | None
    roles: list[Literal["lowest_cost", "best_score"]]


class EvalSummaryResponseBody(BaseModel):
    """List item for one eval scorecard."""

    id: str
    name: str
    description: str | None
    min_score: float
    max_score: float
    source_name: str | None
    source_url: str | None
    organization_id: str | None
    created_by_user_id: str | None
    row_count: int
    models: list[EvalModelSummaryResponseBody]
    picks: list[EvalPickResponseBody]
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class EvalResponseBody(EvalSummaryResponseBody):
    """Detailed eval scorecard response."""

    scores: list[EvalScoreResponseBody]


class EvalsResponseBody(BaseModel):
    """Eval scorecards visible to one organization."""

    evals: list[EvalSummaryResponseBody]


class EvalScorePreviewInputsPayload(BaseModel):
    """Models whose thinking-level aliases should match production routing."""

    model_config = ConfigDict(extra="forbid")

    model_ids: list[str] = Field(max_length=100)

    @field_validator("model_ids")
    @classmethod
    def validate_model_ids(cls, value: list[str]) -> list[str]:
        normalized = [model_id.strip() for model_id in value]
        if any(not model_id for model_id in normalized):
            raise ValueError("Preview model_ids cannot contain blank values.")
        if any(
            len(model_id) > EVAL_SCORE_MODEL_ID_MAX_CHARS for model_id in normalized
        ):
            raise ValueError("Preview model_ids contain an overlong value.")
        if len(set(normalized)) != len(normalized):
            raise ValueError("Preview model_ids must be unique.")
        return normalized


class EvalImputationScoreResponseBody(BaseModel):
    model_id: str
    score: float
    thinking_level: ReasoningEffort | None


class EvalImputationCardResponseBody(BaseModel):
    id: str
    min_score: float
    max_score: float
    scores: list[EvalImputationScoreResponseBody]


class EvalScorePreviewInputsResponseBody(BaseModel):
    """Visible scorecards and production-equivalent hidden calibration inputs."""

    evals: list[EvalResponseBody]
    imputation_reference_evals: list[EvalImputationCardResponseBody]


def _require_unique_score_model_ids(scores: Sequence[EvalScorePayload]) -> None:
    seen: set[tuple[str, str | None]] = set()
    for score in scores:
        model_id = score.model_id.strip()
        if not model_id:
            continue
        key = (model_id, score.thinking_level)
        if key in seen:
            suffix = (
                ""
                if score.thinking_level is None
                else f" at thinking_level {score.thinking_level!r}"
            )
            raise ValueError(f"Duplicate score row for model_id {model_id!r}{suffix}.")
        seen.add(key)

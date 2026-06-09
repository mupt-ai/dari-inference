"""Eval scorecard API contracts."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

EvalVisibility = Literal["global", "organization"]
EvalSourceKind = Literal["dari_curated", "user_upload"]

EVAL_NAME_MAX_CHARS = 120
EVAL_DESCRIPTION_MAX_CHARS = 2_000
EVAL_METRIC_NAME_MAX_CHARS = 80
EVAL_METRIC_UNIT_MAX_CHARS = 40
EVAL_SCORE_MODEL_ID_MAX_CHARS = 200
EVAL_SCORE_NOTES_MAX_CHARS = 2_000
EVAL_SCORE_ROWS_MAX_COUNT = 5_000


class EvalScorePayload(BaseModel):
    """One model score in an eval scorecard mutation."""

    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=EVAL_SCORE_MODEL_ID_MAX_CHARS)
    score: float = Field(allow_inf_nan=False)
    notes: str | None = Field(default=None, max_length=EVAL_SCORE_NOTES_MAX_CHARS)
    metadata_json: dict[str, object] = Field(default_factory=dict)

    @field_validator("score", mode="before")
    @classmethod
    def validate_score_type(cls, value: object) -> object:
        if isinstance(value, bool):
            raise ValueError("Eval score must be a number, not a boolean.")
        return value


class CreateEvalPayload(BaseModel):
    """Create an organization-owned eval scorecard."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=EVAL_NAME_MAX_CHARS)
    description: str | None = Field(default=None, max_length=EVAL_DESCRIPTION_MAX_CHARS)
    metric_name: str = Field(min_length=1, max_length=EVAL_METRIC_NAME_MAX_CHARS)
    metric_unit: str | None = Field(default=None, max_length=EVAL_METRIC_UNIT_MAX_CHARS)
    higher_is_better: bool = True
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


class UpdateEvalPayload(BaseModel):
    """Update eval scorecard metadata."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=EVAL_NAME_MAX_CHARS)
    description: str | None = Field(default=None, max_length=EVAL_DESCRIPTION_MAX_CHARS)
    metric_name: str = Field(min_length=1, max_length=EVAL_METRIC_NAME_MAX_CHARS)
    metric_unit: str | None = Field(default=None, max_length=EVAL_METRIC_UNIT_MAX_CHARS)
    higher_is_better: bool = True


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
    metadata_json: dict[str, object]
    created_at: datetime


class EvalSummaryResponseBody(BaseModel):
    """List item for one eval scorecard."""

    id: str
    name: str
    description: str | None
    metric_name: str
    metric_unit: str | None
    higher_is_better: bool
    visibility: EvalVisibility
    source_kind: EvalSourceKind
    organization_id: str | None
    created_by_user_id: str | None
    row_count: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class EvalResponseBody(EvalSummaryResponseBody):
    """Detailed eval scorecard response."""

    scores: list[EvalScoreResponseBody]


class EvalsResponseBody(BaseModel):
    """Eval scorecards visible to one organization."""

    evals: list[EvalSummaryResponseBody]


def _require_unique_score_model_ids(scores: Sequence[EvalScorePayload]) -> None:
    seen: set[str] = set()
    for score in scores:
        model_id = score.model_id.strip()
        if not model_id:
            continue
        if model_id in seen:
            raise ValueError(f"Duplicate score row for model_id {model_id!r}.")
        seen.add(model_id)

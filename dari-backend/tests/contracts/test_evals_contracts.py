from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_host.contracts import (
    EVAL_SCORE_ROWS_MAX_COUNT,
    CreateEvalPayload,
    SetEvalScoresPayload,
)


def test_create_eval_payload_accepts_model_scores_and_score_range() -> None:
    payload = CreateEvalPayload(
        name="SWE-bench Verified",
        description="Public benchmark scores.",
        min_score=0,
        max_score=100,
        scores=[
            {
                "model_id": "openai/gpt-5.5",
                "score": 87,
                "notes": "Strong public run.",
            }
        ],
    )

    assert payload.name == "SWE-bench Verified"
    assert payload.min_score == 0
    assert payload.max_score == 100
    assert payload.scores[0].model_id == "openai/gpt-5.5"
    assert payload.scores[0].score == 87


def test_eval_score_payload_rejects_invalid_scores_ranges_and_too_many_rows() -> None:
    with pytest.raises(ValidationError):
        CreateEvalPayload(
            name="Invalid",
            scores=[{"model_id": "openai/gpt-5.5", "score": float("nan")}],
        )

    with pytest.raises(ValidationError):
        CreateEvalPayload(
            name="Invalid",
            scores=[{"model_id": "openai/gpt-5.5", "score": True}],
        )

    with pytest.raises(ValidationError):
        CreateEvalPayload(name="Invalid", min_score=100, max_score=0)

    with pytest.raises(ValidationError):
        CreateEvalPayload(
            name="Invalid",
            scores=[
                {"model_id": "openai/gpt-5.5", "score": 87},
                {"model_id": " openai/gpt-5.5 ", "score": 88},
            ],
        )

    with pytest.raises(ValidationError):
        SetEvalScoresPayload(
            scores=[
                {"model_id": "openai/gpt-5.5", "score": 87}
                for _ in range(EVAL_SCORE_ROWS_MAX_COUNT + 1)
            ]
        )


def test_eval_mutation_payloads_reject_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CreateEvalPayload(
            name="SWE-bench Verified",
            metric="resolved",
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        CreateEvalPayload(
            name="SWE-bench Verified",
            scores=[
                {
                    "model_id": "openai/gpt-5.5",
                    "score": 87,
                    "model": "openai/gpt-5.5",
                }
            ],
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        SetEvalScoresPayload(
            scores=[{"model_id": "openai/gpt-5.5", "score": 87}],
            mode="append",
        )

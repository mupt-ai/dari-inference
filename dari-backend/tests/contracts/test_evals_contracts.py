from __future__ import annotations

import pytest
from pydantic import ValidationError

from agent_host.contracts import (
    EVAL_SCORE_ROWS_MAX_COUNT,
    CreateEvalPayload,
    SetEvalScoresPayload,
)


def test_create_eval_payload_accepts_model_scores() -> None:
    payload = CreateEvalPayload(
        name="SWE-bench Verified",
        description="Public benchmark scores.",
        metric_name="resolved",
        metric_unit="percent",
        scores=[
            {
                "model_id": "openai/gpt-5.5",
                "score": 87,
                "notes": "Strong public run.",
            }
        ],
    )

    assert payload.name == "SWE-bench Verified"
    assert payload.metric_unit == "percent"
    assert payload.scores[0].model_id == "openai/gpt-5.5"
    assert payload.scores[0].score == 87


def test_eval_score_payload_rejects_invalid_scores_and_too_many_rows() -> None:
    with pytest.raises(ValidationError):
        CreateEvalPayload(
            name="Invalid",
            metric_name="score",
            scores=[{"model_id": "openai/gpt-5.5", "score": float("nan")}],
        )

    with pytest.raises(ValidationError):
        CreateEvalPayload(
            name="Invalid",
            metric_name="score",
            scores=[{"model_id": "openai/gpt-5.5", "score": True}],
        )

    with pytest.raises(ValidationError):
        CreateEvalPayload(
            name="Invalid",
            metric_name="score",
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
            metric_name="resolved",
            metric="typo",
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        CreateEvalPayload(
            name="SWE-bench Verified",
            metric_name="resolved",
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

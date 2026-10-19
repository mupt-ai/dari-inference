from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Response
import pytest

from agent_host.application import (
    EvalDetail,
    EvalModelFilter,
    EvalModelSummary,
    EvalNotFoundError,
    EvalScoreSummary,
    EvalSummary,
    OrganizationAccessError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
)
from agent_host.contracts import (
    CreateEvalPayload,
    SetEvalScoresPayload,
    UpdateEvalPayload,
)
from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.evals import views as eval_views

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _org_context() -> OrganizationRouteAuthContext:
    return OrganizationRouteAuthContext(organization_id="org_123", user_id="user_123")


class FakeEvalService:
    def __init__(self, *, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc

    def __getattr__(self, name: str) -> Any:
        async def method(*args: Any, **kwargs: Any) -> Any:
            if self.exc is not None:
                raise self.exc
            return self.result

        return method


def _summary() -> EvalSummary:
    return EvalSummary(
        id="evl_123",
        name="SWE-bench Verified",
        description="Public benchmark scores.",
        min_score=0,
        max_score=100,
        source_name=None,
        source_url=None,
        organization_id="org_123",
        created_by_user_id="user_123",
        row_count=1,
        models=(EvalModelSummary(model_id="openai/gpt-5.5", thinking_levels=()),),
        picks=(),
        created_at=NOW,
        updated_at=NOW,
        deleted_at=None,
    )


def _detail() -> EvalDetail:
    summary = _summary()
    return EvalDetail(
        **asdict(summary),
        scores=(
            EvalScoreSummary(
                id="evr_123",
                row_index=0,
                model_id="openai/gpt-5.5",
                score=87.0,
                notes="Strong run.",
                thinking_level=None,
                metadata_json={},
                created_at=NOW,
            ),
        ),
    )


async def _assert_http(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_eval_views_translate_service_errors() -> None:
    create_payload = CreateEvalPayload(
        name="SWE-bench Verified",
        description="Public benchmark scores.",
        scores=[{"model_id": "openai/gpt-5.5", "score": 87}],
    )
    update_payload = UpdateEvalPayload(
        name="SWE-bench Verified",
        description=None,
        min_score=0,
        max_score=100,
    )
    scores_payload = SetEvalScoresPayload(
        scores=[{"model_id": "openai/gpt-5.5", "score": 87}]
    )

    route_cases: list[tuple[str, tuple[Any, ...], list[tuple[Exception, int]]]] = [
        (
            "list_evals",
            ([],),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "create_eval",
            (create_payload, Response()),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad eval"), 400),
            ],
        ),
        (
            "get_eval",
            ("evl_123",),
            [
                (OrganizationNotFoundError("missing"), 404),
                (EvalNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "update_eval",
            ("evl_123", update_payload),
            [
                (OrganizationNotFoundError("missing"), 404),
                (EvalNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad eval"), 400),
            ],
        ),
        (
            "delete_eval",
            ("evl_123",),
            [
                (OrganizationNotFoundError("missing"), 404),
                (EvalNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "replace_eval_scores",
            ("evl_123", scores_payload),
            [
                (OrganizationNotFoundError("missing"), 404),
                (EvalNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad score"), 400),
            ],
        ),
        (
            "append_eval_scores",
            ("evl_123", scores_payload),
            [
                (OrganizationNotFoundError("missing"), 404),
                (EvalNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad score"), 400),
            ],
        ),
    ]
    for view_name, args, branches in route_cases:
        view = getattr(eval_views, view_name)
        for exc, status_code in branches:
            await _assert_http(
                view(
                    *args,
                    session=object(),
                    org=_org_context(),
                    service=FakeEvalService(exc=exc),
                ),
                status_code,
            )


def test_parse_model_filter_only_treats_known_levels_as_a_suffix() -> None:
    parse = eval_views._parse_model_filter

    assert parse("anthropic/claude-fable-5") == EvalModelFilter(
        model_id="anthropic/claude-fable-5"
    )
    assert parse("anthropic/claude-fable-5:Medium, high") == EvalModelFilter(
        model_id="anthropic/claude-fable-5", thinking_levels=("medium", "high")
    )
    assert parse("ollama/llama3:8b") == EvalModelFilter(model_id="ollama/llama3:8b")

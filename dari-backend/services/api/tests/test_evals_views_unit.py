from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Response
import pytest

from agent_host.application import (
    EvalDetail,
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
from app.routes.v1.evals import views as eval_views

NOW = datetime(2026, 6, 1, tzinfo=UTC)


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


def _summary(*, deleted: bool = False) -> EvalSummary:
    return EvalSummary(
        id="evl_123",
        name="SWE-bench Verified",
        description="Public benchmark scores.",
        metric_name="resolved",
        metric_unit="percent",
        higher_is_better=True,
        visibility="organization",
        source_kind="user_upload",
        organization_id="org_123",
        created_by_user_id="user_123",
        row_count=1,
        created_at=NOW,
        updated_at=NOW,
        deleted_at=NOW if deleted else None,
    )


def _detail(*, deleted: bool = False) -> EvalDetail:
    summary = _summary(deleted=deleted)
    return EvalDetail(
        **asdict(summary),
        scores=(
            EvalScoreSummary(
                id="evr_123",
                row_index=0,
                model_id="openai/gpt-5.5",
                score=87.0,
                notes="Strong run.",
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
async def test_eval_views_translate_successes_and_errors() -> None:
    detail = _detail()
    create_payload = CreateEvalPayload(
        name="SWE-bench Verified",
        description="Public benchmark scores.",
        metric_name="resolved",
        metric_unit="percent",
        scores=[{"model_id": "openai/gpt-5.5", "score": 87}],
    )
    update_payload = UpdateEvalPayload(
        name="SWE-bench Verified",
        description=None,
        metric_name="resolved",
        metric_unit="percent",
    )
    scores_payload = SetEvalScoresPayload(
        scores=[{"model_id": "openai/gpt-5.5", "score": 87}]
    )

    response = Response()
    created = await eval_views.create_eval(
        "org_123",
        create_payload,
        response,
        session=object(),
        user_id="user_123",
        service=FakeEvalService(result=detail),
    )
    listed = await eval_views.list_evals(
        "org_123",
        session=object(),
        user_id="user_123",
        service=FakeEvalService(result=[_summary()]),
    )
    found = await eval_views.get_eval(
        "org_123",
        "evl_123",
        session=object(),
        user_id="user_123",
        service=FakeEvalService(result=detail),
    )
    updated = await eval_views.update_eval(
        "org_123",
        "evl_123",
        update_payload,
        session=object(),
        user_id="user_123",
        service=FakeEvalService(result=detail),
    )
    replaced = await eval_views.replace_eval_scores(
        "org_123",
        "evl_123",
        scores_payload,
        session=object(),
        user_id="user_123",
        service=FakeEvalService(result=detail),
    )
    appended = await eval_views.append_eval_scores(
        "org_123",
        "evl_123",
        scores_payload,
        session=object(),
        user_id="user_123",
        service=FakeEvalService(result=detail),
    )
    deleted = await eval_views.delete_eval(
        "org_123",
        "evl_123",
        session=object(),
        user_id="user_123",
        service=FakeEvalService(result=_detail(deleted=True)),
    )

    assert response.status_code == 201
    assert created.scores[0].model_id == "openai/gpt-5.5"
    assert listed.evals[0].id == "evl_123"
    assert found.row_count == 1
    assert updated.name == "SWE-bench Verified"
    assert replaced.scores[0].score == 87
    assert appended.scores[0].notes == "Strong run."
    assert deleted.deleted_at is not None

    route_cases: list[tuple[str, tuple[Any, ...], list[tuple[Exception, int]]]] = [
        (
            "list_evals",
            ("org_123",),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "create_eval",
            ("org_123", create_payload, Response()),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad eval"), 400),
            ],
        ),
        (
            "get_eval",
            ("org_123", "evl_123"),
            [
                (OrganizationNotFoundError("missing"), 404),
                (EvalNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "update_eval",
            ("org_123", "evl_123", update_payload),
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
            ("org_123", "evl_123"),
            [
                (OrganizationNotFoundError("missing"), 404),
                (EvalNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "replace_eval_scores",
            ("org_123", "evl_123", scores_payload),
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
            ("org_123", "evl_123", scores_payload),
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
                    user_id="user_123",
                    service=FakeEvalService(exc=exc),
                ),
                status_code,
            )

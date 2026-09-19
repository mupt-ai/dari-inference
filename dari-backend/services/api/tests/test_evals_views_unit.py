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
    PublicEvalCatalogCard,
    PublicEvalCatalogScore,
)
from agent_host.contracts import (
    CreateEvalPayload,
    EvalScorePreviewInputsPayload,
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


def _summary(*, deleted: bool = False) -> EvalSummary:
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
                thinking_level=None,
                metadata_json={},
                created_at=NOW,
            ),
        ),
    )


class FakePreviewEvalService:
    async def list_eval_details(self, *args: Any, **kwargs: Any) -> list[EvalDetail]:
        return [_detail()]

    async def resolve_public_catalog(
        self, *args: Any, **kwargs: Any
    ) -> tuple[PublicEvalCatalogCard, ...]:
        return (
            PublicEvalCatalogCard(
                id="evl_calibration",
                name="Calibration",
                description="Hidden reference.",
                min_score=0,
                max_score=100,
                source_id="src_test",
                source_name="Test",
                source_url="https://example.invalid",
                harness="test",
                updated_at=NOW,
                scores=(
                    PublicEvalCatalogScore(
                        model_id="other/calibrator",
                        score=90,
                        notes=None,
                        thinking_level="xhigh",
                        source_row_name=None,
                        source_date=None,
                        last_synced_at=None,
                        sample_count=None,
                    ),
                ),
            ),
        )


async def _assert_http(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_eval_score_preview_inputs_use_backend_calibration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    async def fake_model_configs(
        session: object,
        model_ids: list[str],
        *,
        organization_id: str,
    ) -> dict[str, object]:
        seen["model_ids"] = model_ids
        seen["organization_id"] = organization_id
        return {}

    monkeypatch.setattr(
        eval_views,
        "router_model_execution_configs",
        fake_model_configs,
    )
    response = await eval_views.get_eval_score_preview_inputs(
        EvalScorePreviewInputsPayload(model_ids=["openai/gpt-5.6-sol"]),
        session=object(),
        org=_org_context(),
        service=FakePreviewEvalService(),
    )

    assert seen == {
        "model_ids": ["openai/gpt-5.6-sol"],
        "organization_id": "org_123",
    }
    assert response.evals[0].id == "evl_123"
    assert response.imputation_reference_evals[0].id == "evl_calibration"
    assert response.imputation_reference_evals[0].scores[0].thinking_level == "xhigh"


@pytest.mark.asyncio
async def test_eval_score_preview_inputs_reject_invalid_model_configs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def invalid_model_configs(*args: Any, **kwargs: Any) -> dict[str, object]:
        raise ValueError("incomplete model config")

    monkeypatch.setattr(
        eval_views,
        "router_model_execution_configs",
        invalid_model_configs,
    )

    with pytest.raises(HTTPException) as exc_info:
        await eval_views.get_eval_score_preview_inputs(
            EvalScorePreviewInputsPayload(model_ids=["custom/incomplete"]),
            session=object(),
            org=_org_context(),
            service=FakePreviewEvalService(),
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "incomplete model config"


@pytest.mark.asyncio
async def test_eval_views_translate_successes_and_errors() -> None:
    detail = _detail()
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

    response = Response()
    created = await eval_views.create_eval(
        create_payload,
        response,
        session=object(),
        org=_org_context(),
        service=FakeEvalService(result=detail),
    )
    listed = await eval_views.list_evals(
        model=[],
        session=object(),
        org=_org_context(),
        service=FakeEvalService(result=[_summary()]),
    )
    found = await eval_views.get_eval(
        "evl_123",
        session=object(),
        org=_org_context(),
        service=FakeEvalService(result=detail),
    )
    updated = await eval_views.update_eval(
        "evl_123",
        update_payload,
        session=object(),
        org=_org_context(),
        service=FakeEvalService(result=detail),
    )
    replaced = await eval_views.replace_eval_scores(
        "evl_123",
        scores_payload,
        session=object(),
        org=_org_context(),
        service=FakeEvalService(result=detail),
    )
    appended = await eval_views.append_eval_scores(
        "evl_123",
        scores_payload,
        session=object(),
        org=_org_context(),
        service=FakeEvalService(result=detail),
    )
    deleted = await eval_views.delete_eval(
        "evl_123",
        session=object(),
        org=_org_context(),
        service=FakeEvalService(result=_detail(deleted=True)),
    )

    assert response.status_code == 201
    assert created.scores[0].model_id == "openai/gpt-5.5"
    assert listed.evals[0].id == "evl_123"
    assert listed.evals[0].models[0].model_id == "openai/gpt-5.5"
    assert found.row_count == 1
    assert updated.name == "SWE-bench Verified"
    assert replaced.scores[0].score == 87
    assert appended.scores[0].notes == "Strong run."
    assert deleted.deleted_at is not None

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

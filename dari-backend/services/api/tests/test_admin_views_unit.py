from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
import pytest

from agent_host.application import EvalNotFoundError, RouterTemplateNotFoundError
from agent_host.contracts import (
    AdminGrantCreditsPayload,
    AdminUpdateOrganizationLimitsPayload,
    AdminUpdateRouterRetentionPayload,
    RouterTemplateMutationPayload,
    RouterTemplateStoredConfigBody,
)
from app.routes.v1.admin import views as admin_views


NOW = datetime(2026, 5, 17, tzinfo=UTC)


class FakeAdminService:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def get_organization_detail(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def update_organization_limits(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def update_router_retention(self, *args: Any, **kwargs: Any) -> object:
        raise self.error

    async def grant_credits(self, *args: Any, **kwargs: Any) -> object:
        raise self.error


class FakeRouterTemplateService:
    def __init__(self, *, result: Any = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error

    def __getattr__(self, name: str) -> Any:
        async def method(*args: Any, **kwargs: Any) -> Any:
            if self.error is not None:
                raise self.error
            return self.result

        return method


def _router_template_summary() -> SimpleNamespace:
    return SimpleNamespace(
        id="rtpl_123",
        name="Coding Router",
        description="Template description.",
        config=RouterTemplateStoredConfigBody(
            enabled_models=["openai/gpt-4.1-mini"],
            provider_key_sources={"openai": "managed"},
            model_thinking_levels={"openai/gpt-4.1-mini": ["off"]},
        ),
        created_by_user_id="admin_123",
        created_at=NOW,
        updated_at=NOW,
        published_at=None,
    )


async def _assert_http(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_admin_router_template_views_translate_successes_and_errors() -> None:
    summary = _router_template_summary()
    payload = RouterTemplateMutationPayload(
        name="Coding Router",
        enabled_models=["openai/gpt-4.1-mini"],
        model_thinking_levels={"openai/gpt-4.1-mini": ["off"]},
    )
    session = object()
    service = FakeRouterTemplateService(result=summary)

    listed = await admin_views.list_admin_router_templates(
        _admin_user_id="admin_123",
        session=session,
        service=FakeRouterTemplateService(result=[summary]),
    )
    created = await admin_views.create_admin_router_template(
        payload,
        admin_user_id="admin_123",
        session=session,
        service=service,
    )
    found = await admin_views.get_admin_router_template(
        "rtpl_123",
        _admin_user_id="admin_123",
        session=session,
        service=service,
    )
    updated = await admin_views.update_admin_router_template(
        "rtpl_123",
        payload,
        _admin_user_id="admin_123",
        session=session,
        service=service,
    )
    published = await admin_views.publish_admin_router_template(
        "rtpl_123",
        _admin_user_id="admin_123",
        session=session,
        service=service,
    )
    unpublished = await admin_views.unpublish_admin_router_template(
        "rtpl_123",
        _admin_user_id="admin_123",
        session=session,
        service=service,
    )

    assert listed.templates[0].id == "rtpl_123"
    assert created.id == "rtpl_123"
    assert found.id == "rtpl_123"
    assert updated.id == "rtpl_123"
    assert published.id == "rtpl_123"
    assert unpublished.id == "rtpl_123"

    route_cases: list[tuple[str, tuple[Any, ...], list[tuple[Exception, int]]]] = [
        (
            "create_admin_router_template",
            (payload,),
            [(EvalNotFoundError("missing eval"), 404), (ValueError("bad"), 400)],
        ),
        (
            "get_admin_router_template",
            ("rtpl_123",),
            [(RouterTemplateNotFoundError("missing"), 404)],
        ),
        (
            "update_admin_router_template",
            ("rtpl_123", payload),
            [
                (RouterTemplateNotFoundError("missing"), 404),
                (EvalNotFoundError("missing eval"), 404),
                (ValueError("bad"), 400),
            ],
        ),
        (
            "publish_admin_router_template",
            ("rtpl_123",),
            [
                (RouterTemplateNotFoundError("missing"), 404),
                (EvalNotFoundError("missing eval"), 404),
                (ValueError("bad"), 400),
            ],
        ),
        (
            "unpublish_admin_router_template",
            ("rtpl_123",),
            [(RouterTemplateNotFoundError("missing"), 404)],
        ),
    ]
    for view_name, args, branches in route_cases:
        view = getattr(admin_views, view_name)
        for error, status_code in branches:
            kwargs = {
                "session": session,
                "service": FakeRouterTemplateService(error=error),
            }
            if view_name == "create_admin_router_template":
                kwargs["admin_user_id"] = "admin_123"
            else:
                kwargs["_admin_user_id"] = "admin_123"
            await _assert_http(view(*args, **kwargs), status_code)


@pytest.mark.asyncio
async def test_get_admin_organization_detail_translates_lookup_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.get_admin_organization_detail(
            "org_123",
            _admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(LookupError("missing")),
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (LookupError("missing"), 404),
        (ValueError("bad limit"), 400),
    ],
)
async def test_update_admin_organization_limits_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.update_admin_organization_limits(
            "org_123",
            AdminUpdateOrganizationLimitsPayload(outstanding_message_limit=1),
            _admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_update_admin_router_retention_translates_lookup_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.update_admin_router_retention(
            "org_123",
            "rtr_123",
            AdminUpdateRouterRetentionPayload(zdr=True),
            _admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(LookupError("missing")),
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_grant_admin_credits_translates_lookup_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await admin_views.grant_admin_credits(
            AdminGrantCreditsPayload(
                organization_id="org_123",
                amount_usd=Decimal("1"),
                note=None,
                expires_at=NOW,
            ),
            admin_user_id="admin_123",
            session=object(),
            admin_service=FakeAdminService(LookupError("missing")),
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_run_admin_public_benchmark_sync_uses_strict_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[object, bool]] = []

    class FakePublicBenchmarkEvalService:
        async def sync_all(
            self,
            session: object,
            *,
            strict: bool = False,
        ) -> list[SimpleNamespace]:
            calls.append((session, strict))
            return [
                SimpleNamespace(
                    eval_id="evl_public_hil",
                    score_count=2,
                    inactive_score_count=1,
                    skipped=False,
                    error=None,
                    unmapped_labels=("missing-model",),
                    dropped_labels=("row -> model: unresolved thinking level",),
                )
            ]

    monkeypatch.setattr(
        admin_views,
        "PublicBenchmarkEvalService",
        FakePublicBenchmarkEvalService,
    )
    session = object()

    response = await admin_views.run_admin_public_benchmark_sync(
        _admin_user_id="admin_123", session=session
    )

    assert calls == [(session, True)]
    assert len(response.results) == 1
    assert response.results[0].unmapped_labels == ["missing-model"]
    assert response.results[0].dropped_labels == [
        "row -> model: unresolved thinking level"
    ]


@pytest.mark.asyncio
async def test_run_admin_public_benchmark_sync_rejects_concurrent_runs() -> None:
    acquired = admin_views._public_benchmark_sync_gate.acquire(blocking=False)
    assert acquired
    try:
        with pytest.raises(HTTPException) as exc_info:
            await admin_views.run_admin_public_benchmark_sync(
                _admin_user_id="admin_123", session=object()
            )
    finally:
        admin_views._public_benchmark_sync_gate.release()

    assert exc_info.value.status_code == 409

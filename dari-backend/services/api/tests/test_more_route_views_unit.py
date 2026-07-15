from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
import io
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, Response
import pytest

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    CostSummary,
    FileTooLargeError,
    LlmCostBreakdown,
    ManifestValidationError,
    MessageNotFoundError,
    OrganizationAccessError,
    OrganizationCredentialNotFoundError,
    OrganizationNotFoundError,
    OrganizationPermissionError,
    SandboxCostBreakdown,
    SessionAccessError,
    SessionNotFoundError,
    SourceSnapshotAccessError,
    SourceSnapshotInUseError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
)
from agent_host.contracts import (
    CompleteSubscriptionOAuthPayload,
    CreateSourceSnapshotPayload,
    CreateSourceSnapshotResponse,
    CreateStorageBindingPayload,
    FinalizeSourceSnapshotResponse,
    MessageResponse,
    OrganizationCredentialSummary,
    StartSubscriptionOAuthPayload,
    StorageBindingSummary,
    SubscriptionOAuthProvider,
    SubscriptionOAuthStart,
    UpsertOrganizationCredentialPayload,
    UpsertOrganizationCredentialResult,
    UploadedFileResponse,
)
from agent_host.execution import SubscriptionOAuthProviderError
from agent_host.domain import (
    MessageStatus,
    SourceSnapshotStatus,
    StorageBindingProvider,
)
from app.dependencies import OrganizationRouteAuthContext
from app.routes.v1.costs import views as cost_views
from app.routes.v1.credentials import views as credential_views
from app.routes.v1.agent_runtime.files import views as file_views
from app.routes.v1.agent_runtime.messages import views as message_views
from app.routes.v1.agent_runtime.source_snapshots import views as source_snapshot_views
from app.routes.v1.agent_runtime.storage_bindings import views as storage_binding_views


NOW = datetime(2026, 5, 17, tzinfo=UTC)


class FakeService:
    def __init__(self, *, result: Any = None, exc: Exception | None = None) -> None:
        self.result = result
        self.exc = exc

    def __getattr__(self, name: str) -> Any:
        async def method(*args: Any, **kwargs: Any) -> Any:
            if self.exc is not None:
                raise self.exc
            return self.result

        return method


async def _assert_http(coro: Any, status_code: int) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await coro
    assert exc_info.value.status_code == status_code


def _org_route_auth() -> OrganizationRouteAuthContext:
    return OrganizationRouteAuthContext(organization_id="org_123", user_id="user_123")


def _credential() -> OrganizationCredentialSummary:
    return OrganizationCredentialSummary(
        id="cred_123",
        name="FIREWORKS_API_KEY",
        credential_kind="secret",
        credential_scope="organization",
        owner_user_id=None,
        oauth_provider=None,
        created_by_user_id="user_123",
        updated_by_user_id="user_123",
        created_at=NOW,
        updated_at=NOW,
    )


def _oauth_start() -> SubscriptionOAuthStart:
    return SubscriptionOAuthStart(
        provider=SubscriptionOAuthProvider.OPENAI_CODEX,
        session_token="oauth-session",
        authorization_url="https://auth.example.test",
        expires_at=NOW,
    )


def _storage_binding() -> StorageBindingSummary:
    return StorageBindingSummary(
        id="sb_123",
        name="uploads",
        provider=StorageBindingProvider.GCS,
        bucket="bucket",
        base_prefix="prefix",
        service_account_key_credential_name="GCS_SA_JSON",
        created_by_user_id="user_123",
        updated_by_user_id="user_123",
        created_at=NOW,
        updated_at=NOW,
        deleted_at=None,
    )


def _cost_summary(scope_kind: str, scope_id: str) -> CostSummary:
    return CostSummary(
        scope_kind=scope_kind,  # type: ignore[arg-type]
        scope_id=scope_id,
        total_cost_usd=Decimal("0.10"),
        event_count=1,
        llm=LlmCostBreakdown(total_cost_usd=Decimal("0.10"), event_count=1),
        sandbox=SandboxCostBreakdown(),
        cost_by_provider={},
    )


def _message() -> MessageResponse:
    return MessageResponse(
        id="msg_123",
        session_id="sess_123",
        sequence_number=1,
        parts=[{"type": "text", "text": "hello"}],
        metadata=None,
        status=MessageStatus.COMPLETED,
        attempt=1,
        output=None,
        created_at=NOW,
        completed_at=NOW,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "args", "result", "branches"),
    [
        (
            "list_credentials",
            (),
            [_credential()],
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "upsert_credential",
            (
                "FIREWORKS_API_KEY",
                UpsertOrganizationCredentialPayload(value="secret"),
                Response(),
            ),
            UpsertOrganizationCredentialResult(credential=_credential(), created=True),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad name"), 400),
            ],
        ),
        (
            "delete_credential",
            ("FIREWORKS_API_KEY",),
            _credential(),
            [
                (OrganizationCredentialNotFoundError("missing cred"), 404),
                (OrganizationNotFoundError("missing org"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (ValueError("bad name"), 400),
            ],
        ),
    ],
)
async def test_credential_routes_translate_service_errors(
    view_name: str,
    args: tuple[Any, ...],
    result: Any,
    branches: list[tuple[Exception, int]],
) -> None:
    view = getattr(credential_views, view_name)
    response = await view(
        *args,
        session=object(),
        org=_org_route_auth(),
        credential_service=FakeService(result=result),
    )
    assert response is not None

    for exc, status_code in branches:
        await _assert_http(
            view(
                *args,
                session=object(),
                org=_org_route_auth(),
                credential_service=FakeService(exc=exc),
            ),
            status_code,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "payload", "result"),
    [
        (
            "start_subscription_oauth",
            StartSubscriptionOAuthPayload(
                provider=SubscriptionOAuthProvider.OPENAI_CODEX
            ),
            _oauth_start(),
        ),
        (
            "complete_subscription_oauth",
            CompleteSubscriptionOAuthPayload(
                session_token="oauth-session",
                authorization_response="redirect-url",
            ),
            _credential(),
        ),
    ],
)
async def test_oauth_credential_routes_translate_service_errors(
    view_name: str,
    payload: Any,
    result: Any,
) -> None:
    view = getattr(credential_views, view_name)
    response = await view(
        payload,
        session=object(),
        org=_org_route_auth(),
        oauth_service=FakeService(result=result),
    )
    assert response is not None

    for exc, status_code in (
        (OrganizationNotFoundError("missing"), 404),
        (OrganizationAccessError("denied"), 403),
        (OrganizationPermissionError("admin"), 403),
        (ValueError("bad flow"), 400),
        (SubscriptionOAuthProviderError("provider failed"), 502),
    ):
        await _assert_http(
            view(
                payload,
                session=object(),
                org=_org_route_auth(),
                oauth_service=FakeService(exc=exc),
            ),
            status_code,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view_name", "args", "result", "branches"),
    [
        (
            "list_storage_bindings",
            (),
            [_storage_binding()],
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "create_storage_binding",
            (
                CreateStorageBindingPayload(
                    provider=StorageBindingProvider.GCS,
                    name="uploads",
                    bucket="bucket",
                    base_prefix="prefix",
                    service_account_key_credential_name="GCS_SA_JSON",
                ),
            ),
            _storage_binding(),
            [
                (OrganizationNotFoundError("missing"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
                (StorageBindingValidationError("invalid"), 400),
                (ValueError("bad binding"), 400),
            ],
        ),
        (
            "get_storage_binding",
            ("sb_123",),
            _storage_binding(),
            [
                (OrganizationNotFoundError("missing org"), 404),
                (StorageBindingNotFoundError("missing binding"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
        (
            "delete_storage_binding",
            ("sb_123",),
            _storage_binding(),
            [
                (OrganizationNotFoundError("missing org"), 404),
                (StorageBindingNotFoundError("missing binding"), 404),
                (OrganizationAccessError("denied"), 403),
                (OrganizationPermissionError("admin"), 403),
            ],
        ),
    ],
)
async def test_storage_binding_routes_translate_service_errors(
    view_name: str,
    args: tuple[Any, ...],
    result: Any,
    branches: list[tuple[Exception, int]],
) -> None:
    view = getattr(storage_binding_views, view_name)
    response = await view(
        *args,
        session=object(),
        org=_org_route_auth(),
        storage_binding_service=FakeService(result=result),
    )
    assert response is not None

    for exc, status_code in branches:
        await _assert_http(
            view(
                *args,
                session=object(),
                org=_org_route_auth(),
                storage_binding_service=FakeService(exc=exc),
            ),
            status_code,
        )


@pytest.mark.asyncio
async def test_source_snapshot_routes_translate_service_errors() -> None:
    request = SimpleNamespace(url_for=lambda name, token: f"https://api.test/{token}")
    created = CreateSourceSnapshotResponse(
        source_snapshot_id="snap_123",
        bucket="bucket",
        object_key="key",
        upload_url="memory://upload/token_123",
        upload_headers={"x-test": "1"},
        expires_at=NOW,
        status=SourceSnapshotStatus.PENDING_UPLOAD,
    )
    create_response = await source_snapshot_views.create_source_snapshot(
        CreateSourceSnapshotPayload(format="tar.gz", sha256="a" * 64, size_bytes=10),
        request,
        session=object(),
        principal_id="org_123",
        api_key_id="key_123",
        source_snapshot_service=FakeService(result=created),
    )
    assert create_response.upload_url == "https://api.test/token_123"
    assert source_snapshot_views._public_upload_url("https://signed.test", request) == (
        "https://signed.test"
    )
    await _assert_http(
        source_snapshot_views.create_source_snapshot(
            CreateSourceSnapshotPayload(format="tar.gz", sha256="bad", size_bytes=10),
            request,
            session=object(),
            principal_id="org_123",
            api_key_id="key_123",
            source_snapshot_service=FakeService(exc=ValueError("bad sha")),
        ),
        400,
    )

    finalized = FinalizeSourceSnapshotResponse(
        source_snapshot_id="snap_123",
        status=SourceSnapshotStatus.READY,
    )
    assert (
        await source_snapshot_views.finalize_source_snapshot(
            "snap_123",
            session=object(),
            principal_id="org_123",
            source_snapshot_service=FakeService(result=finalized),
        )
    ).status == "ready"
    for exc, status_code in (
        (SourceSnapshotNotFoundError("missing"), 404),
        (SourceSnapshotAccessError("denied"), 403),
    ):
        await _assert_http(
            source_snapshot_views.finalize_source_snapshot(
                "snap_123",
                session=object(),
                principal_id="org_123",
                source_snapshot_service=FakeService(exc=exc),
            ),
            status_code,
        )

    manifest_result = ({"name": "agent"}, "system prompt")
    assert (
        await source_snapshot_views.get_source_snapshot_manifest(
            "snap_123",
            session=object(),
            principal_id="org_123",
            source_snapshot_service=FakeService(result=manifest_result),
        )
    ).system_prompt == "system prompt"
    for exc, status_code in (
        (SourceSnapshotNotFoundError("missing"), 404),
        (SourceSnapshotAccessError("denied"), 403),
        (SourceSnapshotNotReadyError("not ready"), 400),
        (ManifestValidationError("bad manifest"), 400),
    ):
        await _assert_http(
            source_snapshot_views.get_source_snapshot_manifest(
                "snap_123",
                session=object(),
                principal_id="org_123",
                source_snapshot_service=FakeService(exc=exc),
            ),
            status_code,
        )

    assert (
        await source_snapshot_views.delete_source_snapshot(
            "snap_123",
            session=object(),
            principal_id="org_123",
            source_snapshot_service=FakeService(result=None),
        )
    ).status_code == 204
    for exc, status_code in (
        (SourceSnapshotNotFoundError("missing"), 404),
        (SourceSnapshotAccessError("denied"), 403),
        (SourceSnapshotInUseError("in use"), 409),
    ):
        await _assert_http(
            source_snapshot_views.delete_source_snapshot(
                "snap_123",
                session=object(),
                principal_id="org_123",
                source_snapshot_service=FakeService(exc=exc),
            ),
            status_code,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("view", "args", "summary", "branches"),
    [
        (
            cost_views.get_organization_cost_summary,
            ("org_123",),
            _cost_summary("organization", "org_123"),
            [
                (OrganizationAccessError("denied"), 403),
                (OrganizationNotFoundError("missing"), 404),
            ],
        ),
        (
            cost_views.get_agent_cost_summary,
            ("agt_123",),
            _cost_summary("agent", "agt_123"),
            [(AgentNotFoundError("missing"), 404), (AgentAccessError("denied"), 403)],
        ),
        (
            cost_views.get_session_cost_summary,
            ("sess_123",),
            _cost_summary("session", "sess_123"),
            [
                (SessionNotFoundError("missing"), 404),
                (SessionAccessError("denied"), 403),
            ],
        ),
    ],
)
async def test_cost_routes_translate_service_errors(
    view: Any,
    args: tuple[Any, ...],
    summary: CostSummary,
    branches: list[tuple[Exception, int]],
) -> None:
    response = await view(
        *args,
        principal_id="org_123",
        session=object(),
        cost_event_service=FakeService(result=summary),
    )
    assert response.scope_id == summary.scope_id

    for exc, status_code in branches:
        await _assert_http(
            view(
                *args,
                principal_id="org_123",
                session=object(),
                cost_event_service=FakeService(exc=exc),
            ),
            status_code,
        )


@pytest.mark.asyncio
async def test_message_routes_translate_service_errors() -> None:
    assert (
        await message_views.list_messages(
            "sess_123",
            principal_id="org_123",
            session=object(),
            message_service=FakeService(result=[_message()]),
        )
    ).messages[0].id == "msg_123"
    assert (
        await message_views.get_message(
            "msg_123",
            principal_id="org_123",
            session=object(),
            message_service=FakeService(result=_message()),
        )
    ).id == "msg_123"

    for view, args, branches in (
        (
            message_views.list_messages,
            ("sess_123",),
            [
                (SessionNotFoundError("missing"), 404),
                (SessionAccessError("denied"), 403),
            ],
        ),
        (
            message_views.get_message,
            ("msg_123",),
            [
                (SessionNotFoundError("missing"), 404),
                (SessionAccessError("denied"), 403),
                (MessageNotFoundError("missing message"), 404),
            ],
        ),
    ):
        for exc, status_code in branches:
            await _assert_http(
                view(
                    *args,
                    principal_id="org_123",
                    session=object(),
                    message_service=FakeService(exc=exc),
                ),
                status_code,
            )


class _Upload:
    def __init__(self) -> None:
        self.filename = "ticket.txt"
        self.content_type = "text/plain"
        self.file = io.BytesIO(b"hello")
        self.closed = False

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_file_upload_route_measures_closes_and_translates_errors() -> None:
    upload = _Upload()
    response = await file_views.upload_file(
        upload,
        session=object(),
        principal_id="org_123",
        file_service=FakeService(
            result=UploadedFileResponse(
                id="file_123",
                filename="ticket.txt",
                size_bytes=5,
            )
        ),
    )
    assert response.size_bytes == 5
    assert upload.closed is True

    for exc, status_code in (
        (FileTooLargeError("too large"), 413),
        (ValueError("bad filename"), 400),
    ):
        upload = _Upload()
        await _assert_http(
            file_views.upload_file(
                upload,
                session=object(),
                principal_id="org_123",
                file_service=FakeService(exc=exc),
            ),
            status_code,
        )
        assert upload.closed is True

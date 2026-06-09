from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from agent_host.application import (
    AgentAccessError,
    AgentNameAmbiguousError,
    AgentNotFoundError,
    ManifestValidationError,
    PreparedRuntimeBuildError,
    PreparedRuntimeBuildPlatformError,
    SourceSnapshotAccessError,
    SourceSnapshotNotFoundError,
    SourceSnapshotNotReadyError,
    StorageBindingAccessError,
    StorageBindingNotFoundError,
    StorageBindingValidationError,
    VersionNotFoundError,
)
from agent_host.contracts import (
    AgentModelBackendPayload,
    AgentWebhookConfigPayload,
    CreateAgentPayload,
    CreateSessionPayload,
    PublishAgentVersionPayload,
    SendAgentMessagePayload,
)
from app.temporal import TemporalNotConfiguredError
from app.routes.v1.agents import views


class FakePublishingService:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error

    async def create_agent(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def publish_agent_version(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def list_agent_versions(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def get_agent_version(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def get_agent_model_backend(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def update_agent_model_backend(
        self, *args: object, **kwargs: object
    ) -> object:
        return await self._call()

    async def list_agent_version_bundle_files(
        self, *args: object, **kwargs: object
    ) -> object:
        return await self._call()

    async def get_agent_version_bundle_file(
        self, *args: object, **kwargs: object
    ) -> object:
        return await self._call()

    async def delete_agent(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def _call(self) -> object:
        if self.error is not None:
            raise self.error
        return self.result


class FakeWebhookService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def get_config(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def upsert_config(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def delete_config(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def rotate_secret(self, *args: object, **kwargs: object) -> object:
        return await self._call()

    async def _call(self) -> object:
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            webhook_url="https://hooks.example/tool",
            signing_enabled=True,
            event_types=("tool.call_requested",),
            signing_secret="secret",
        )


class FakeSessionService:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error

    async def list_agent_sessions(self, *args: object, **kwargs: object) -> object:
        if self.error is not None:
            raise self.error
        return self.result

    async def create_session(self, *args: object, **kwargs: object) -> object:
        if self.error is not None:
            raise self.error
        return self.result


def _request() -> object:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(public_api_base_url="https://api.example")
            )
        ),
        base_url="https://fallback.example/",
    )


def _created_agent() -> object:
    return SimpleNamespace(
        agent_id="agt_123",
        version_id="ver_123",
        active_version_id="ver_123",
    )


def _agent_record() -> object:
    return SimpleNamespace(
        id="agt_123",
        name="agent",
        active_version_id="ver_123",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        deleted_at=None,
        publish_status="ready",
        publish_failure_reason=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (AgentNotFoundError("missing"), 404),
        (AgentAccessError("denied"), 403),
        (SourceSnapshotNotFoundError("missing snapshot"), 404),
        (SourceSnapshotAccessError("denied snapshot"), 403),
        (
            AgentNameAmbiguousError(
                name="agent", agents=[{"id": "agt_1", "name": "agent"}]
            ),
            409,
        ),
    ],
)
async def test_create_agent_translates_expected_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await views.create_agent(
            _request(),
            CreateAgentPayload(source_snapshot_id="snap_123"),
            session=object(),
            principal_id="org_123",
            api_key_id="oak_123",
            user_id="usr_123",
            publishing_service=FakePublishingService(error=error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (AgentAccessError("denied"), 403),
        (SourceSnapshotNotFoundError("missing snapshot"), 404),
        (SourceSnapshotAccessError("denied snapshot"), 403),
        (SourceSnapshotNotReadyError("not ready"), 400),
        (PreparedRuntimeBuildError("bad runtime"), 422),
        (PreparedRuntimeBuildPlatformError("platform down"), 503),
        (ManifestValidationError("bad manifest"), 400),
    ],
)
async def test_publish_agent_version_translates_expected_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await views.publish_agent_version(
            _request(),
            "agt_123",
            PublishAgentVersionPayload(source_snapshot_id="snap_123"),
            session=object(),
            principal_id="org_123",
            api_key_id="oak_123",
            user_id="usr_123",
            publishing_service=FakePublishingService(error=error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_create_and_publish_agent_success_paths() -> None:
    created = await views.create_agent(
        _request(),
        CreateAgentPayload(source_snapshot_id="snap_123"),
        session=object(),
        principal_id="org_123",
        api_key_id="oak_123",
        user_id="usr_123",
        publishing_service=FakePublishingService(_created_agent()),
    )
    published = await views.publish_agent_version(
        _request(),
        "agt_123",
        PublishAgentVersionPayload(source_snapshot_id="snap_123"),
        session=object(),
        principal_id="org_123",
        api_key_id="oak_123",
        user_id="usr_123",
        publishing_service=FakePublishingService(_created_agent()),
    )

    assert created.agent_url == "https://api.example/v1/agents/agt_123"
    assert published.agent_url == "https://api.example/v1/agents/agt_123"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("func", "error", "status_code"),
    [
        (views.list_agent_versions, AgentNotFoundError("missing"), 404),
        (views.list_agent_versions, AgentAccessError("denied"), 403),
        (views.get_agent_version, AgentNotFoundError("missing"), 404),
        (views.get_agent_version, AgentAccessError("denied"), 403),
        (views.list_agent_version_bundle_files, AgentNotFoundError("missing"), 404),
        (views.list_agent_version_bundle_files, AgentAccessError("denied"), 403),
        (views.list_agent_version_bundle_files, ValueError("bad path"), 400),
        (views.get_agent_version_bundle_file, FileNotFoundError("missing"), 404),
        (views.get_agent_version_bundle_file, AgentAccessError("denied"), 403),
        (views.delete_agent, AgentNotFoundError("missing"), 404),
        (views.delete_agent, AgentAccessError("denied"), 403),
    ],
)
async def test_agent_metadata_views_translate_errors(
    func: object,
    error: Exception,
    status_code: int,
) -> None:
    args: list[object] = ["agt_123"]
    if "version" in func.__name__ and not func.__name__.endswith("versions"):
        args.append("ver_123")
    kwargs = {
        "session": object(),
        "principal_id": "org_123",
        "publishing_service": FakePublishingService(error=error),
    }
    if func is views.get_agent_version_bundle_file:
        kwargs["path"] = "dari.yml"

    with pytest.raises(HTTPException) as exc_info:
        await func(*args, **kwargs)

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("func", "error", "status_code"),
    [
        (views.get_agent_model_backend, AgentNotFoundError("missing"), 404),
        (views.get_agent_model_backend, AgentAccessError("denied"), 403),
        (views.get_agent_model_backend, ManifestValidationError("bad backend"), 400),
        (views.put_agent_model_backend, AgentNotFoundError("missing"), 404),
        (views.put_agent_model_backend, AgentAccessError("denied"), 403),
        (views.put_agent_model_backend, ManifestValidationError("bad backend"), 400),
        (views.put_agent_model_backend, PreparedRuntimeBuildError("bad runtime"), 422),
        (
            views.put_agent_model_backend,
            PreparedRuntimeBuildPlatformError("platform down"),
            503,
        ),
    ],
)
async def test_agent_model_backend_views_translate_errors(
    func: object,
    error: Exception,
    status_code: int,
) -> None:
    args: list[object] = ["agt_123"]
    if func is views.put_agent_model_backend:
        args.append(AgentModelBackendPayload(kind="direct"))

    kwargs = {
        "session": object(),
        "principal_id": "org_123",
        "publishing_service": FakePublishingService(error=error),
    }
    if func is views.put_agent_model_backend:
        kwargs["api_key_id"] = "oak_123"
        kwargs["user_id"] = "usr_123"

    with pytest.raises(HTTPException) as exc_info:
        await func(*args, **kwargs)

    assert exc_info.value.status_code == status_code


def test_model_backend_from_payload_rejects_router_without_id() -> None:
    payload = AgentModelBackendPayload.model_construct(kind="router", router_id=None)

    with pytest.raises(HTTPException) as exc_info:
        views._model_backend_from_payload(payload)

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("func", "error", "status_code"),
    [
        (views.get_agent_webhook, AgentNotFoundError("missing"), 404),
        (views.get_agent_webhook, AgentAccessError("denied"), 403),
        (views.put_agent_webhook, AgentNotFoundError("missing"), 404),
        (views.put_agent_webhook, AgentAccessError("denied"), 403),
        (views.put_agent_webhook, ValueError("bad url"), 400),
        (views.delete_agent_webhook, AgentNotFoundError("missing"), 404),
        (views.delete_agent_webhook, AgentAccessError("denied"), 403),
        (views.rotate_agent_webhook_secret, AgentNotFoundError("missing"), 404),
        (views.rotate_agent_webhook_secret, AgentAccessError("denied"), 403),
    ],
)
async def test_agent_webhook_views_translate_errors(
    func: object,
    error: Exception,
    status_code: int,
) -> None:
    args: list[object] = ["agt_123"]
    if func is views.put_agent_webhook:
        args.append(AgentWebhookConfigPayload(webhook_url="https://hooks.example/tool"))

    with pytest.raises(HTTPException) as exc_info:
        await func(
            *args,
            session=object(),
            principal_id="org_123",
            webhook_service=FakeWebhookService(error=error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_agent_webhook_and_delete_success_paths() -> None:
    base_kwargs = {
        "session": object(),
        "principal_id": "org_123",
        "webhook_service": FakeWebhookService(),
    }

    assert (
        await views.get_agent_webhook("agt_123", **base_kwargs)
    ).signing_secret == "secret"
    assert (
        await views.put_agent_webhook(
            "agt_123",
            AgentWebhookConfigPayload(webhook_url="https://hooks.example/tool"),
            **base_kwargs,
        )
    ).webhook_url == "https://hooks.example/tool"
    assert (await views.delete_agent_webhook("agt_123", **base_kwargs)).signing_enabled
    assert (
        await views.rotate_agent_webhook_secret("agt_123", **base_kwargs)
    ).signing_secret == "secret"
    assert (
        await views.delete_agent(
            "agt_123",
            session=object(),
            principal_id="org_123",
            publishing_service=FakePublishingService(_agent_record()),
        )
    ).id == "agt_123"


@pytest.mark.asyncio
async def test_list_agent_sessions_translates_errors() -> None:
    with pytest.raises(HTTPException) as not_found:
        await views.list_agent_sessions(
            "agt_123",
            principal_id="org_123",
            session=object(),
            session_service=FakeSessionService(error=AgentNotFoundError("missing")),
        )
    with pytest.raises(HTTPException) as denied:
        await views.list_agent_sessions(
            "agt_123",
            principal_id="org_123",
            session=object(),
            session_service=FakeSessionService(error=AgentAccessError("denied")),
        )

    assert not_found.value.status_code == 404
    assert denied.value.status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (AgentNotFoundError("missing"), 404),
        (AgentAccessError("denied"), 403),
        (VersionNotFoundError("missing version"), 404),
        (StorageBindingNotFoundError("missing binding"), 404),
        (StorageBindingAccessError("denied binding"), 403),
        (StorageBindingValidationError("bad binding"), 400),
        (ValueError("bad input"), 400),
    ],
)
async def test_create_agent_session_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await views.create_session(
            "agt_123",
            CreateSessionPayload(name="Session"),
            principal_id="org_123",
            user_id="usr_123",
            session=object(),
            session_service=FakeSessionService(error=error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
async def test_create_session_and_send_message_rejects_disabled_temporal(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        views,
        "require_temporal_client",
        lambda temporal_client: (_ for _ in ()).throw(
            TemporalNotConfiguredError("temporal disabled")
        ),
    )

    with pytest.raises(HTTPException) as exc_info:
        await views.create_session_and_send_message(
            "agt_123",
            SendAgentMessagePayload(
                type="user.message",
                content=[{"type": "text", "text": "hi"}],
            ),
            principal_id="org_123",
            user_id="usr_123",
            session=object(),
            session_service=FakeSessionService(),
            message_service=object(),
            temporal_client=object(),
            settings=object(),
        )

    assert exc_info.value.status_code == 503

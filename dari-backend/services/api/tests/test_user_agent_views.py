from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import HTTPException
import pytest

from agent_host.application import (
    AgentAccessError,
    AgentNotFoundError,
    OrganizationAccessError,
    OrganizationNotFoundError,
    SessionAccessError,
    SessionNotFoundError,
)
from agent_host.application.starter_agents import StarterAgentPublication
from agent_host.contracts import AgentModelBackendPayload, AgentWebhookConfigPayload
from agent_host.domain import OrganizationRole
from app.routes.v1.agents import user_views


class FakeOrganizationService:
    def __init__(
        self,
        error: Exception | None = None,
        *,
        role: OrganizationRole = OrganizationRole.ADMIN,
    ) -> None:
        self.error = error
        self.role = role
        self.calls: list[object] = []

    async def require_membership(
        self,
        session: object,
        *,
        organization_id: str,
        user_id: str,
    ) -> SimpleNamespace:
        self.calls.append((organization_id, user_id))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(role=self.role)

    async def require_approved_user_id(
        self,
        session: object,
        *,
        supabase_user_id: str,
    ) -> str:
        del session, supabase_user_id
        if self.error is not None:
            raise self.error
        return "usr_123"


class FakePublishingService:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def list_agent_versions(self, session: object, **kwargs: object) -> object:
        return await self._call("list_agent_versions", kwargs)

    async def get_agent_version(self, session: object, **kwargs: object) -> object:
        return await self._call("get_agent_version", kwargs)

    async def get_agent_model_backend(
        self, session: object, **kwargs: object
    ) -> object:
        return await self._call("get_agent_model_backend", kwargs)

    async def update_agent_model_backend(
        self, session: object, **kwargs: object
    ) -> object:
        return await self._call("update_agent_model_backend", kwargs)

    async def list_agent_version_bundle_files(
        self, session: object, **kwargs: object
    ) -> object:
        return await self._call("list_agent_version_bundle_files", kwargs)

    async def get_agent_version_bundle_file(
        self, session: object, **kwargs: object
    ) -> object:
        return await self._call("get_agent_version_bundle_file", kwargs)

    async def delete_agent(self, session: object, **kwargs: object) -> object:
        return await self._call("delete_agent", kwargs)

    async def _call(self, name: str, kwargs: dict[str, object]) -> object:
        self.calls.append((name, kwargs))
        if self.error is not None:
            raise self.error
        return self.result


class FakeSessionService:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self.result = result
        self.error = error

    async def list_agent_sessions(
        self, session: object, *args: object, **kwargs: object
    ) -> object:
        if self.error is not None:
            raise self.error
        return self.result

    async def get_agent_session_detail(
        self, session: object, *args: object, **kwargs: object
    ) -> object:
        if self.error is not None:
            raise self.error
        return self.result


class FakeWebhookService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def get_config(self, session: object, **kwargs: object) -> object:
        return await self._call("get_config", kwargs)

    async def upsert_config(self, session: object, **kwargs: object) -> object:
        return await self._call("upsert_config", kwargs)

    async def delete_config(self, session: object, **kwargs: object) -> object:
        return await self._call("delete_config", kwargs)

    async def rotate_secret(self, session: object, **kwargs: object) -> object:
        return await self._call("rotate_secret", kwargs)

    async def _call(self, name: str, kwargs: dict[str, object]) -> object:
        self.calls.append((name, kwargs))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            webhook_url="https://hooks.example/tool",
            signing_enabled=True,
            event_types=("tool.call_requested",),
            signing_secret="secret",
        )


def _request() -> object:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                settings=SimpleNamespace(public_api_base_url="https://api.example")
            )
        ),
        base_url="https://fallback.example/",
    )


def _agent_record() -> object:
    return SimpleNamespace(
        id="agt_123",
        name="agent",
        active_version_id=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        deleted_at=None,
        publish_status="ready",
        publish_failure_reason=None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "status_code"),
    [
        (OrganizationNotFoundError("missing"), 404),
        (OrganizationAccessError("denied"), 403),
    ],
)
async def test_require_organization_membership_translates_errors(
    error: Exception,
    status_code: int,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await user_views._require_organization_membership(
            object(),
            organization_id="org_123",
            user_id="usr_123",
            organization_service=FakeOrganizationService(error),
        )

    assert exc_info.value.status_code == status_code
    assert exc_info.value.detail == str(error)


@pytest.mark.asyncio
async def test_require_organization_admin_rejects_members() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await user_views._require_organization_admin(
            object(),
            organization_id="org_123",
            user_id="usr_123",
            organization_service=FakeOrganizationService(role=OrganizationRole.MEMBER),
        )

    assert exc_info.value.status_code == 403
    assert "cannot manage model backends" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_user_agent_views_success_paths(monkeypatch) -> None:
    session = object()
    organization_service = FakeOrganizationService()
    publishing_result = SimpleNamespace(ok=True)
    publishing_service = FakePublishingService(publishing_result)
    session_service = FakeSessionService(SimpleNamespace(session=True))

    async def fake_list_agents_for_principal(
        session: object,
        principal_id: str,
        publishing_service: object,
    ) -> object:
        return SimpleNamespace(agents=[])

    async def fake_ensure_hello_pi_starter_agent(
        *args: object, **kwargs: object
    ) -> object:
        return StarterAgentPublication(
            agent_id="agt_starter",
            version_id="ver_123",
            active_version_id="ver_123",
        )

    monkeypatch.setattr(
        user_views,
        "list_agents_for_principal",
        fake_list_agents_for_principal,
    )
    monkeypatch.setattr(
        user_views,
        "require_temporal_client",
        lambda temporal_client: temporal_client,
    )
    monkeypatch.setattr(
        user_views,
        "ensure_hello_pi_starter_agent",
        fake_ensure_hello_pi_starter_agent,
    )

    agents = await user_views.list_organization_agents(
        "org_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
    )
    starter = await user_views.ensure_starter_agent(
        _request(),
        "org_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
        temporal_client=object(),
        settings=SimpleNamespace(),
    )
    sessions = await user_views.list_organization_agent_sessions(
        "org_123",
        "agt_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        session_service=session_service,
    )
    detail = await user_views.get_organization_agent_session_detail(
        "org_123",
        "agt_123",
        "sess_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        session_service=session_service,
    )
    versions = await user_views.list_organization_agent_versions(
        "org_123",
        "agt_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
    )
    version = await user_views.get_organization_agent_version(
        "org_123",
        "agt_123",
        "ver_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
    )
    model_backend = await user_views.get_organization_agent_model_backend(
        "org_123",
        "agt_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
    )
    updated_model_backend = await user_views.put_organization_agent_model_backend(
        "org_123",
        "agt_123",
        AgentModelBackendPayload(kind="router", router_id="rtr_123"),
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
    )
    tree = await user_views.list_organization_agent_version_bundle_files(
        "org_123",
        "agt_123",
        "ver_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
    )
    file_content = await user_views.get_organization_agent_version_bundle_file(
        "org_123",
        "agt_123",
        "ver_123",
        path="dari.yml",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=publishing_service,
    )
    deleted = await user_views.delete_organization_agent(
        "org_123",
        "agt_123",
        session=session,
        user_id="usr_123",
        organization_service=organization_service,
        publishing_service=FakePublishingService(_agent_record()),
    )

    assert agents.agents == []
    assert starter.agent_url == "https://api.example/v1/agents/agt_starter"
    assert sessions.session is True
    assert detail.session is True
    assert versions is publishing_result
    assert version is publishing_result
    assert model_backend is publishing_result
    assert updated_model_backend is publishing_result
    assert tree is publishing_result
    assert file_content is publishing_result
    assert deleted.id == "agt_123"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("func", "error", "status_code"),
    [
        (
            user_views.get_organization_agent_model_backend,
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.get_organization_agent_model_backend,
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.get_organization_agent_model_backend,
            user_views.ManifestValidationError("bad backend"),
            400,
        ),
        (
            user_views.put_organization_agent_model_backend,
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.put_organization_agent_model_backend,
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.put_organization_agent_model_backend,
            user_views.ManifestValidationError("bad backend"),
            400,
        ),
        (
            user_views.put_organization_agent_model_backend,
            user_views.PreparedRuntimeBuildError("bad runtime"),
            422,
        ),
        (
            user_views.put_organization_agent_model_backend,
            user_views.PreparedRuntimeBuildPlatformError("platform down"),
            503,
        ),
    ],
)
async def test_user_agent_model_backend_views_translate_errors(
    func: object,
    error: Exception,
    status_code: int,
) -> None:
    args: list[object] = ["org_123", "agt_123"]
    if func is user_views.put_organization_agent_model_backend:
        args.append(AgentModelBackendPayload(kind="direct"))

    with pytest.raises(HTTPException) as exc_info:
        await func(
            *args,
            session=object(),
            user_id="usr_123",
            organization_service=FakeOrganizationService(),
            publishing_service=FakePublishingService(error=error),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "func",
    [
        user_views.get_organization_agent_model_backend,
        user_views.put_organization_agent_model_backend,
    ],
)
async def test_user_agent_model_backend_views_require_admin(func: object) -> None:
    args: list[object] = ["org_123", "agt_123"]
    if func is user_views.put_organization_agent_model_backend:
        args.append(AgentModelBackendPayload(kind="direct"))
    publishing_service = FakePublishingService(result=SimpleNamespace(ok=True))

    with pytest.raises(HTTPException) as exc_info:
        await func(
            *args,
            session=object(),
            user_id="usr_123",
            organization_service=FakeOrganizationService(role=OrganizationRole.MEMBER),
            publishing_service=publishing_service,
        )

    assert exc_info.value.status_code == 403
    assert publishing_service.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("require_error", "starter_error", "status_code"),
    [
        (user_views.TemporalNotConfiguredError("temporal missing"), None, 503),
        (None, user_views.TemporalNotConfiguredError("workflow missing"), 503),
    ],
)
async def test_ensure_starter_agent_translates_temporal_errors(
    monkeypatch: pytest.MonkeyPatch,
    require_error: Exception | None,
    starter_error: Exception | None,
    status_code: int,
) -> None:
    async def fake_ensure_hello_pi_starter_agent(
        *args: object, **kwargs: object
    ) -> object:
        return StarterAgentPublication(
            agent_id="agt_starter",
            version_id="ver_123",
            active_version_id=None,
        )

    async def fake_start_starter_agent_workflow(
        *args: object, **kwargs: object
    ) -> None:
        if starter_error is not None:
            raise starter_error

    def fake_require_temporal_client(temporal_client: object) -> object:
        if require_error is not None:
            raise require_error
        return temporal_client

    monkeypatch.setattr(
        user_views,
        "ensure_hello_pi_starter_agent",
        fake_ensure_hello_pi_starter_agent,
    )
    monkeypatch.setattr(
        user_views, "require_temporal_client", fake_require_temporal_client
    )
    monkeypatch.setattr(
        user_views,
        "start_starter_agent_workflow",
        fake_start_starter_agent_workflow,
    )

    with pytest.raises(HTTPException) as exc_info:
        await user_views.ensure_starter_agent(
            _request(),
            "org_123",
            session=object(),
            user_id="usr_123",
            organization_service=FakeOrganizationService(),
            publishing_service=FakePublishingService(),
            temporal_client=object(),
            settings=SimpleNamespace(),
        )

    assert exc_info.value.status_code == status_code


class _AsyncSessionFactory:
    def __call__(self) -> "_AsyncSessionFactory":
        return self

    async def __aenter__(self) -> object:
        return object()

    async def __aexit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("organization_service", "session_service", "status_code"),
    [
        (
            FakeOrganizationService(PermissionError("no user")),
            FakeSessionService(),
            403,
        ),
        (
            FakeOrganizationService(),
            FakeSessionService(error=AgentNotFoundError("missing agent")),
            404,
        ),
        (
            FakeOrganizationService(),
            FakeSessionService(error=SessionAccessError("denied")),
            403,
        ),
    ],
)
async def test_stream_organization_agent_session_events_translates_access_errors(
    monkeypatch: pytest.MonkeyPatch,
    organization_service: FakeOrganizationService,
    session_service: FakeSessionService,
    status_code: int,
) -> None:
    async def fake_stream_response(*args: object, **kwargs: object) -> object:
        return SimpleNamespace(stream=True)

    monkeypatch.setattr(
        user_views,
        "build_session_events_stream_response",
        fake_stream_response,
    )

    with pytest.raises(HTTPException) as exc_info:
        await user_views.stream_organization_agent_session_events(
            "org_123",
            "agt_123",
            "sess_123",
            request=SimpleNamespace(),
            session_factory=_AsyncSessionFactory(),
            verified_user=SimpleNamespace(subject="sup_123"),
            organization_service=organization_service,
            session_service=session_service,
            message_service=object(),
        )

    assert exc_info.value.status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("func", "service", "error", "status_code"),
    [
        (
            user_views.list_organization_agent_sessions,
            "session",
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.list_organization_agent_sessions,
            "session",
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.get_organization_agent_session_detail,
            "session",
            SessionNotFoundError("missing"),
            404,
        ),
        (
            user_views.get_organization_agent_session_detail,
            "session",
            SessionAccessError("denied"),
            403,
        ),
        (
            user_views.list_organization_agent_versions,
            "publishing",
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.list_organization_agent_versions,
            "publishing",
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.get_organization_agent_version,
            "publishing",
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.get_organization_agent_version,
            "publishing",
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.list_organization_agent_version_bundle_files,
            "publishing",
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.list_organization_agent_version_bundle_files,
            "publishing",
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.list_organization_agent_version_bundle_files,
            "publishing",
            ValueError("bad path"),
            400,
        ),
        (
            user_views.get_organization_agent_version_bundle_file,
            "publishing",
            FileNotFoundError("missing"),
            404,
        ),
        (
            user_views.get_organization_agent_version_bundle_file,
            "publishing",
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.get_organization_agent_version_bundle_file,
            "publishing",
            ValueError("bad path"),
            400,
        ),
        (
            user_views.delete_organization_agent,
            "publishing",
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.delete_organization_agent,
            "publishing",
            AgentAccessError("denied"),
            403,
        ),
    ],
)
async def test_user_agent_views_translate_service_errors(
    func: object,
    service: str,
    error: Exception,
    status_code: int,
) -> None:
    kwargs = {
        "session": object(),
        "user_id": "usr_123",
        "organization_service": FakeOrganizationService(),
    }
    args = ["org_123", "agt_123"]
    if "session_detail" in func.__name__:
        args.append("sess_123")
    if "version" in func.__name__ and not func.__name__.endswith("versions"):
        args.append("ver_123")
    if "bundle_file" in func.__name__ and not func.__name__.endswith("files"):
        kwargs["path"] = "dari.yml"
    if service == "session":
        kwargs["session_service"] = FakeSessionService(error=error)
    else:
        kwargs["publishing_service"] = FakePublishingService(error=error)

    with pytest.raises(HTTPException) as exc_info:
        await func(*args, **kwargs)

    assert exc_info.value.status_code == status_code
    assert exc_info.value.detail == str(error)


@pytest.mark.asyncio
async def test_user_agent_webhook_views_success_paths() -> None:
    service = FakeWebhookService()
    base_kwargs = {
        "session": object(),
        "user_id": "usr_123",
        "organization_service": FakeOrganizationService(),
        "webhook_service": service,
    }

    get_response = await user_views.get_organization_agent_webhook(
        "org_123", "agt_123", **base_kwargs
    )
    put_response = await user_views.put_organization_agent_webhook(
        "org_123",
        "agt_123",
        AgentWebhookConfigPayload(webhook_url="https://hooks.example/tool"),
        **base_kwargs,
    )
    delete_response = await user_views.delete_organization_agent_webhook(
        "org_123", "agt_123", **base_kwargs
    )
    rotate_response = await user_views.rotate_organization_agent_webhook_secret(
        "org_123", "agt_123", **base_kwargs
    )

    assert get_response.signing_secret == "secret"
    assert put_response.webhook_url == "https://hooks.example/tool"
    assert delete_response.signing_enabled is True
    assert rotate_response.signing_secret == "secret"
    assert [call[0] for call in service.calls] == [
        "get_config",
        "upsert_config",
        "delete_config",
        "rotate_secret",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("func", "error", "status_code"),
    [
        (user_views.get_organization_agent_webhook, AgentNotFoundError("missing"), 404),
        (user_views.get_organization_agent_webhook, AgentAccessError("denied"), 403),
        (user_views.put_organization_agent_webhook, AgentNotFoundError("missing"), 404),
        (user_views.put_organization_agent_webhook, AgentAccessError("denied"), 403),
        (user_views.put_organization_agent_webhook, ValueError("bad url"), 400),
        (
            user_views.delete_organization_agent_webhook,
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.delete_organization_agent_webhook,
            AgentAccessError("denied"),
            403,
        ),
        (
            user_views.rotate_organization_agent_webhook_secret,
            AgentNotFoundError("missing"),
            404,
        ),
        (
            user_views.rotate_organization_agent_webhook_secret,
            AgentAccessError("denied"),
            403,
        ),
    ],
)
async def test_user_agent_webhook_views_translate_errors(
    func: object,
    error: Exception,
    status_code: int,
) -> None:
    args: list[object] = ["org_123", "agt_123"]
    if func is user_views.put_organization_agent_webhook:
        args.append(AgentWebhookConfigPayload(webhook_url="https://hooks.example/tool"))

    with pytest.raises(HTTPException) as exc_info:
        await func(
            *args,
            session=object(),
            user_id="usr_123",
            organization_service=FakeOrganizationService(),
            webhook_service=FakeWebhookService(error=error),
        )

    assert exc_info.value.status_code == status_code
    assert exc_info.value.detail == str(error)

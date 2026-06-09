from __future__ import annotations

from types import SimpleNamespace

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
import jwt
import pytest

from app import dependencies
from app.auth import VerifiedSupabaseUser


def _request(**state_values: object) -> object:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(**state_values)))


def test_bearer_token_helpers_accept_and_reject_tokens() -> None:
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok")

    assert dependencies.get_bearer_token(None) is None
    assert dependencies.get_bearer_token(credentials) == "tok"
    assert dependencies.require_bearer_token("tok") == "tok"
    assert dependencies.require_user_bearer_token("tok") == "tok"

    with pytest.raises(HTTPException) as api_exc:
        dependencies.require_bearer_token(None)
    with pytest.raises(HTTPException) as user_exc:
        dependencies.require_user_bearer_token(None)

    assert api_exc.value.status_code == 401
    assert user_exc.value.status_code == 401


def test_missing_dependency_getters_raise_clear_errors() -> None:
    request = _request()

    with pytest.raises(RuntimeError, match="Database session factory"):
        dependencies.get_db_session_factory(request)
    request = _request(db_session_factory=object())
    with pytest.raises(RuntimeError, match="Invalid database session factory"):
        dependencies.get_db_session_factory(request)

    with pytest.raises(RuntimeError, match="Object store"):
        dependencies.get_source_snapshot_object_store(_request())
    with pytest.raises(HTTPException) as auth_exc:
        dependencies.get_supabase_jwt_verifier(_request())
    assert auth_exc.value.status_code == 503

    for getter in (
        dependencies.get_admin_service,
        dependencies.get_source_snapshot_service,
        dependencies.get_organization_service,
        dependencies.get_organization_credential_service,
        dependencies.get_storage_binding_service,
        dependencies.get_file_service,
        dependencies.get_agent_publishing_service,
        dependencies.get_agent_webhook_service,
        dependencies.get_session_service,
        dependencies.get_message_service,
        dependencies.get_cost_event_service,
        dependencies.get_billing_service,
        dependencies.get_workspace_archive_service,
        dependencies.get_temporal_client,
    ):
        with pytest.raises(RuntimeError, match="not configured"):
            getter(_request())


def test_dependency_getters_return_attached_services() -> None:
    service = object()

    assert (
        dependencies.get_source_snapshot_object_store(_request(object_store=service))
        is service
    )
    assert dependencies.get_admin_service(_request(admin_service=service)) is service
    assert (
        dependencies.get_source_snapshot_service(
            _request(source_snapshot_service=service)
        )
        is service
    )
    assert (
        dependencies.get_organization_service(_request(organization_service=service))
        is service
    )
    assert (
        dependencies.get_organization_credential_service(
            _request(organization_credential_service=service)
        )
        is service
    )
    assert (
        dependencies.get_storage_binding_service(
            _request(storage_binding_service=service)
        )
        is service
    )
    assert dependencies.get_file_service(_request(file_service=service)) is service
    assert (
        dependencies.get_agent_publishing_service(
            _request(agent_publishing_service=service)
        )
        is service
    )
    assert (
        dependencies.get_agent_webhook_service(_request(agent_webhook_service=service))
        is service
    )
    assert (
        dependencies.get_session_service(_request(session_service=service)) is service
    )
    assert (
        dependencies.get_message_service(_request(message_service=service)) is service
    )
    assert (
        dependencies.get_cost_event_service(_request(cost_event_service=service))
        is service
    )
    assert (
        dependencies.get_billing_service(_request(billing_service=service)) is service
    )
    assert (
        dependencies.get_workspace_archive_service(
            _request(workspace_archive_service=service)
        )
        is service
    )
    assert (
        dependencies.get_temporal_client(_request(temporal_client=service)) is service
    )


def test_auth_context_accessors_and_jwt_detection() -> None:
    auth_context = SimpleNamespace(
        organization_id="org_123",
        api_key_id="key_123",
        effective_user_id="user_123",
    )

    assert dependencies.get_principal_id(auth_context) == "org_123"
    assert dependencies.get_api_key_id(auth_context) == "key_123"
    assert dependencies.get_api_key_user_id(auth_context) == "user_123"
    assert dependencies._looks_like_jwt("a.b.c") is True
    assert dependencies._looks_like_jwt("plain") is False


class _Verifier:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def verify_access_token(self, token: str) -> VerifiedSupabaseUser:
        if self.error is not None:
            raise self.error
        return VerifiedSupabaseUser(
            subject="sup_123",
            email="user@example.test",
            display_name="User",
        )


def test_get_verified_user_translates_jwt_errors() -> None:
    verified = dependencies.get_verified_user("token", _Verifier())
    assert verified.subject == "sup_123"

    with pytest.raises(HTTPException) as exc_info:
        dependencies.get_verified_user("bad", _Verifier(jwt.InvalidTokenError()))

    assert exc_info.value.status_code == 401


class _AdminService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def require_admin_user_id(self, *args: object, **kwargs: object) -> str:
        if self.error is not None:
            raise self.error
        return "admin_123"


class _OrganizationService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def require_approved_user_id(self, *args: object, **kwargs: object) -> str:
        if self.error is not None:
            raise self.error
        return "user_123"


@pytest.mark.asyncio
async def test_user_id_dependencies_translate_permission_errors() -> None:
    verified = VerifiedSupabaseUser(
        subject="sup_123",
        email="user@example.test",
        display_name=None,
    )

    assert (
        await dependencies.get_admin_user_id(object(), verified, _AdminService())
        == "admin_123"
    )
    assert (
        await dependencies.get_current_user_id(
            object(),
            verified,
            _OrganizationService(),
        )
        == "user_123"
    )

    with pytest.raises(HTTPException) as admin_exc:
        await dependencies.get_admin_user_id(
            object(),
            verified,
            _AdminService(PermissionError("not admin")),
        )
    with pytest.raises(HTTPException) as user_exc:
        await dependencies.get_current_user_id(
            object(),
            verified,
            _OrganizationService(PermissionError("missing user")),
        )

    assert admin_exc.value.status_code == 403
    assert user_exc.value.status_code == 403

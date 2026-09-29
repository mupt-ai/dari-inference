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


def test_get_app_settings_falls_back_when_state_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = object()
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)

    assert dependencies.get_app_settings(_request()) is settings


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

    with pytest.raises(HTTPException) as auth_exc:
        dependencies.get_supabase_jwt_verifier(_request())
    assert auth_exc.value.status_code == 503

    for getter in (
        dependencies.get_admin_service,
        dependencies.get_organization_service,
        dependencies.get_organization_credential_service,
        dependencies.get_organization_credential_oauth_service,
        dependencies.get_model_router_service,
        dependencies.get_routing_activity_service,
        dependencies.get_eval_service,
        dependencies.get_cost_event_service,
        dependencies.get_routing_usage_recorder,
        dependencies.get_billing_service,
    ):
        with pytest.raises(RuntimeError, match="not configured"):
            getter(_request())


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

    async def require_user_id(self, *args: object, **kwargs: object) -> str:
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


@pytest.mark.asyncio
async def test_organization_route_auth_translates_jwt_verifier_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await dependencies.get_organization_route_auth_context(
            "org_123",
            _request(supabase_jwt_verifier=_Verifier(jwt.InvalidTokenError())),
            session=object(),
            token="a.b.c",
            organization_service=_OrganizationService(),
        )

    assert exc_info.value.status_code == 401


@pytest.mark.asyncio
async def test_organization_route_auth_translates_user_permission_errors() -> None:
    with pytest.raises(HTTPException) as exc_info:
        await dependencies.get_organization_route_auth_context(
            "org_123",
            _request(supabase_jwt_verifier=_Verifier()),
            session=object(),
            token="a.b.c",
            organization_service=_OrganizationService(PermissionError("denied")),
        )

    assert exc_info.value.status_code == 403

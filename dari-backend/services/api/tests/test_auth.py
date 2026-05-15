import asyncio
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from agent_host.db import Organization, OrganizationCreditGrant, User
from app.dependencies import require_bearer_token
from tests.helpers import build_test_app, build_test_client, install_test_supabase_user


def test_require_bearer_token_rejects_missing_token() -> None:
    with pytest.raises(HTTPException) as exc_info:
        require_bearer_token(None)

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Missing or invalid API key"


def test_require_bearer_token_returns_token_when_present() -> None:
    assert require_bearer_token("test_api_key") == "test_api_key"


def test_route_dependency_rejects_non_bearer_auth_scheme() -> None:
    app = build_test_app()
    router = APIRouter()

    @router.get("/protected")
    async def protected(token: str = Depends(require_bearer_token)) -> dict[str, str]:
        return {"token": token}

    app.include_router(router)

    with TestClient(app) as client:
        response = client.get("/protected", headers={"Authorization": "Basic abc"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid API key"


def test_route_dependency_accepts_bearer_auth_scheme() -> None:
    app = build_test_app()
    router = APIRouter()

    @router.get("/protected")
    async def protected(token: str = Depends(require_bearer_token)) -> dict[str, str]:
        return {"token": token}

    app.include_router(router)

    with TestClient(app) as client:
        response = client.get("/protected", headers={"Authorization": "Bearer abc"})

    assert response.status_code == 200
    assert response.json() == {"token": "abc"}


def test_auth_config_includes_web_cli_magic_link_config() -> None:
    with build_test_client(web_app_url="https://app.dari.test") as client:
        response = client.get("/v1/auth/config")

    assert response.status_code == 200
    assert response.json()["providers"] == ["google", "email"]
    assert response.json()["web_app_url"] == "https://app.dari.test"


def test_auth_userinfo_returns_identity_without_platform_bootstrap() -> None:
    with build_test_client() as client:
        user_token = install_test_supabase_user(
            client.app,
            token="header.userinfo.payload",
            subject="sup_userinfo_123",
            email="userinfo@example.test",
            display_name="User Info",
        )

        response = client.get(
            "/v1/auth/userinfo",
            headers={"Authorization": f"Bearer {user_token}"},
        )

        async def count_platform_rows() -> tuple[int, int, int]:
            async with client.app.state.db_session_factory() as session:
                users = await session.scalar(select(func.count()).select_from(User))
                organizations = await session.scalar(
                    select(func.count()).select_from(Organization),
                )
                credit_grants = await session.scalar(
                    select(func.count()).select_from(OrganizationCreditGrant),
                )
                return users or 0, organizations or 0, credit_grants or 0

        platform_rows = asyncio.run(count_platform_rows())

    assert response.status_code == 200
    assert response.json() == {
        "auth_subject": "sup_userinfo_123",
        "email": "userinfo@example.test",
        "display_name": "User Info",
    }
    assert platform_rows == (0, 0, 0)


def test_auth_userinfo_rejects_invalid_session() -> None:
    with build_test_client() as client:
        install_test_supabase_user(client.app, token="known-token")
        response = client.get(
            "/v1/auth/userinfo",
            headers={"Authorization": "Bearer unknown-token"},
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Missing or invalid user session"

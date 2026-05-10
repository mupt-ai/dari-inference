from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
import pytest
from fastapi import HTTPException

from app.dependencies import require_bearer_token
from tests.helpers import build_test_app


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

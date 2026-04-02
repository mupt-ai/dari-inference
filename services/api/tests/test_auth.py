import pytest
from fastapi import HTTPException

from app.dependencies import require_bearer_token


def test_require_bearer_token_rejects_missing_token() -> None:
    with pytest.raises(HTTPException) as exc_info:
        require_bearer_token(None)

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == "Missing or invalid API key"


def test_require_bearer_token_returns_token_when_present() -> None:
    assert require_bearer_token("test_api_key") == "test_api_key"

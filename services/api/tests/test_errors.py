from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel, field_validator

from tests.helpers import build_test_app


class Payload(BaseModel):
    value: str

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: str) -> str:
        raise ValueError("boom")


def test_request_validation_errors_return_json_safe_422_response() -> None:
    app = build_test_app()
    router = APIRouter()

    @router.post("/validate")
    async def validate(payload: Payload) -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post(
            "/validate",
            json={"value": "x"},
            headers={"X-Request-Id": "req_validate"},
        )

    assert response.status_code == 422
    assert response.json() == {
        "detail": "Request validation failed",
        "errors": [
            {
                "type": "value_error",
                "loc": ["body", "value"],
                "msg": "Value error, boom",
                "input": "x",
                "ctx": {"error": "boom"},
            }
        ],
        "request_id": "req_validate",
    }

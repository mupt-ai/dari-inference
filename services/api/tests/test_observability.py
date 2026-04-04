import logging
from io import StringIO
import json

from fastapi import APIRouter
from fastapi.testclient import TestClient
from fastapi.responses import StreamingResponse

from app.logging import JsonFormatter
from tests.helpers import build_test_app, build_test_client


def test_access_log_includes_request_id(caplog) -> None:
    caplog.set_level(logging.INFO)

    with build_test_client() as client:
        response = client.get("/healthz", headers={"X-Request-Id": "req_access_log"})

    assert response.status_code == 200

    access_logs = [
        record
        for record in caplog.records
        if record.name == "dari.api.access" and record.message == "request.completed"
    ]
    assert access_logs
    assert getattr(access_logs[-1], "request_id", None) == "req_access_log"
    assert getattr(access_logs[-1], "path", None) == "/healthz"
    assert getattr(access_logs[-1], "status_code", None) == 200
    assert not hasattr(access_logs[-1], "client_ip")


def test_cors_preflight_includes_request_id_and_access_log(caplog) -> None:
    caplog.set_level(logging.INFO)

    with build_test_client(
        cors_allow_origins=["https://app.example.com"],
    ) as client:
        response = client.options(
            "/healthz",
            headers={
                "Origin": "https://app.example.com",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://app.example.com"
    assert response.headers["X-Request-Id"].startswith("req_")

    access_logs = [
        record
        for record in caplog.records
        if record.name == "dari.api.access" and record.message == "request.completed"
    ]
    assert access_logs
    assert getattr(access_logs[-1], "method", None) == "OPTIONS"
    assert getattr(access_logs[-1], "path", None) == "/healthz"
    assert getattr(access_logs[-1], "status_code", None) == 200
    assert (
        getattr(access_logs[-1], "request_id", None) == response.headers["X-Request-Id"]
    )


def test_unhandled_exceptions_are_logged_with_request_id(caplog) -> None:
    app = build_test_app()
    router = APIRouter()

    @router.get("/boom")
    async def boom() -> None:
        raise RuntimeError("boom")

    app.include_router(router)

    caplog.set_level(logging.ERROR)

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/boom", headers={"X-Request-Id": "req_boom"})

    assert response.status_code == 500
    assert response.json()["detail"] == "Internal server error"
    assert response.json()["request_id"] == "req_boom"

    error_logs = [
        record
        for record in caplog.records
        if record.name == "dari.api.errors"
        and record.message == "request.unhandled_exception"
    ]
    assert error_logs
    assert getattr(error_logs[-1], "request_id", None) == "req_boom"
    assert getattr(error_logs[-1], "path", None) == "/boom"


def test_request_id_middleware_supports_streaming_responses() -> None:
    app = build_test_app()
    router = APIRouter()

    async def event_stream():
        yield "data: hello\n\n"

    @router.get("/stream")
    async def stream() -> StreamingResponse:
        return StreamingResponse(event_stream(), media_type="text/event-stream")

    app.include_router(router)

    with TestClient(app) as client:
        response = client.get("/stream", headers={"X-Request-Id": "req_stream"})

    assert response.status_code == 200
    assert response.headers["X-Request-Id"] == "req_stream"
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.text == "data: hello\n\n"


def test_json_formatter_includes_severity() -> None:
    logger = logging.getLogger("tests.logging")
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    try:
        logger.info("hello")
    finally:
        logger.removeHandler(handler)

    payload = json.loads(stream.getvalue())
    assert payload["severity"] == "INFO"
    assert payload["level"] == "INFO"
    assert payload["message"] == "hello"


def test_json_formatter_excludes_asyncio_task_name() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="tests.logging.task_name",
        level=logging.INFO,
        pathname=__file__,
        lineno=0,
        msg="hello",
        args=(),
        exc_info=None,
    )
    record.taskName = "Task-3"

    payload = json.loads(formatter.format(record))
    assert "taskName" not in payload


def test_json_formatter_excludes_uvicorn_color_message() -> None:
    formatter = JsonFormatter()
    record = logging.LogRecord(
        name="uvicorn.error",
        level=logging.INFO,
        pathname=__file__,
        lineno=0,
        msg="Started server process [12345]",
        args=(),
        exc_info=None,
    )
    record.color_message = "Started server process [\u001b[36m%d\u001b[0m]"

    payload = json.loads(formatter.format(record))
    assert payload["message"] == "Started server process [12345]"
    assert "color_message" not in payload

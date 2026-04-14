import logging

from app.__main__ import main
from app.logging import JsonFormatter, configure_logging
from tests.helpers import build_settings


def test_main_uses_structured_logging_for_uvicorn(monkeypatch) -> None:
    settings = build_settings(reload=False)
    captured: dict[str, object] = {}

    def fake_run(*args, **kwargs) -> None:
        captured["args"] = args
        captured["kwargs"] = kwargs

    monkeypatch.setattr("app.__main__.get_settings", lambda: settings)
    monkeypatch.setattr("app.__main__.uvicorn.run", fake_run)

    main()

    assert captured["args"] == ("app.main:create_app",)
    assert captured["kwargs"]["factory"] is True
    assert captured["kwargs"]["log_config"] is None
    assert captured["kwargs"]["access_log"] is False
    assert captured["kwargs"]["reload"] is False


def test_main_enables_reload_when_configured(monkeypatch) -> None:
    settings = build_settings(reload=True)
    captured: dict[str, object] = {}

    def fake_run(*args, **kwargs) -> None:
        captured["kwargs"] = kwargs

    monkeypatch.setattr("app.__main__.get_settings", lambda: settings)
    monkeypatch.setattr("app.__main__.uvicorn.run", fake_run)

    main()

    assert captured["kwargs"]["reload"] is True


def test_configure_logging_routes_uvicorn_error_to_root_json_handler() -> None:
    configure_logging(build_settings())

    root_logger = logging.getLogger()
    uvicorn_error = logging.getLogger("uvicorn.error")

    assert any(
        isinstance(handler.formatter, JsonFormatter) for handler in root_logger.handlers
    )
    assert uvicorn_error.handlers == []
    assert uvicorn_error.propagate is True

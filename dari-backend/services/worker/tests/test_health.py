from __future__ import annotations

from app import health


def test_health_handler_returns_ok() -> None:
    calls: list[object] = []

    class FakeWriter:
        def write(self, body: bytes) -> None:
            calls.append(("write", body))

    handler = object.__new__(health._HealthHandler)
    handler.wfile = FakeWriter()
    handler.send_response = lambda status: calls.append(("status", status))
    handler.end_headers = lambda: calls.append("headers")

    health._HealthHandler.do_GET(handler)
    health._HealthHandler.log_message(handler, "ignored")

    assert calls == [("status", 200), "headers", ("write", b"ok")]


def test_start_health_server_starts_daemon_thread(monkeypatch) -> None:
    calls: list[object] = []

    class FakeServer:
        def __init__(self, address: tuple[str, int], handler: object) -> None:
            calls.append(("server", address, handler))

        def serve_forever(self) -> None:
            calls.append("serve_forever")

    class FakeThread:
        def __init__(self, *, target: object, daemon: bool) -> None:
            self.target = target
            self.daemon = daemon
            calls.append(("thread", daemon))

        def start(self) -> None:
            calls.append("start")
            self.target()

    monkeypatch.setattr(health, "HTTPServer", FakeServer)
    monkeypatch.setattr(health.threading, "Thread", FakeThread)

    thread = health.start_health_server(9090)

    assert thread.daemon is True
    assert calls == [
        ("thread", True),
        "start",
        ("server", ("0.0.0.0", 9090), health._HealthHandler),
        "serve_forever",
    ]

"""Health server primitives for the worker container."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading


class HealthState:
    """Thread-safe liveness/readiness state for container probes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ready = False

    def mark_ready(self) -> None:
        with self._lock:
            self._ready = True

    def mark_not_ready(self) -> None:
        with self._lock:
            self._ready = False

    def is_ready(self) -> bool:
        with self._lock:
            return self._ready

    def response_for_path(self, path: str) -> tuple[HTTPStatus, bytes]:
        if path == "/livez":
            return HTTPStatus.OK, b"ok"
        if path == "/readyz":
            if self.is_ready():
                return HTTPStatus.OK, b"ok"
            return HTTPStatus.SERVICE_UNAVAILABLE, b"not_ready"
        return HTTPStatus.NOT_FOUND, b"not_found"


def start_health_server(port: int, state: HealthState) -> threading.Thread:
    """Start a background HTTP server for container health checks."""

    class _HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            status, body = state.response_for_path(self.path)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            return

    def serve() -> None:
        server = HTTPServer(("0.0.0.0", port), _HealthHandler)
        server.serve_forever()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return thread

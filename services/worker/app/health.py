"""Small health server for the worker container."""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer


class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args: object) -> None:
        return


def start_health_server(port: int) -> threading.Thread:
    """Start a background HTTP server for container health checks."""

    def serve() -> None:
        server = HTTPServer(("0.0.0.0", port), _HealthHandler)
        server.serve_forever()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return thread

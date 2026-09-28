"""The GRPO policy HTTP protocol, shared by every policy runtime.

A runtime only has to answer `health`, `sample`, and `update`; the transport,
request parsing, and bearer check live here so the GPU and Tinker servers
speak exactly the same protocol.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
from typing import Any, Protocol

from policy_requests import (
    SampleRequest,
    UpdateRequest,
    parse_sample_request,
    parse_update_request,
)


class PolicyRuntime(Protocol):
    def health(self) -> dict[str, Any]: ...

    def sample(self, request: SampleRequest) -> dict[str, Any]: ...

    def update(self, request: UpdateRequest) -> dict[str, Any]: ...


class PolicyHandler(BaseHTTPRequestHandler):
    runtime: PolicyRuntime
    max_body_bytes = 256 * 1024 * 1024

    def do_POST(self) -> None:
        # Mirrors the Modal server: when GRPO_POLICY_TOKEN is set, every
        # endpoint requires it as a bearer token.
        expected = os.environ.get("GRPO_POLICY_TOKEN")
        if expected and not secrets.compare_digest(
            self.headers.get("authorization", ""), f"Bearer {expected}"
        ):
            self._write_json(401, {"error": "Unauthorized"})
            return
        try:
            body = self._read_json()
            response = self._dispatch(body)
            self._write_json(200, response)
        except (ValueError, KeyError, TypeError) as error:
            self._write_json(400, {"error": str(error)})
        except Exception as error:
            self._write_json(500, {"error": f"{type(error).__name__}: {error}"})

    def _dispatch(self, body: dict[str, Any]) -> dict[str, Any]:
        if self.path == "/health":
            return self.runtime.health()
        if self.path == "/sample":
            return self.runtime.sample(parse_sample_request(body))
        if self.path == "/update":
            return self.runtime.update(parse_update_request(body))
        raise ValueError(f"unknown policy endpoint: {self.path}")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length", "0"))
        if length < 0 or length > self.max_body_bytes:
            raise ValueError("request body is too large")
        parsed = json.loads(self.rfile.read(length)) if length else {}
        if not isinstance(parsed, dict):
            raise ValueError("request body must be a JSON object")
        return parsed

    def _write_json(self, status: int, value: dict[str, Any]) -> None:
        encoded = json.dumps(value, separators=(",", ":")).encode("utf8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, format: str, *args: Any) -> None:
        print(f"policy-server {self.address_string()} {format % args}", flush=True)


def serve(runtime: PolicyRuntime, host: str, port: int) -> None:
    PolicyHandler.runtime = runtime
    # Threaded so concurrent trajectories' `/sample` calls are in flight at the
    # same time.
    server = ThreadingHTTPServer((host, port), PolicyHandler)
    print(
        json.dumps(
            {
                "kind": "grpo_policy_server_started",
                "host": host,
                "port": port,
                **runtime.health(),
            }
        ),
        flush=True,
    )
    server.serve_forever()

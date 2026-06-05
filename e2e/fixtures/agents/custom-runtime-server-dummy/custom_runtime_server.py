from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from typing import Any


def _server_port() -> int:
    for name in ("DARI_CUSTOM_RUNTIME_SERVER_PORT", "PORT"):
        value = os.environ.get(name)
        if value:
            return int(value)
    return 8787


class Handler(BaseHTTPRequestHandler):
    server_version = "DariCustomRuntimeServerE2E/1.0"

    def do_GET(self) -> None:
        if self.path != "/health":
            self.send_error(404)
            return
        self._send_json({"ok": True})

    def do_POST(self) -> None:
        if self.path != "/runtime/advance":
            self.send_error(404)
            return
        length = int(self.headers.get("content-length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        self._send_json(_advance(payload))

    def log_message(self, format: str, *args: object) -> None:
        return

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _advance(payload: dict[str, Any]) -> dict[str, Any]:
    tools = payload.get("tools") if isinstance(payload.get("tools"), list) else []
    skills = payload.get("skills") if isinstance(payload.get("skills"), list) else []
    input_payload = payload.get("input")
    input_type = input_payload.get("type") if isinstance(input_payload, dict) else None
    state_ref = payload.get("state_ref")
    state_json = state_ref.get("json") if isinstance(state_ref, dict) else None
    prior_turns = state_json.get("turns") if isinstance(state_json, dict) else 0
    if not isinstance(prior_turns, int):
        prior_turns = 0
    turn = prior_turns + 1

    tool_names = [
        item.get("name")
        for item in tools
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]
    skill_names = [
        item.get("name")
        for item in skills
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]
    manifest_port = os.environ.get("DARI_CUSTOM_RUNTIME_SERVER_MANIFEST_PORT", "")
    listen_port = _server_port()
    saw_state_ref = state_ref is not None
    text = (
        "custom-runtime-server-e2e "
        f"turn={turn} "
        f"input_type={input_type} "
        f"tool_count={len(tools)} "
        f"skill_count={len(skills)} "
        f"saw_read_tool={str('read' in tool_names).lower()} "
        f"saw_runtime_server_skill={str('runtime-server-fixture' in skill_names).lower()} "
        f"saw_state_ref={str(saw_state_ref).lower()} "
        f"manifest_port={manifest_port} "
        f"listen_port={listen_port}"
    )
    state = {
        "schema_version": 1,
        "json": {
            "turns": turn,
            "tool_count": len(tools),
            "skill_count": len(skills),
            "last_input_type": input_type,
            "last_listen_port": listen_port,
            "last_manifest_port": manifest_port,
        },
    }
    return {
        "state": state,
        "events": [
            {
                "type": "assistant.message_completed",
                "data": {"content": [{"type": "text", "text": text}]},
            }
        ],
        "action": {"type": "wait_for_user"},
    }


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", _server_port()), Handler).serve_forever()

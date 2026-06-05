"""Raw request body limit middleware."""

from __future__ import annotations

import asyncio
import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.schemas.openai_errors import build_error_response


class RequestBodyLimitMiddleware:
    """Reject oversized HTTP bodies before JSON validation."""

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or self.max_body_bytes <= 0:
            await self.app(scope, receive, send)
            return

        content_length = _content_length(scope)
        if content_length is not None and content_length > self.max_body_bytes:
            await _send_too_large(send, scope, self.max_body_bytes)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] != "http.request":
                await self.app(
                    scope, _BufferedReceive(_buffered_messages(body, message)), send
                )
                return

            chunk = message.get("body", b"")
            if chunk:
                body.extend(chunk)
                if len(body) > self.max_body_bytes:
                    await _send_too_large(send, scope, self.max_body_bytes)
                    return

            if not message.get("more_body", False):
                break

        await self.app(
            scope,
            _BufferedReceive(
                [
                    {
                        "type": "http.request",
                        "body": bytes(body),
                        "more_body": False,
                    }
                ]
            ),
            send,
        )


def _buffered_messages(body: bytearray, message: Message) -> list[Message]:
    if not body:
        return [message]
    return [
        {
            "type": "http.request",
            "body": bytes(body),
            "more_body": True,
        },
        message,
    ]


def _content_length(scope: Scope) -> int | None:
    headers = dict(scope.get("headers", []))
    raw_value = headers.get(b"content-length")
    if raw_value is None:
        return None
    try:
        return int(raw_value.decode("latin-1"))
    except ValueError:
        return None


class _BufferedReceive:
    """Replay buffered ASGI messages, then keep the receive channel open.

    Starlette's StreamingResponse listens for client disconnects after the
    request body has been consumed. Returning `http.disconnect` immediately
    cancels streaming responses in tests and in some ASGI servers, so the
    post-replay receive call intentionally waits until the response task is
    cancelled.
    """

    def __init__(self, messages: list[Message]) -> None:
        self._messages = messages
        self._index = 0

    async def __call__(self) -> Message:
        if self._index < len(self._messages):
            message = self._messages[self._index]
            self._index += 1
            return message
        await asyncio.Event().wait()
        return {"type": "http.disconnect"}


async def _send_too_large(
    send: Send,
    scope: Scope,
    max_body_bytes: int,
) -> None:
    request_id = scope.get("state", {}).get("request_id")
    body = json.dumps(
        build_error_response(
            message=(
                f"Request body exceeds the maximum size of {max_body_bytes} bytes."
            ),
            error_type="invalid_request_error",
            param=None,
            code="request_too_large",
            request_id=request_id if isinstance(request_id, str) else None,
        ),
        separators=(",", ":"),
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("latin-1")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})

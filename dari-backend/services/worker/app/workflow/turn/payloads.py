"""Pure payload helpers for session workflow turns."""

from __future__ import annotations

from agent_host.contracts import SessionTurnEvent, SessionTurnResult


def build_user_message(message_parts: list[dict]) -> dict[str, object]:
    """Build the Pi user-message payload for prepared message parts."""
    content: list[dict[str, object]] = []
    for part in message_parts:
        kind = part.get("type")
        if kind == "text":
            text = part.get("text")
            if isinstance(text, str) and text:
                content.append({"type": "text", "text": text})
        elif kind == "file":
            content.append(
                {"type": "text", "text": _attachment_reference(part, "file")}
            )
        elif kind == "image":
            content.append(
                {"type": "text", "text": _attachment_reference(part, "image")}
            )
            image = {
                "type": "image",
                "mimeType": part.get("mimeType") or part.get("content_type"),
                "bucket": part.get("bucket"),
                "storageKey": part.get("storage_key") or part.get("storageKey"),
                "fileId": part.get("file_id"),
            }
            content.append(
                {key: value for key, value in image.items() if value is not None}
            )
    if not content:
        content.append({"type": "text", "text": ""})
    return {"role": "user", "content": content}


def completed_turn_result(events: list[SessionTurnEvent]) -> SessionTurnResult:
    """Build a completed turn result from the latest assistant output event."""
    parts = _extract_assistant_completed_parts(events)
    if not parts:
        messages = _extract_agent_end_messages(events)
        parts = _extract_turn_output_parts(messages)
    return SessionTurnResult(
        status="completed",
        output={"parts": parts},
    )


def _attachment_reference(part: dict, kind: str) -> str:
    lines = [
        "Attached image available in the workspace."
        if kind == "image"
        else "Attached file available in the workspace.",
        f"file_id: {part.get('file_id')}",
        f"filename: {part.get('filename')}",
        f"workspace_path: {part.get('workspace_path')}",
    ]
    if part.get("content_type"):
        lines.append(f"content_type: {part.get('content_type')}")
    if isinstance(part.get("size_bytes"), int):
        lines.append(f"size_bytes: {part.get('size_bytes')}")
    if kind == "image":
        lines.append("This image is also included as native image input.")
    return "\n".join(lines)


def _extract_agent_end_messages(events: list[SessionTurnEvent]) -> list[object]:
    for event in reversed(events):
        if event.event_type == "pi.agent_end":
            messages = event.data.get("messages")
            return messages if isinstance(messages, list) else []
    return []


def _extract_assistant_completed_parts(
    events: list[SessionTurnEvent],
) -> list[dict[str, object]]:
    for event in reversed(events):
        if event.event_type != "assistant.message_completed":
            continue
        content = event.data.get("content")
        if not isinstance(content, list):
            continue
        parts = _extract_content_output_parts(content)
        if parts:
            return parts
    return []


def _extract_content_output_parts(content: list[object]) -> list[dict[str, object]]:
    parts: list[dict[str, object]] = []
    for item in content:
        if (
            isinstance(item, dict)
            and item.get("type") == "text"
            and isinstance(item.get("text"), str)
        ):
            parts.append({"type": "text", "text": item["text"]})
    return parts


def _extract_turn_output_parts(messages: list[object]) -> list[dict[str, object]]:
    parts: list[dict[str, object]] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        if message.get("role") == "assistant" and isinstance(
            message.get("content"), list
        ):
            for item in message["content"]:
                if (
                    isinstance(item, dict)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                ):
                    parts.append({"type": "text", "text": item["text"]})
        if message.get("role") == "toolResult":
            parts.append(
                {
                    "type": "tool_result",
                    "tool_call_id": message.get("toolCallId"),
                    "tool_name": message.get("toolName"),
                    "content": message.get("content"),
                    "is_error": bool(message.get("isError")),
                }
            )
    return parts

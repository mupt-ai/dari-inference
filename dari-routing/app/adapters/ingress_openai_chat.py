"""Translate OpenAI-compatible chat requests into router-core requests."""

from __future__ import annotations

from app.schemas.openai_chat import ChatCompletionRequest, RoutingRequestOptions
from app.schemas.routing import (
    NormalizedMessage,
    NormalizedRoutingRequest,
    ResponseMode,
    RoutingOptions,
)


def normalize_chat_completion_request(
    payload: ChatCompletionRequest,
    *,
    request_id: str,
) -> NormalizedRoutingRequest:
    """Translate an OpenAI-compatible request into the internal router shape."""
    return NormalizedRoutingRequest(
        request_id=request_id,
        requested_model=payload.model,
        messages=tuple(
            NormalizedMessage(
                role=message.role,
                content=message.content,
                tool_call_id=message.tool_call_id,
                tool_calls=tuple(message.tool_calls or ()),
                api=_extra_string(message, "api"),
                provider=_extra_string(message, "provider"),
                model_id=_extra_string(message, "model"),
            )
            for message in payload.messages
        ),
        response_mode=_response_mode(payload.stream),
        temperature=payload.temperature,
        top_p=payload.top_p,
        frequency_penalty=payload.frequency_penalty,
        max_tokens=payload.max_completion_tokens or payload.max_tokens,
        stop=_parse_stop(payload.stop),
        tools=tuple(_parse_tools(payload.tools)),
        tool_choice=_parse_tool_choice(payload.tool_choice),
        response_format=_parse_response_format(payload.response_format),
        reasoning_effort=payload.reasoning_effort,
        stream_include_usage=(
            False
            if payload.stream_options is None
            else payload.stream_options.include_usage
        ),
        metadata=payload.metadata,
        routing=_parse_routing_options(payload.routing),
        user=payload.user,
    )


def _response_mode(stream: bool) -> ResponseMode:
    return "stream" if stream else "buffered"


def _extra_string(message: object, field: str) -> str | None:
    model_extra = getattr(message, "model_extra", None)
    if not isinstance(model_extra, dict):
        return None
    value = model_extra.get(field)
    return value if isinstance(value, str) and value else None


def _parse_routing_options(value: RoutingRequestOptions | None) -> RoutingOptions:
    if value is None:
        return RoutingOptions()

    return RoutingOptions(
        present=True,
        candidate_models=tuple(value.candidate_models),
        instructions=value.instructions,
    )


def _parse_stop(value: str | list[str] | None) -> str | tuple[str, ...] | None:
    if value is None or isinstance(value, str):
        return value
    return tuple(value)


def _parse_tools(value: list[dict[str, object]] | None) -> list[dict[str, object]]:
    if value is None:
        return []

    tools: list[dict[str, object]] = []
    for tool in value:
        function = tool.get("function")
        if not isinstance(function, dict):
            raise RuntimeError("Validated tool is missing a function object.")
        name = function.get("name")
        if not isinstance(name, str):
            raise RuntimeError("Validated tool is missing a function name.")
        description = function.get("description")
        parameters = function.get("parameters")
        if parameters is not None and not isinstance(parameters, dict):
            raise RuntimeError(
                "Validated tool parameters must be a JSON schema object."
            )
        tools.append(
            {
                "name": name,
                "description": description if isinstance(description, str) else "",
                "parameters": parameters or {"type": "object", "properties": {}},
            }
        )
    return tools


def _parse_tool_choice(
    value: str | dict[str, object] | None,
) -> str | dict[str, object] | None:
    return value


def _parse_response_format(
    value: dict[str, object] | None,
) -> dict[str, object] | None:
    if value is None:
        return None

    if value.get("type") != "json_schema":
        return dict(value)

    json_schema = value.get("json_schema")
    if not isinstance(json_schema, dict):
        return dict(value)

    mapped_schema: dict[str, object] = {
        "name": json_schema.get("name"),
        "schema": json_schema.get("schema"),
    }
    for key in ("description", "strict"):
        if key in json_schema:
            mapped_schema[key] = json_schema[key]
    return {"type": "json_schema", "jsonSchema": mapped_schema}

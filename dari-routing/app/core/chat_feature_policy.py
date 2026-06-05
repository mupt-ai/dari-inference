"""Feature-field policy for OpenAI-compatible chat ingress."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.core.errors import UnsupportedRequestFieldError
from app.core.model_registry import ResolvedModel
from app.schemas.openai_chat import ChatCompletionRequest
from app.schemas.routing import NormalizedRoutingRequest

FieldTreatment = Literal["accepted", "provider_conditional", "rejected"]


@dataclass(frozen=True, slots=True)
class RequestFieldPolicy:
    """Public field support policy used by validation and future route filtering."""

    treatment: FieldTreatment
    reason: str = ""
    unsupported_apis: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ApiFeatureSupport:
    """Provider API behavior that affects request guarantees."""

    tools: bool = False
    force_specific_tool: bool = False
    json_object_response_format: bool = False
    unsupported_fields: frozenset[str] = frozenset()


API_FEATURE_SUPPORT: dict[str, ApiFeatureSupport] = {
    "openai-completions": ApiFeatureSupport(
        tools=True,
        force_specific_tool=True,
        json_object_response_format=True,
    ),
    "openai-responses": ApiFeatureSupport(
        tools=True,
        force_specific_tool=True,
        json_object_response_format=True,
        unsupported_fields=frozenset({"stop", "frequency_penalty"}),
    ),
    "azure-openai-responses": ApiFeatureSupport(
        tools=True,
        force_specific_tool=True,
        json_object_response_format=True,
        unsupported_fields=frozenset({"stop", "frequency_penalty"}),
    ),
    "anthropic-messages": ApiFeatureSupport(
        tools=True,
        force_specific_tool=True,
        unsupported_fields=frozenset({"top_p", "frequency_penalty"}),
    ),
    "bedrock-converse-stream": ApiFeatureSupport(
        tools=True,
        force_specific_tool=True,
        unsupported_fields=frozenset({"frequency_penalty"}),
    ),
    "google-generative-ai": ApiFeatureSupport(
        tools=True,
        json_object_response_format=True,
    ),
    "google-vertex": ApiFeatureSupport(
        tools=True,
        json_object_response_format=True,
    ),
    "mistral-conversations": ApiFeatureSupport(
        tools=True,
        force_specific_tool=True,
        json_object_response_format=True,
    ),
}


CHAT_COMPLETION_FIELD_POLICIES: dict[str, RequestFieldPolicy] = {
    "model": RequestFieldPolicy("accepted"),
    "messages": RequestFieldPolicy("accepted"),
    "stream": RequestFieldPolicy("accepted"),
    "temperature": RequestFieldPolicy("accepted"),
    "max_tokens": RequestFieldPolicy("accepted"),
    "max_completion_tokens": RequestFieldPolicy("accepted"),
    "reasoning_effort": RequestFieldPolicy("accepted"),
    "stream_options": RequestFieldPolicy("accepted"),
    "metadata": RequestFieldPolicy("accepted"),
    "routing": RequestFieldPolicy("accepted"),
    "user": RequestFieldPolicy("accepted"),
    "tools": RequestFieldPolicy("accepted"),
    "tool_choice": RequestFieldPolicy("provider_conditional"),
    "stop": RequestFieldPolicy(
        "provider_conditional",
        unsupported_apis=frozenset(
            api
            for api, support in API_FEATURE_SUPPORT.items()
            if "stop" in support.unsupported_fields
        ),
    ),
    "top_p": RequestFieldPolicy(
        "provider_conditional",
        unsupported_apis=frozenset(
            api
            for api, support in API_FEATURE_SUPPORT.items()
            if "top_p" in support.unsupported_fields
        ),
    ),
    "frequency_penalty": RequestFieldPolicy(
        "provider_conditional",
        unsupported_apis=frozenset(
            api
            for api, support in API_FEATURE_SUPPORT.items()
            if "frequency_penalty" in support.unsupported_fields
        ),
    ),
    "response_format": RequestFieldPolicy("provider_conditional"),
}

REJECTED_CHAT_COMPLETION_FIELDS = {
    key: RequestFieldPolicy("rejected", reason=value)
    for key, value in {
        "logit_bias": "Provider-specific token IDs are not normalized by the MVP.",
        "logprobs": "Pi-AI does not normalize token logprobs today.",
        "n": "The router currently returns exactly one assistant message.",
        "parallel_tool_calls": "Deferred until provider stream compatibility is tested.",
        "presence_penalty": "Provider-specific penalty behavior is not normalized by the MVP.",
        "seed": "Provider-dependent determinism is not exposed in the MVP.",
        "top_logprobs": "Pi-AI does not normalize token logprobs today.",
    }.items()
}

CHAT_COMPLETION_FIELD_POLICIES.update(REJECTED_CHAT_COMPLETION_FIELDS)


def validate_chat_completion_feature_fields(payload: ChatCompletionRequest) -> None:
    """Validate supported feature field shapes before normalization."""
    _validate_stop(payload)
    _validate_tools(payload)
    _validate_tool_choice(payload)
    _validate_response_format(payload)


def validate_model_feature_support(
    request: NormalizedRoutingRequest,
    model: ResolvedModel,
) -> None:
    """Reject requested behavior that the selected Pi API adapter cannot honor."""
    error = model_feature_support_error(request, model)
    if error is not None:
        raise error


def model_feature_support_error(
    request: NormalizedRoutingRequest,
    model: ResolvedModel,
) -> UnsupportedRequestFieldError | None:
    """Return the first model capability error for a request, if any."""
    support = _api_feature_support(model.api)
    if request.stop is not None:
        error = _api_unsupported_error("stop", model)
        if error is not None:
            return error
    if request.top_p is not None:
        error = _api_unsupported_error("top_p", model)
        if error is not None:
            return error
    if request.frequency_penalty is not None:
        error = _api_unsupported_error("frequency_penalty", model)
        if error is not None:
            return error
    if request.tools and not support.tools:
        return _unsupported_for_model(
            "tools",
            model,
            f"`{model.public_id}` uses `{model.api}`, which does not support tools.",
        )
    if request.tool_choice is not None:
        error = _model_tool_choice_error(request, model)
        if error is not None:
            return error
    if request.response_format is not None:
        error = _model_response_format_error(request, model)
        if error is not None:
            return error
    return None


def _validate_stop(payload: ChatCompletionRequest) -> None:
    if payload.stop is None:
        return
    stop = payload.stop if isinstance(payload.stop, list) else [payload.stop]
    if len(stop) > 4:
        raise UnsupportedRequestFieldError(
            "stop",
            "`stop` may contain at most four stop sequences.",
            code="invalid_request",
        )
    for index, item in enumerate(stop):
        if not item:
            param = "stop" if isinstance(payload.stop, str) else f"stop[{index}]"
            raise UnsupportedRequestFieldError(
                param,
                f"`{param}` must be a non-empty string.",
                code="invalid_request",
            )


def _validate_tools(payload: ChatCompletionRequest) -> None:
    if payload.tools is None:
        return
    for index, tool in enumerate(payload.tools):
        _validate_request_tool(tool, f"tools[{index}]")


def _validate_request_tool(tool: dict[str, object], param: str) -> None:
    if set(tool) != {"type", "function"}:
        raise UnsupportedRequestFieldError(
            param,
            f"`{param}` must contain only `type` and `function`.",
            code="invalid_tool",
        )
    if tool.get("type") != "function":
        raise UnsupportedRequestFieldError(
            f"{param}.type",
            "Only OpenAI-compatible function tools are supported. "
            "OpenRouter server tools are not supported by the routing MVP.",
            code="unsupported_tool_type",
        )

    function = tool.get("function")
    if not isinstance(function, dict):
        raise UnsupportedRequestFieldError(
            f"{param}.function",
            f"`{param}.function` must be an object.",
            code="invalid_tool",
        )
    allowed_keys = {"name", "description", "parameters", "strict"}
    if not set(function) <= allowed_keys:
        raise UnsupportedRequestFieldError(
            f"{param}.function",
            f"`{param}.function` may only contain {', '.join(sorted(allowed_keys))}.",
            code="invalid_tool",
        )

    name = function.get("name")
    if not isinstance(name, str) or not name:
        raise UnsupportedRequestFieldError(
            f"{param}.function.name",
            f"`{param}.function.name` must be a non-empty string.",
            code="invalid_tool",
        )
    description = function.get("description")
    if description is not None and not isinstance(description, str):
        raise UnsupportedRequestFieldError(
            f"{param}.function.description",
            f"`{param}.function.description` must be a string.",
            code="invalid_tool",
        )
    parameters = function.get("parameters")
    if parameters is not None and not isinstance(parameters, dict):
        raise UnsupportedRequestFieldError(
            f"{param}.function.parameters",
            f"`{param}.function.parameters` must be a JSON schema object.",
            code="invalid_tool",
        )
    strict = function.get("strict")
    if strict is True:
        raise UnsupportedRequestFieldError(
            f"{param}.function.strict",
            "Strict tool schemas are not supported by the routing MVP.",
            code="unsupported_tool_strict",
        )
    if strict is not None and strict is not False:
        raise UnsupportedRequestFieldError(
            f"{param}.function.strict",
            f"`{param}.function.strict` must be a boolean.",
            code="invalid_tool",
        )


def _validate_tool_choice(payload: ChatCompletionRequest) -> None:
    if payload.tool_choice is None:
        return
    if isinstance(payload.tool_choice, str):
        if payload.tool_choice not in {"auto", "none", "required"}:
            raise UnsupportedRequestFieldError(
                "tool_choice",
                "`tool_choice` must be `auto`, `none`, `required`, or a function choice object.",
                code="invalid_tool_choice",
            )
        if payload.tool_choice == "required" and not payload.tools:
            raise UnsupportedRequestFieldError(
                "tool_choice",
                "`tool_choice: required` requires at least one function tool.",
                code="invalid_tool_choice",
            )
        return

    if set(payload.tool_choice) != {"type", "function"}:
        raise UnsupportedRequestFieldError(
            "tool_choice",
            "`tool_choice` function objects must contain only `type` and `function`.",
            code="invalid_tool_choice",
        )
    if payload.tool_choice.get("type") != "function":
        raise UnsupportedRequestFieldError(
            "tool_choice.type",
            "`tool_choice.type` must be `function`.",
            code="invalid_tool_choice",
        )
    function = payload.tool_choice.get("function")
    if not isinstance(function, dict) or set(function) != {"name"}:
        raise UnsupportedRequestFieldError(
            "tool_choice.function",
            "`tool_choice.function` must contain only `name`.",
            code="invalid_tool_choice",
        )
    name = function.get("name")
    if not isinstance(name, str) or not name:
        raise UnsupportedRequestFieldError(
            "tool_choice.function.name",
            "`tool_choice.function.name` must be a non-empty string.",
            code="invalid_tool_choice",
        )
    tool_names = _tool_names(payload)
    if name not in tool_names:
        raise UnsupportedRequestFieldError(
            "tool_choice.function.name",
            f"`tool_choice.function.name` must match one of the request tools: {', '.join(sorted(tool_names))}.",
            code="invalid_tool_choice",
        )


def _tool_names(payload: ChatCompletionRequest) -> set[str]:
    names: set[str] = set()
    for tool in payload.tools or []:
        function = tool.get("function")
        if isinstance(function, dict) and isinstance(function.get("name"), str):
            names.add(str(function["name"]))
    return names


def _validate_response_format(payload: ChatCompletionRequest) -> None:
    if payload.response_format is None:
        return
    response_type = payload.response_format.get("type")
    if response_type not in {"text", "json_object", "json_schema"}:
        raise UnsupportedRequestFieldError(
            "response_format.type",
            "`response_format.type` must be `text`, `json_object`, or `json_schema`.",
            code="unsupported_response_format",
        )
    if response_type in {"text", "json_object"}:
        if set(payload.response_format) != {"type"}:
            raise UnsupportedRequestFieldError(
                "response_format",
                f"`response_format` with type `{response_type}` may only contain `type`.",
                code="invalid_response_format",
            )
        return

    if set(payload.response_format) != {"type", "json_schema"}:
        raise UnsupportedRequestFieldError(
            "response_format",
            "`response_format` with type `json_schema` must contain only `type` and `json_schema`.",
            code="invalid_response_format",
        )
    json_schema = payload.response_format.get("json_schema")
    if not isinstance(json_schema, dict):
        raise UnsupportedRequestFieldError(
            "response_format.json_schema",
            "`response_format.json_schema` must be an object.",
            code="invalid_response_format",
        )
    _validate_response_json_schema(json_schema)


def _validate_response_json_schema(json_schema: dict[str, object]) -> None:
    allowed_keys = {"name", "description", "schema", "strict"}
    if not set(json_schema) <= allowed_keys:
        raise UnsupportedRequestFieldError(
            "response_format.json_schema",
            "`response_format.json_schema` may only contain name, description, schema, and strict.",
            code="invalid_response_format",
        )
    name = json_schema.get("name")
    if not isinstance(name, str) or not name:
        raise UnsupportedRequestFieldError(
            "response_format.json_schema.name",
            "`response_format.json_schema.name` must be a non-empty string.",
            code="invalid_response_format",
        )
    description = json_schema.get("description")
    if description is not None and not isinstance(description, str):
        raise UnsupportedRequestFieldError(
            "response_format.json_schema.description",
            "`response_format.json_schema.description` must be a string.",
            code="invalid_response_format",
        )
    schema = json_schema.get("schema")
    if not isinstance(schema, dict):
        raise UnsupportedRequestFieldError(
            "response_format.json_schema.schema",
            "`response_format.json_schema.schema` must be a JSON schema object.",
            code="invalid_response_format",
        )
    strict = json_schema.get("strict")
    if strict is not None and not isinstance(strict, bool):
        raise UnsupportedRequestFieldError(
            "response_format.json_schema.strict",
            "`response_format.json_schema.strict` must be a boolean.",
            code="invalid_response_format",
        )


def _api_unsupported_error(
    field: str,
    model: ResolvedModel,
) -> UnsupportedRequestFieldError | None:
    policy = CHAT_COMPLETION_FIELD_POLICIES[field]
    if model.api in policy.unsupported_apis:
        return _unsupported_for_model(
            field,
            model,
            f"`{field}` is not supported by `{model.public_id}` because it uses `{model.api}`.",
        )
    return None


def _model_tool_choice_error(
    request: NormalizedRoutingRequest,
    model: ResolvedModel,
) -> UnsupportedRequestFieldError | None:
    if request.tool_choice is not None and not request.tools:
        return _unsupported_for_model(
            "tool_choice",
            model,
            "`tool_choice` requires at least one function tool.",
        )
    support = _api_feature_support(model.api)
    if isinstance(request.tool_choice, dict) and not support.force_specific_tool:
        return _unsupported_for_model(
            "tool_choice",
            model,
            f"`{model.public_id}` uses `{model.api}`, which does not support forcing a specific tool.",
        )
    return None


def _model_response_format_error(
    request: NormalizedRoutingRequest,
    model: ResolvedModel,
) -> UnsupportedRequestFieldError | None:
    response_format = request.response_format or {}
    response_type = response_format.get("type")
    support = _api_feature_support(model.api)
    if response_type == "json_object" and not support.json_object_response_format:
        return _unsupported_for_model(
            "response_format",
            model,
            f"`{model.public_id}` uses `{model.api}`, which supports schema-based JSON output but not `json_object` mode.",
        )
    return None


def _api_feature_support(api: str) -> ApiFeatureSupport:
    return API_FEATURE_SUPPORT.get(api, ApiFeatureSupport())


def _unsupported_for_model(
    field: str,
    model: ResolvedModel,
    message: str,
) -> UnsupportedRequestFieldError:
    return UnsupportedRequestFieldError(
        field,
        (
            f"{message} Selected model `{model.public_id}` "
            f"(provider `{model.provider}`, api `{model.api}`)."
        ),
        code="unsupported_field_for_model",
    )

"""Public request-field policy for OpenAI-compatible ingress."""

from __future__ import annotations

from app.core.errors import UnsupportedRequestFieldError
from app.schemas.openai_chat import ChatCompletionRequest

DEFERRED_CHAT_COMPLETION_FIELDS = {
    "frequency_penalty": "Deferred until pi-ai adds normalized frequency penalty support.",
    "logit_bias": "Provider-specific token IDs are not normalized by the MVP.",
    "logprobs": "Pi-AI does not normalize token logprobs today.",
    "max_completion_tokens": "Deferred until max-token policy is wired through pi-ai.",
    "max_tokens": "Deferred until max-token policy is wired through pi-ai.",
    "n": "The router currently returns exactly one assistant message.",
    "parallel_tool_calls": "Deferred until provider stream compatibility is tested.",
    "presence_penalty": "Provider-specific penalty behavior is not normalized by the MVP.",
    "reasoning_effort": "Provider-conditional reasoning controls are not wired yet.",
    "response_format": "Deferred until pi-ai adds structured-output support.",
    "seed": "Provider-dependent determinism is not exposed in the MVP.",
    "stop": "Deferred until pi-ai adds normalized stop-sequence support.",
    "stream_options": "Usage-in-stream output is not wired yet.",
    "tool_choice": "Tool-choice policy is not wired yet.",
    "tools": "Tool definitions are not wired through OpenAI-compatible ingress yet.",
    "top_logprobs": "Pi-AI does not normalize token logprobs today.",
    "top_p": "Deferred until pi-ai adds normalized top-p support.",
}


def validate_chat_completion_fields(payload: ChatCompletionRequest) -> None:
    """Reject unsupported fields explicitly instead of silently ignoring them."""
    extra_fields = sorted(payload.model_extra)
    for field in extra_fields:
        reason = DEFERRED_CHAT_COMPLETION_FIELDS.get(field)
        if reason is not None:
            msg = (
                f"`{field}` is not supported by the current Dari routing MVP. {reason}"
            )
            raise UnsupportedRequestFieldError(field, msg)

        msg = f"`{field}` is not a supported chat completion field."
        raise UnsupportedRequestFieldError(field, msg)

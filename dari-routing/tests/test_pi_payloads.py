"""Tests for Pi context/options payload mapping."""

from __future__ import annotations

from app.adapters.ingress_openai_chat import normalize_chat_completion_request
from app.core.pi_payloads import build_pi_context, build_pi_options
from app.schemas.openai_chat import ChatCompletionRequest


def test_openai_messages_convert_to_pi_context_and_options() -> None:
    payload = ChatCompletionRequest.model_validate(
        {
            "model": "openai/gpt-4.1-mini",
            "messages": [
                {"role": "system", "content": "Be concise."},
                {"role": "user", "content": "What is 2+2?"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "lookup",
                                "arguments": '{"query":"2+2"}',
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_1",
                    "content": "4",
                },
            ],
            "temperature": 0.1,
            "max_completion_tokens": 64,
            "reasoning_effort": "medium",
            "metadata": {"trace": "trace_123"},
            "user": "user_123",
        }
    )
    request = normalize_chat_completion_request(payload, request_id="req_123")

    context = build_pi_context(request)
    options = build_pi_options(request, provider_api_key="provider-key")

    assert context["systemPrompt"] == "Be concise."
    messages = context["messages"]
    assert isinstance(messages, list)
    assert messages[0]["role"] == "user"
    assert messages[0]["content"] == "What is 2+2?"
    assert messages[1]["role"] == "assistant"
    assert messages[1]["api"] == "openai-compatible-history"
    assert messages[1]["provider"] == "openai-compatible-history"
    assert messages[1]["model"] == "unknown"
    assert messages[1]["content"] == [
        {
            "type": "toolCall",
            "id": "call_1",
            "name": "lookup",
            "arguments": {"query": "2+2"},
        }
    ]
    assert messages[2]["role"] == "toolResult"
    assert messages[2]["toolCallId"] == "call_1"
    assert messages[2]["toolName"] == "lookup"
    assert messages[2]["content"] == [{"type": "text", "text": "4"}]
    assert options == {
        "metadata": {
            "trace": "trace_123",
            "user": "user_123",
            "request_id": "req_123",
        },
        "temperature": 0.1,
        "maxTokens": 64,
        "reasoning": "medium",
        "apiKey": "provider-key",
    }


def test_assistant_history_preserves_explicit_source_model_metadata() -> None:
    payload = ChatCompletionRequest.model_validate(
        {
            "model": "openai/gpt-4.1-mini",
            "messages": [
                {
                    "role": "assistant",
                    "content": "cached answer",
                    "provider": "anthropic",
                    "api": "anthropic-messages",
                    "model": "claude-sonnet-4-5",
                }
            ],
        }
    )
    request = normalize_chat_completion_request(payload, request_id="req_123")

    context = build_pi_context(request)

    messages = context["messages"]
    assert isinstance(messages, list)
    assert messages[0]["provider"] == "anthropic"
    assert messages[0]["api"] == "anthropic-messages"
    assert messages[0]["model"] == "claude-sonnet-4-5"


def test_openai_data_url_image_content_converts_to_pi_image_block() -> None:
    payload = ChatCompletionRequest.model_validate(
        {
            "model": "openrouter/x-ai/grok-4.3",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "describe"},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64,aGVsbG8=",
                            },
                        },
                    ],
                }
            ],
        }
    )
    request = normalize_chat_completion_request(payload, request_id="req_123")

    context = build_pi_context(request)

    messages = context["messages"]
    assert isinstance(messages, list)
    assert messages[0]["content"] == [
        {"type": "text", "text": "describe"},
        {"type": "image", "mimeType": "image/png", "data": "aGVsbG8="},
    ]


def test_feature_fields_convert_to_pi_context_and_options() -> None:
    payload = ChatCompletionRequest.model_validate(
        {
            "model": "openrouter/openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hello"}],
            "top_p": 0.7,
            "frequency_penalty": 0.3,
            "stop": "END",
            "tools": [
                {
                    "type": "function",
                    "function": {
                        "name": "lookup",
                        "description": "Lookup a value.",
                        "parameters": {
                            "type": "object",
                            "properties": {"query": {"type": "string"}},
                        },
                    },
                }
            ],
            "tool_choice": {"type": "function", "function": {"name": "lookup"}},
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "answer",
                    "description": "Answer payload.",
                    "schema": {
                        "type": "object",
                        "properties": {"answer": {"type": "string"}},
                    },
                    "strict": True,
                },
            },
        }
    )
    request = normalize_chat_completion_request(payload, request_id="req_123")

    context = build_pi_context(request)
    options = build_pi_options(request, provider_api_key="provider-key")

    assert context["tools"] == [
        {
            "name": "lookup",
            "description": "Lookup a value.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
            },
        }
    ]
    assert options["topP"] == 0.7
    assert options["frequencyPenalty"] == 0.3
    assert options["stop"] == "END"
    assert options["toolChoice"] == {
        "type": "function",
        "function": {"name": "lookup"},
    }
    assert options["responseFormat"] == {
        "type": "json_schema",
        "jsonSchema": {
            "name": "answer",
            "description": "Answer payload.",
            "schema": {
                "type": "object",
                "properties": {"answer": {"type": "string"}},
            },
            "strict": True,
        },
    }

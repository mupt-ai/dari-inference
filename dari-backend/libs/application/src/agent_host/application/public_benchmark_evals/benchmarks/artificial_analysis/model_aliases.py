"""Reviewed Artificial Analysis model aliases for router model slugs."""

from __future__ import annotations

from collections.abc import Mapping


ARTIFICIAL_ANALYSIS_MODEL_ALIASES: Mapping[str, tuple[str, ...]] = {
    "openai/gpt-5.5-pro": ("gpt-5-5-pro",),
    "openai/gpt-5.5": (
        "gpt-5-5",
        "gpt-5-5-high",
        "gpt-5-5-medium",
        "gpt-5-5-low",
        "gpt-5-5-non-reasoning",
    ),
    "openai/gpt-4.1-mini": ("gpt-4-1-mini",),
    "openai/o3": ("o3",),
    "openai/o4-mini": (
        "o4-mini-high",
        "o4-mini",
    ),
    "openai/gpt-5.4-mini": (
        "gpt-5-4-mini",
        "gpt-5-4-mini-medium",
        "gpt-5-4-mini-non-reasoning",
    ),
    "openai/gpt-5.4-nano": (
        "gpt-5-4-nano",
        "gpt-5-4-nano-medium",
        "gpt-5-4-nano-non-reasoning",
    ),
    "anthropic/claude-fable-5": ("claude-fable-5",),
    "anthropic/claude-opus-4-8": ("claude-opus-4-8",),
    "anthropic/claude-sonnet-4-6": (
        "claude-sonnet-4-6-adaptive",
        "claude-sonnet-4-6",
        "claude-sonnet-4-6-non-reasoning-low-effort",
    ),
    "anthropic/claude-haiku-4-5": (
        "claude-4-5-haiku-reasoning",
        "claude-4-5-haiku",
    ),
    "openrouter/google/gemini-3.1-pro-preview": ("gemini-3-1-pro-preview",),
    "openrouter/google/gemini-3.5-flash": (
        "gemini-3-5-flash",
        "gemini-3-5-flash-medium",
    ),
    "openrouter/google/gemini-2.5-pro": (
        "gemini-2-5-pro",
        "gemini-2-5-pro-exp-03-25",
    ),
    "openrouter/x-ai/grok-4.3": (
        "grok-4-3-high",
        "grok-4-3",
        "grok-4-3-medium",
        "grok-4-3-low",
        "grok-4-3-non-reasoning",
    ),
    "openrouter/qwen/qwen3.7-max": ("qwen3-7-max",),
    "openrouter/deepseek/deepseek-v4-pro": (
        "deepseek-v4-pro",
        "deepseek-v4-pro-high",
        "deepseek-v4-pro-non-reasoning",
    ),
    "openrouter/moonshotai/kimi-k2.6": (
        "kimi-k2-6",
        "kimi-k2-6-non-reasoning",
    ),
}

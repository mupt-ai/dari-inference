"""Pi/Dari model slug aliases for Vals AI benchmark rows."""

from __future__ import annotations

VALS_AI_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("openai/gpt-5.5", "openai/gpt-5.5-high"),
    "openai/gpt-4.1-mini": (
        "openai/gpt-4.1-mini",
        "openai/gpt-4.1-mini-2025-04-14",
    ),
    "openai/o3": ("openai/o3", "openai/o3-2025-04-16"),
    "openai/o4-mini": ("openai/o4-mini", "openai/o4-mini-2025-04-16"),
    "openai/gpt-5.4-mini": (
        "openai/gpt-5.4-mini",
        "openai/gpt-5.4-mini-2026-03-17",
    ),
    "openai/gpt-5.4-nano": (
        "openai/gpt-5.4-nano",
        "openai/gpt-5.4-nano-2026-03-17",
    ),
    "anthropic/claude-fable-5": ("anthropic/claude-fable-5",),
    "anthropic/claude-opus-4-8": ("anthropic/claude-opus-4-8",),
    "anthropic/claude-sonnet-4-6": ("anthropic/claude-sonnet-4-6",),
    "anthropic/claude-sonnet-4-5": ("anthropic/claude-sonnet-4-5",),
    "anthropic/claude-haiku-4-5": (
        "anthropic/claude-haiku-4-5",
        "anthropic/claude-haiku-4-5-20251001",
        "anthropic/claude-haiku-4-5-20251001-thinking",
    ),
    "openrouter/google/gemini-3.1-pro-preview": (
        "google/gemini-3.1-pro-preview",
        "google/gemini-3.1-pro-preview-02-26",
        "google/gemini-3.1-pro-preview-2026-02-26",
    ),
    "openrouter/google/gemini-3.5-flash": ("google/gemini-3.5-flash",),
    "openrouter/google/gemini-2.5-pro": (
        "google/gemini-2.5-pro",
        "google/gemini-2.5-pro-exp-03-25",
        "google/gemini-2.5-pro-preview-03-25",
    ),
    "openrouter/x-ai/grok-4.3": (
        "grok/grok-4.3",
        "x-ai/grok-4.3",
        "xai/grok-4.3",
    ),
    "openrouter/qwen/qwen3.7-max": (
        "alibaba/qwen3.7-max",
        "qwen/qwen3.7-max",
    ),
    "openrouter/deepseek/deepseek-v4-pro": ("deepseek/deepseek-v4-pro",),
    "openrouter/moonshotai/kimi-k2.6": (
        "kimi/kimi-k2.6",
        "kimi/kimi-k2.6-thinking",
        "moonshotai/kimi-k2.6",
    ),
}

"""Pi/Dari model slug aliases for Scale MCP Atlas rows."""

from __future__ import annotations

MCP_ATLAS_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("gpt-5.5 (xhigh)",),
    "openai/gpt-5.4-mini": ("gpt-5.4-mini (xhigh)",),
    "anthropic/claude-opus-4-8": ("claude-opus-4-8 (max)",),
    "anthropic/claude-sonnet-4-6": ("claude-sonnet-4-6",),
    "anthropic/claude-sonnet-4-5": ("claude-sonnet-4-5 (thinking)",),
    "anthropic/claude-haiku-4-5": ("claude-haiku-4-5",),
    "openrouter/google/gemini-3.1-pro-preview": ("gemini-3.1-pro-preview (high)",),
    "openrouter/google/gemini-3.5-flash": ("gemini-3.5-flash (high)",),
}

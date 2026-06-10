"""Pi/Dari model slug aliases for Scale AI benchmark rows."""

from __future__ import annotations

HIL_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5",),
    "anthropic/claude-opus-4-8": ("Claude Opus 4.8",),
    "openrouter/google/gemini-3.1-pro-preview": ("Gemini 3.1 Pro",),
    "openrouter/google/gemini-3.5-flash": ("Gemini 3.5 Flash",),
    "openrouter/moonshotai/kimi-k2.6": ("kimi-k2.6",),
}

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

SWE_BENCH_PRO_PRIVATE_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openrouter/google/gemini-3.1-pro-preview": ("gemini-3.1-pro (thinking)*",),
}

SWE_BENCH_PRO_PUBLIC_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "anthropic/claude-sonnet-4-5": ("claude-4-5-Sonnet",),
    "anthropic/claude-haiku-4-5": ("claude-4-5-haiku",),
    "openrouter/google/gemini-3.1-pro-preview": ("gemini-3.1-pro (thinking)*",),
}

SWE_ATLAS_QNA_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT 5.5 (Codex) xHigh",),
    "anthropic/claude-opus-4-8": ("Opus 4.8 (Claude Code)",),
    "anthropic/claude-sonnet-4-6": ("Sonnet 4.6 (Claude Code)",),
    "openrouter/google/gemini-3.1-pro-preview": ("Gemini 3.1 Pro (Mini-SWE-Agent)",),
}

SWE_ATLAS_REFACTORING_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5 (Codex) xHigh",),
    "anthropic/claude-opus-4-8": ("Opus 4.8 (Claude Code)",),
    "anthropic/claude-sonnet-4-6": ("Sonnet-4.6 (Claude Code)",),
    "openrouter/google/gemini-3.1-pro-preview": ("Gemini-3.1-Pro (Gemini CLI)",),
}

SWE_ATLAS_TW_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5 (Codex) xHigh",),
    "anthropic/claude-opus-4-8": ("Opus 4.8 (Claude Code)",),
    "anthropic/claude-sonnet-4-6": ("Sonnet-4.6 (Claude Code)",),
    "openrouter/google/gemini-3.1-pro-preview": ("Gemini-3.1-Pro (Mini-SWE)",),
}


"""Pi/Dari model slug aliases for Scale AI benchmark rows."""

from __future__ import annotations

HIL_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5",),
    "anthropic/claude-opus-4-8": ("Claude Opus 4.8",),
    "baseten/moonshotai/Kimi-K2.6": ("kimi-k2.6",),
}

MCP_ATLAS_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("gpt-5.5 (xhigh)",),
    "openai/gpt-5.4-mini": ("gpt-5.4-mini (xhigh)",),
    "anthropic/claude-opus-4-8": ("claude-opus-4-8 (max)",),
    "anthropic/claude-sonnet-4-6": ("claude-sonnet-4-6",),
    "anthropic/claude-sonnet-4-5": ("claude-sonnet-4-5 (thinking)",),
    "anthropic/claude-haiku-4-5": ("claude-haiku-4-5",),
}

SWE_BENCH_PRO_PRIVATE_MODEL_ALIASES: dict[str, tuple[str, ...]] = {}

SWE_BENCH_PRO_PUBLIC_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "anthropic/claude-sonnet-4-5": ("claude-4-5-Sonnet",),
    "anthropic/claude-haiku-4-5": ("claude-4-5-haiku",),
}

SWE_ATLAS_QNA_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT 5.5 (Codex) xHigh",),
    "anthropic/claude-opus-4-8": ("Opus 4.8 (Claude Code)",),
    "anthropic/claude-sonnet-4-6": ("Sonnet 4.6 (Claude Code)",),
}

SWE_ATLAS_REFACTORING_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5 (Codex) xHigh",),
    "anthropic/claude-opus-4-8": ("Opus 4.8 (Claude Code)",),
    "anthropic/claude-sonnet-4-6": ("Sonnet-4.6 (Claude Code)",),
}

SWE_ATLAS_TW_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5 (Codex) xHigh",),
    "anthropic/claude-opus-4-8": ("Opus 4.8 (Claude Code)",),
    "anthropic/claude-sonnet-4-6": ("Sonnet-4.6 (Claude Code)",),
}

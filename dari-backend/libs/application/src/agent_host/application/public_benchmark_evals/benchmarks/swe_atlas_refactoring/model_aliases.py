"""Pi/Dari model slug aliases for Scale SWE Atlas refactoring rows."""

from __future__ import annotations

SWE_ATLAS_REFACTORING_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5 (Codex) xHigh",),
    "anthropic/claude-opus-4-8": ("Opus 4.8 (Claude Code)",),
    "anthropic/claude-sonnet-4-6": ("Sonnet-4.6 (Claude Code)",),
    "openrouter/google/gemini-3.1-pro-preview": ("Gemini-3.1-Pro (Gemini CLI)",),
}

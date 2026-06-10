"""Pi/Dari model slug aliases for Scale HiL-Bench rows."""

from __future__ import annotations

HIL_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/gpt-5.5": ("GPT-5.5",),
    "anthropic/claude-opus-4-8": ("Claude Opus 4.8",),
    "openrouter/google/gemini-3.1-pro-preview": ("Gemini 3.1 Pro",),
    "openrouter/google/gemini-3.5-flash": ("Gemini 3.5 Flash",),
    "openrouter/moonshotai/kimi-k2.6": ("kimi-k2.6",),
}

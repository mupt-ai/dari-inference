"""Pi/Dari model slug aliases for SWE-bench rows."""

from __future__ import annotations

SWE_BENCH_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    "openai/o3": ("mini-SWE-agent + o3",),
    "openai/o4-mini": ("mini-SWE-agent + o4-mini",),
    "openai/gpt-5.4-mini": ("mini-SWE-agent + GPT-5 mini",),
    "openai/gpt-5.4-nano": ("mini-SWE-agent + GPT-5 nano",),
    "anthropic/claude-haiku-4-5": ("mini-SWE-agent + Claude 4.5 Haiku",),
    "openrouter/google/gemini-3.1-pro-preview": (
        "mini-SWE-agent + Gemini 3 Pro Preview",
    ),
    "openrouter/google/gemini-3.5-flash": ("mini-SWE-agent + Gemini 3 Flash",),
}

"""Qwen family: `enable_thinking` templating and the `</think>` protocol."""

from __future__ import annotations

from typing import Any

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

from model_family import (
    encoded_text_ids,
    load_base_with_adapter,
    special_token_id,
    template_token_ids,
)

THINKING_END_TOKEN = "</think>"

# The Qwen3 report's sanctioned budget-exhaustion protocol: when thinking hits
# the budget, this transition is inserted before the closer so the model
# commits to an answer from its accumulated reasoning instead of being cut off
# mid-thought. The ability is emergent from thinking-mode fusion, not trained,
# but it is the interface the model family is documented to honor.
THINKING_TRUNCATION_TEXT = (
    "\nConsidering the limited time by the user, I have to give the solution"
    " based on the thinking directly now.\n"
)


class QwenFamily:
    name = "qwen"

    def __init__(self, reasoning_effort: str | None = None) -> None:
        self.reasoning_effort = reasoning_effort

    def load(
        self,
        model_name: str,
        adapter: str | None,
        *,
        trainable: bool,
        lora_r: int,
        lora_alpha: int,
    ) -> tuple[Any, Any]:
        tokenizer = AutoTokenizer.from_pretrained(model_name)
        model = load_base_with_adapter(
            _base_model,
            model_name,
            adapter,
            trainable=trainable,
            lora_r=lora_r,
            lora_alpha=lora_alpha,
            lora_target_modules="all-linear",
        )
        return tokenizer, model

    def prompt_token_ids(
        self, tokenizer: Any, messages: list[dict[str, Any]], thinking: bool
    ) -> list[int]:
        if self.reasoning_effort is None:
            return template_token_ids(tokenizer, messages, enable_thinking=thinking)
        return template_token_ids(
            tokenizer,
            messages,
            enable_thinking=thinking,
            reasoning_effort=self.reasoning_effort,
        )

    def thinking_stop_token_id(self, tokenizer: Any) -> int:
        """Sampling always terminates thinking with this exact token, so a
        tokenizer without it cannot support a thinking budget and must say so
        rather than silently routing without one."""
        return special_token_id(tokenizer, THINKING_END_TOKEN)

    def forced_thinking_suffix_ids(self, tokenizer: Any, stopped_early: bool) -> list[int]:
        closer = [self.thinking_stop_token_id(tokenizer)]
        if stopped_early:
            return closer
        return encoded_text_ids(tokenizer, THINKING_TRUNCATION_TEXT) + closer


def _base_model(model_name: str, quant: str) -> Any:
    return AutoModelForCausalLM.from_pretrained(
        model_name,
        dtype=torch.bfloat16,
        device_map="auto",
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
        )
        if quant == "nf4"
        else None,
    )

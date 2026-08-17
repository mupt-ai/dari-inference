"""Meta Muse family: `reasoning_strength` templating and the Harmony-style
`<|start|>assistant to=self<|message|>...<|eom|>` thinking protocol."""

from __future__ import annotations

from typing import Any

import torch
from transformers import AutoTokenizer

from model_family import (
    encoded_text_ids,
    load_base_with_adapter,
    special_token_id,
    template_token_ids,
)

REASONING_STRENGTHS = ("low", "medium", "high", "xhigh")

THINKING_END_TOKEN = "<|eom|>"

# The Muse chat template's generation prompt ends at a bare `<|start|>assistant`
# and the model then picks its recipient. Routing needs that choice pinned, so
# the recipient header is forced: `to=self` opens a thinking segment, `to=user`
# answers directly, and after thinking closes with <|eom|> the answer header is
# forced back in before the constrained action.
THINKING_HEADER_TEXT = " to=self<|message|>"
ANSWER_HEADER_TEXT = " to=user<|message|>"
POST_THINKING_HEADER_TEXT = "<|start|>assistant to=user<|message|>"

# Muse LoRA stays on the language model: the frozen perception encoder shares
# projection-module names (q_proj, k_proj, ...) with the text stack, so
# "all-linear" would silently attach adapters to vision layers too.
LORA_TARGET_MODULES = (
    r".*language_model\..*\.(q_proj|k_proj|v_proj|o_proj|gate_proj|up_proj|down_proj)$"
)


class MetaFamily:
    name = "meta"

    def __init__(self, reasoning_strength: str) -> None:
        if reasoning_strength not in REASONING_STRENGTHS:
            raise ValueError(
                f"Muse reasoning strength must be one of {REASONING_STRENGTHS},"
                f" got {reasoning_strength!r}"
            )
        self.reasoning_strength = reasoning_strength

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
            lora_target_modules=LORA_TARGET_MODULES,
        )
        return tokenizer, model

    def prompt_token_ids(
        self, tokenizer: Any, messages: list[dict[str, Any]], thinking: bool
    ) -> list[int]:
        prompt_ids = template_token_ids(
            tokenizer, messages, reasoning_strength=self.reasoning_strength
        )
        header = THINKING_HEADER_TEXT if thinking else ANSWER_HEADER_TEXT
        return prompt_ids + encoded_text_ids(tokenizer, header)

    def thinking_stop_token_id(self, tokenizer: Any) -> int:
        return special_token_id(tokenizer, THINKING_END_TOKEN)

    def forced_thinking_suffix_ids(self, tokenizer: Any, stopped_early: bool) -> list[int]:
        # Muse documents no budget-exhaustion transition; exhausted rows get the
        # same forced closer and answer header as rows that stopped on their own.
        return [self.thinking_stop_token_id(tokenizer)] + encoded_text_ids(
            tokenizer, POST_THINKING_HEADER_TEXT
        )


def _base_model(model_name: str, quant: str) -> Any:
    if quant != "bf16":
        raise ValueError("Muse training and serving run in bf16 only")
    try:
        from transformers import MuseGlimmerForConditionalGeneration
    except ImportError as error:
        raise ImportError(
            "Muse Glimmer requires transformers >= 5.15.0"
        ) from error
    return MuseGlimmerForConditionalGeneration.from_pretrained(
        model_name,
        dtype=torch.bfloat16,
        device_map="auto",
    )

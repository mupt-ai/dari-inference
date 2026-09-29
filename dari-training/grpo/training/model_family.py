"""Model-family boundary: everything tokenizer- or architecture-specific.

A family owns loading the base model, building routing prompts, and the
thinking-segment token protocol. Everything else in the trainer is
family-agnostic and must not mention concrete model names or tokens.
"""

from __future__ import annotations

import os
from typing import Any, Protocol

import torch


class ModelFamily(Protocol):
    name: str

    def load(
        self,
        model_name: str,
        adapter: str | None,
        *,
        trainable: bool,
        lora_r: int,
        lora_alpha: int,
    ) -> tuple[Any, Any]:
        """Returns (tokenizer, model) with the LoRA adapter attached."""
        ...

    def prompt_token_ids(
        self, tokenizer: Any, messages: list[dict[str, Any]], thinking: bool
    ) -> list[int]:
        """Routing-prompt tokens, ending exactly where sampling starts."""
        ...

    def thinking_stop_token_id(self, tokenizer: Any) -> int:
        """The token the model emits to end its thinking segment."""
        ...

    def forced_thinking_suffix_ids(self, tokenizer: Any, stopped_early: bool) -> list[int]:
        """Tokens forced after sampled thinking, transitioning to the action.

        Forced tokens carry logprob 0 on the sampling and recompute sides, so
        they never enter the policy ratio.
        """
        ...


def model_family_for(model_name: str, reasoning_strength: str | None = None) -> ModelFamily:
    lowered = model_name.lower()
    if "qwen" in lowered:
        # Qwen3.8+ templates take reasoning_effort (xhigh/medium/low, no
        # "high"); earlier Qwen templates would silently ignore the kwarg, so
        # only deploy it against models that honor it.
        if reasoning_strength is not None and reasoning_strength not in ("low", "medium", "xhigh"):
            raise ValueError(
                "Qwen reasoning effort must be low, medium, or xhigh"
            )
        from qwen import QwenFamily

        return QwenFamily(reasoning_strength)
    if "muse" in lowered:
        from meta import MetaFamily

        if reasoning_strength is None:
            raise ValueError(
                "Muse models require an explicit reasoning strength"
                " (low, medium, high, or xhigh)"
            )
        return MetaFamily(reasoning_strength)
    raise ValueError(f"no model family recognizes {model_name!r}")


def template_token_ids(tokenizer: Any, messages: list[dict[str, Any]], **kwargs: Any) -> list[int]:
    result = tokenizer.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        **kwargs,
    )
    # Transformers 5 BatchEncoding is dict-like without always registering as
    # a concrete dict or Mapping.
    if hasattr(result, "keys") and "input_ids" in result:
        result = result["input_ids"]
    if isinstance(result, torch.Tensor):
        result = result.tolist()
    if result and isinstance(result[0], list):
        result = result[0]
    return [int(token) for token in result]


def special_token_id(tokenizer: Any, token: str) -> int:
    token_id = tokenizer.convert_tokens_to_ids(token)
    if token_id is None or token_id == getattr(tokenizer, "unk_token_id", None):
        raise ValueError(f"tokenizer does not define the required {token} token")
    return int(token_id)


def encoded_text_ids(tokenizer: Any, text: str) -> list[int]:
    token_ids = [int(token) for token in tokenizer.encode(text, add_special_tokens=False)]
    if not token_ids:
        raise ValueError(f"{text!r} must not tokenize to nothing")
    return token_ids


def load_base_with_adapter(
    base_model_loader: Any,
    model_name: str,
    adapter: str | None,
    *,
    trainable: bool,
    lora_r: int,
    lora_alpha: int,
    lora_target_modules: Any,
) -> Any:
    """Shared quantization guard, adapter attachment, and training toggles."""
    quant = os.environ.get("GRPO_QUANT", "bf16")
    if quant not in ("bf16", "nf4"):
        raise ValueError(f"unsupported GRPO_QUANT {quant!r}")
    if quant == "nf4" and trainable:
        raise ValueError("GRPO_QUANT=nf4 is inference-only; train in bf16")
    base_model = base_model_loader(model_name, quant)
    model = _attach_adapter(
        base_model,
        adapter,
        trainable=trainable,
        lora_r=lora_r,
        lora_alpha=lora_alpha,
        lora_target_modules=lora_target_modules,
    )
    model.config.use_cache = False
    if hasattr(model.config, "router_aux_loss_coef"):
        model.config.router_aux_loss_coef = 0.0
    if trainable:
        model.gradient_checkpointing_enable(
            gradient_checkpointing_kwargs={"use_reentrant": False}
        )
        model.enable_input_require_grads()
    return model


def _attach_adapter(
    base_model: Any,
    adapter: str | None,
    *,
    trainable: bool,
    lora_r: int,
    lora_alpha: int,
    lora_target_modules: Any,
) -> Any:
    # Imported here so tokenizer-only users (the Tinker server) need no PEFT.
    from peft import LoraConfig, PeftModel, get_peft_model

    if adapter is not None:
        return PeftModel.from_pretrained(
            base_model,
            adapter,
            is_trainable=trainable,
        )
    if not trainable:
        return base_model
    return get_peft_model(
        base_model,
        LoraConfig(
            r=lora_r,
            lora_alpha=lora_alpha,
            lora_dropout=0.05,
            bias="none",
            task_type="CAUSAL_LM",
            target_modules=lora_target_modules,
        ),
    )

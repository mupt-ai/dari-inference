"""Load the router model and its trainable or saved LoRA adapter."""

from __future__ import annotations

import os
from typing import Any

import torch
from peft import LoraConfig, PeftModel, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig


def load_router_model(
    model_name: str,
    adapter: str | None,
    *,
    trainable: bool,
    lora_r: int = 32,
    lora_alpha: int = 64,
) -> tuple[Any, Any]:
    quant = os.environ.get("GRPO_QUANT", "bf16")
    if quant not in ("bf16", "nf4"):
        raise ValueError(f"unsupported GRPO_QUANT {quant!r}")
    if quant == "nf4" and trainable:
        raise ValueError("GRPO_QUANT=nf4 is inference-only; train in bf16")
    tokenizer = AutoTokenizer.from_pretrained(model_name)
    base_model = AutoModelForCausalLM.from_pretrained(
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
    model = _load_adapter(
        base_model,
        adapter,
        trainable=trainable,
        lora_r=lora_r,
        lora_alpha=lora_alpha,
    )
    model.config.use_cache = False
    if hasattr(model.config, "router_aux_loss_coef"):
        model.config.router_aux_loss_coef = 0.0
    if trainable:
        model.gradient_checkpointing_enable(
            gradient_checkpointing_kwargs={"use_reentrant": False}
        )
        model.enable_input_require_grads()
    return tokenizer, model


def _load_adapter(
    base_model: Any,
    adapter: str | None,
    *,
    trainable: bool,
    lora_r: int,
    lora_alpha: int,
) -> Any:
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
            target_modules="all-linear",
        ),
    )

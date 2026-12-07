"""Record the official implementation's logits for the tiny checkpoint.

    uv run --with torch --with git+https://github.com/huggingface/transformers \
        python -m tests.qwen4_golden
"""

import json
from pathlib import Path

import numpy as np
import torch
from transformers.models.qwen4_moe.configuration_qwen4_moe import Qwen4MoeTextConfig
from transformers.models.qwen4_moe.modeling_qwen4_moe import Qwen4MoeForCausalLM

from tests.qwen4_tiny import CONFIG, tokens, weights

model = Qwen4MoeForCausalLM(Qwen4MoeTextConfig(**CONFIG)).eval().float()
state = model.state_dict()
shapes = {k: tuple(v.shape) for k, v in state.items() if v.is_floating_point()}
model.load_state_dict(
    {k: torch.from_numpy(v) for k, v in weights(shapes).items()}, strict=False
)
with torch.no_grad():
    logits = model(input_ids=torch.from_numpy(tokens())[None], use_cache=False).logits[
        0
    ]
integers = {k: v.numpy() for k, v in state.items() if not v.is_floating_point()}
np.savez_compressed(
    Path(__file__).with_name("qwen4_reference.npz"),
    logits=logits.numpy(),
    shapes=json.dumps(shapes),
    **integers,
)

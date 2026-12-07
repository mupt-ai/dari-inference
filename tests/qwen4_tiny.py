"""A tiny random Qwen4 checkpoint, rebuilt from a seed, shared by the test and
by the script that records what the official implementation computes for it."""

import numpy as np

LAYERS = 8
CONFIG = {
    "vocab_size": 128, "hidden_size": 32, "num_hidden_layers": LAYERS,
    "layer_types": (["linear_attention"] * 3 + ["full_attention"]) * (LAYERS // 4), "full_attention_interval": 4,
    "num_attention_heads": 4, "num_key_value_heads": 2, "head_dim": 16,
    "linear_num_key_heads": 2, "linear_num_value_heads": 4, "linear_key_head_dim": 8, "linear_value_head_dim": 8,
    "linear_conv_kernel_dim": 4, "num_experts": 8, "num_experts_per_tok": 3,
    "moe_intermediate_size": 16, "shared_expert_intermediate_size": 16,
    "hc_count": 4, "hc_lowrank": 8, "ple_layer_ids": [2], "ple_embed_dim": 32, "ple_conv_kernel_size": 4,
    "ngram_size": 3, "heads_per_ngram": 8, "ngram_vocab_size_base": 100, "make_ngram_vocab_size_divisible_by": 64,
    "indexer_n_heads": 4, "indexer_kv_heads": 1, "indexer_head_dim": 8, "indexer_budget": 16, "indexer_compress_ratio": 4,
    "eos_token_id": 3, "bos_token_id": 3, "max_position_embeddings": 4096,
    "output_gate_type": "sigmoid", "mamba_ssm_dtype": "float32",
    "rope_parameters": {"mrope_interleaved": True, "mrope_section": [1, 1, 0], "partial_rotary_factor": 0.25,
                     "rope_theta": 10000000, "rope_type": "default"},
}  # fmt: skip


def weights(shapes):
    """Float tensors for `shapes` (name -> shape, in order), wide enough that
    every gate and path matters."""
    rng = np.random.default_rng(0)
    out = {}
    for name, shape in shapes.items():
        if len(shape) >= 2:
            out[name] = rng.standard_normal(shape, dtype=np.float32) * (
                2.0 / shape[-1] ** 0.5
            )
        elif "A_log" in name or "dt_bias" in name:
            out[name] = rng.uniform(-1, 1, shape).astype(np.float32)
        else:
            out[name] = rng.uniform(0.5, 1.5, shape).astype(np.float32)
    return out


def tokens():
    ids = np.random.default_rng(1).integers(4, CONFIG["vocab_size"], 96)
    ids[40] = CONFIG["eos_token_id"]  # An EOS resets the n-gram context.
    return ids
